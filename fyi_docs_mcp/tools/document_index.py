"""Document index tool for FYI Docs - uses local file storage (for Azure Functions, use Blob Storage)."""

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from ..client import FyiClient
from ..utils.response import tool_error

# FYI categories
YEAR_CATEGORY_ID = 201539
WORKTYPE_CATEGORY_ID = 201540

PAGE_SIZE = 100
BATCH_SIZE = 4

FULL_MAX_PAGES = 800
QUICK_PAGES = 10

REFRESH_INTERVAL_MS = 15 * 60 * 1000
REQUEST_TIMEOUT_MS = 30000

MAX_RETURNED = 300

# Index file path (for local dev; use Azure Blob Storage in production)
INDEX_PATH = Path(os.getenv("FYI_INDEX_PATH", "./data/fyi-document-index.json"))


class DocumentRecord(BaseModel):
    """Simplified document record for the index."""
    id: str
    name: str | None
    document_type: str
    client_id: str | None
    client_name: str | None
    cabinet: str | None
    job_id: str | None
    job_name: str | None
    has_job: bool
    year: str | None
    worktype: str | None
    created_on: str
    last_modified_on: str


class SavedIndex(BaseModel):
    """Saved index structure."""
    version: int = 1
    created_at: str
    updated_at: str
    coverage_complete: bool
    pages_scanned: int
    failed_pages: list[int] = []
    documents: dict[str, DocumentRecord] = {}


# Global state
_index: SavedIndex | None = None
_initialized = False
_initialization_task: asyncio.Task | None = None
_refresh_timer: asyncio.TimerHandle | None = None
_running = False
_current_operation: str | None = None
_pages_processed = 0
_last_error: str | None = None


def _reply(value: Any, is_error: bool = False) -> dict[str, Any]:
    """Create a standardized reply."""
    return {"content": [{"type": "text", "text": json.dumps(value, indent=2, default=str)}], "isError": is_error}


def _category(doc: dict[str, Any], category_id: int) -> str | None:
    """Extract category value from document."""
    categories = doc.get("categories", []) if isinstance(doc.get("categories"), list) else []
    match = next((c for c in categories if c.get("category_id") == category_id), None)
    return str(match["name"]) if match and match.get("name") is not None else None


def _simplify(doc: dict[str, Any]) -> DocumentRecord:
    """Simplify a full FYI document to an index record."""
    entity = doc.get("entity", {}) or {}
    job = doc.get("job", {}) or {}
    cabinet = doc.get("cabinet", {}) or {}

    has_job = job.get("id") is not None

    return DocumentRecord(
        id=str(doc["id"]),
        name=str(doc["name"]) if doc.get("name") is not None else None,
        document_type=str(doc.get("document_type", "")),
        client_id=str(entity["id"]) if entity.get("id") is not None else None,
        client_name=str(entity["name"]) if entity.get("name") is not None else None,
        cabinet=str(cabinet["name"]) if cabinet.get("name") is not None else None,
        job_id=str(job["id"]) if has_job else None,
        job_name=str(job["name"]) if job.get("name") is not None else None,
        has_job=has_job,
        year=_category(doc, YEAR_CATEGORY_ID),
        worktype=_category(doc, WORKTYPE_CATEGORY_ID),
        created_on=str(doc.get("created_on", "")),
        last_modified_on=str(doc.get("last_modified_on", "")),
    )


async def _save_index() -> None:
    """Save index to disk."""
    global _index
    if not _index:
        return

    INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = INDEX_PATH.with_suffix(".tmp")

    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(_index.model_dump(mode="json"), f)

    temp_path.replace(INDEX_PATH)
    print(f"[index] saved {len(_index.documents)} documents")


async def _load_index() -> None:
    """Load index from disk."""
    global _index, _last_error
    try:
        if INDEX_PATH.exists():
            with open(INDEX_PATH, encoding="utf-8") as f:
                data = json.load(f)
            _index = SavedIndex.model_validate(data)
            print(f"[index] loaded {len(_index.documents)} documents from disk")
        else:
            print("[index] no saved index found")
    except Exception as err:
        _last_error = str(err)
        print(f"[index] load failed: {_last_error}")


async def _fetch_page(client: FyiClient, page: int) -> list[dict[str, Any]]:
    """Fetch a single page of documents from FYI with retries."""
    import httpx

    for attempt in range(1, 4):
        try:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_MS / 1000) as http:
                response = await http.post(
                    f"{client.base_url}/document",
                    headers=client._headers(),
                    json={
                        "metadata": {
                            "action": {"value": "list"},
                            "data": {"page": page, "per_page": PAGE_SIZE},
                        },
                    },
                )

            if not response.is_success:
                await response.aclose()
                if response.status_code == 429 or response.status_code >= 500:
                    raise Exception(f"FYI returned {response.status_code}")
                raise Exception(f"FYI rejected page {page}: {response.status_code}")

            json_data = response.json()
            results = json_data.get("results") or json_data.get("result") or []
            if not isinstance(results, list):
                raise Exception("Invalid FYI response")
            return results

        except Exception:
            if attempt == 3:
                raise
            await asyncio.sleep(attempt * 1)

    raise Exception("Unable to retrieve page")


async def _full_build(client: FyiClient) -> None:
    """Full index build - scans up to FULL_MAX_PAGES."""
    global _index, _running, _current_operation, _pages_processed, _last_error

    if _running:
        return

    _running = True
    _current_operation = "full"
    _pages_processed = 0
    _last_error = None

    print("[index] full scan started")

    documents: dict[str, DocumentRecord] = {}
    failed_pages: list[int] = []

    try:
        reached_end = False

        for start in range(1, FULL_MAX_PAGES + 1, BATCH_SIZE):
            page_numbers = list(range(start, min(start + BATCH_SIZE, FULL_MAX_PAGES + 1)))

            results = await asyncio.gather(*[
                _fetch_page(client, p) for p in page_numbers
            ], return_exceptions=True)

            for i, result in enumerate(results):
                page = page_numbers[i]

                if isinstance(result, Exception):
                    failed_pages.append(page)
                    continue

                _pages_processed += 1
                batch = result

                if len(batch) < PAGE_SIZE:
                    reached_end = True

                for doc in batch:
                    if doc.get("id") is None:
                        continue

                    doc_id = str(doc["id"])

                    if doc.get("is_deleted") is True:
                        documents.pop(doc_id, None)
                        continue

                    documents[doc_id] = _simplify(doc)

                print(f"[index] {_pages_processed} pages, {len(documents)} documents")

                if len(failed_pages) >= 10:
                    raise Exception("Too many FYI pages failed. Existing index preserved.")

        if failed_pages:
            raise Exception(f"{len(failed_pages)} pages failed. Existing index preserved.")

        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        new_index = SavedIndex(
            version=1,
            created_at=now,
            updated_at=now,
            coverage_complete=reached_end,
            pages_scanned=_pages_processed,
            failed_pages=[],
            documents=documents,
        )

        previous_index = _index
        _index = new_index

        try:
            await _save_index()
        except Exception:
            _index = previous_index
            raise

        print(f"[index] full scan finished: {len(documents)} documents")

        if not reached_end:
            print("[index] WARNING: page limit reached; older documents may be missing")

    except Exception as err:
        _last_error = str(err)
        print(f"[index] full scan failed: {_last_error}")

    finally:
        _running = False
        _current_operation = None


async def _quick_refresh(client: FyiClient) -> None:
    """Quick update - checks newest QUICK_PAGES pages."""
    global _index, _running, _current_operation, _pages_processed, _last_error

    if _running or not _index:
        return

    _running = True
    _current_operation = "quick"
    _pages_processed = 0

    try:
        updates: dict[str, DocumentRecord] = {}
        deleted: set[str] = set()

        for page in range(1, QUICK_PAGES + 1):
            results = await _fetch_page(client, page)
            _pages_processed += 1

            for doc in results:
                if doc.get("id") is None:
                    continue

                doc_id = str(doc["id"])

                if doc.get("is_deleted") is True:
                    deleted.add(doc_id)
                else:
                    updates[doc_id] = _simplify(doc)

            if len(results) < PAGE_SIZE:
                break

        for doc_id in deleted:
            _index.documents.pop(doc_id, None)

        _index.documents.update(updates)
        _index.updated_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        await _save_index()

        _last_error = None
        print(f"[index] quick update complete: {len(updates)} documents checked")

    except Exception as err:
        _last_error = str(err)
        print(f"[index] quick update failed: {_last_error}")

    finally:
        _running = False
        _current_operation = None


async def _initialize(client: FyiClient) -> None:
    """Initialize the index on startup."""
    global _initialized, _initialization_task, _refresh_timer

    if _initialized:
        return

    if _initialization_task is None:
        async def init_task():
            await _load_index()
            _initialized = True

            # Start periodic refresh
            async def periodic_refresh():
                while True:
                    await asyncio.sleep(REFRESH_INTERVAL_MS / 1000)
                    if _index:
                        await _quick_refresh(client)

            _refresh_timer = asyncio.get_event_loop().call_later(
                REFRESH_INTERVAL_MS / 1000,
                lambda: asyncio.create_task(periodic_refresh()),
            )

            if not _index:
                await _full_build(client)
            else:
                await _quick_refresh(client)

        _initialization_task = asyncio.create_task(init_task())

    await _initialization_task


class FindAllClientDocumentsInput(BaseModel):
    """Input schema for find_all_client_documents tool."""
    entity_ids: list[str | int] = Field(..., min_length=1, max_length=50)
    year: str | None = None
    document_type: str | None = None
    cabinet: str | None = None


class RefreshDocumentIndexInput(BaseModel):
    """Input schema for refresh_document_index tool."""
    mode: str = Field(default="quick", pattern="^(quick|full)$")


async def find_all_client_documents(client: FyiClient, args: FindAllClientDocumentsInput) -> Any:
    """Search the permanently saved FYI document index."""
    try:
        await _initialize(client)

        if not _index:
            return _reply({
                "status": "building",
                "operation": _current_operation,
                "pages_processed": _pages_processed,
                "last_error": _last_error,
                "next_step": "The document index is being built. Try again later.",
            })

        wanted = set(str(x) for x in args.entity_ids)

        documents = [
            d for d in _index.documents.values()
            if d.client_id is not None and d.client_id in wanted
        ]

        if args.document_type:
            documents = [d for d in documents if d.document_type.lower() == args.document_type.lower()]

        if args.cabinet:
            documents = [d for d in documents if (d.cabinet or "").lower() == args.cabinet.lower()]

        all_client_documents = documents

        no_year = [d for d in documents if d.year is None] if args.year else []

        if args.year:
            documents = [d for d in documents if d.year == args.year]

        documents.sort(key=lambda d: d.created_on, reverse=True)

        matched_with_job = sum(1 for d in documents if d.has_job)
        matched_without_job = sum(1 for d in documents if not d.has_job)

        return _reply({
            "status": "ready",
            "summary": {
                "clients_searched": len(wanted),
                "documents_for_clients": len(all_client_documents),
                "year_requested": args.year,
                "year_matched": len(documents) if args.year else None,
                "year_not_set": len(no_year),
                "matched_with_job": matched_with_job,
                "matched_without_job": matched_without_job,
                "index": {
                    "stored_in": str(INDEX_PATH),
                    "documents_indexed": len(_index.documents),
                    "created_at": _index.created_at,
                    "updated_at": _index.updated_at,
                    "coverage_complete": _index.coverage_complete,
                    "pages_scanned": _index.pages_scanned,
                    "update_running": _current_operation,
                    "last_error": _last_error,
                },
                "returned_limit": MAX_RETURNED,
                "results_truncated": len(documents) > MAX_RETURNED,
            },
            "documents": [d.model_dump() for d in documents[:MAX_RETURNED]],
            "year_not_set": [d.model_dump() for d in no_year[:MAX_RETURNED]],
        })
    except Exception as err:
        return tool_error(err)


async def refresh_document_index(client: FyiClient, args: RefreshDocumentIndexInput) -> Any:
    """Start a quick update or full rebuild of the saved FYI document index."""
    try:
        await _initialize(client)

        if _running:
            return _reply({
                "status": "already_running",
                "operation": _current_operation,
                "pages_processed": _pages_processed,
            })

        if args.mode == "full":
            asyncio.create_task(_full_build(client))
        elif _index:
            asyncio.create_task(_quick_refresh(client))
        else:
            asyncio.create_task(_full_build(client))

        return _reply({"status": "started", "mode": args.mode})
    except Exception as err:
        return tool_error(err)


# Tool definitions for MCP registration
FIND_ALL_CLIENT_DOCUMENTS_TOOL = {
    "name": "find_all_client_documents",
    "title": "Find FYI documents using saved index",
    "description": (
        "Searches the permanently saved FYI document index. "
        "Includes documents with and without jobs, including emails, letters, PDFs, spreadsheets and other files. "
        "Filter by client ID, year, type or cabinet. "
        "Results include document IDs for downloading. "
        "The index updates automatically every 15 minutes while the server is running. "
        "Coverage may be incomplete if the full scan reached its page limit."
    ),
    "inputSchema": FindAllClientDocumentsInput.model_json_schema(),
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
    "handler": find_all_client_documents,
}

REFRESH_DOCUMENT_INDEX_TOOL = {
    "name": "refresh_document_index",
    "title": "Refresh saved FYI document index",
    "description": (
        "Starts a quick update or full rebuild of the saved FYI document index. "
        "Quick checks the newest 10 pages. Full scans up to 800 pages. "
        "The operation runs in the background."
    ),
    "inputSchema": RefreshDocumentIndexInput.model_json_schema(),
    "annotations": {
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "handler": refresh_document_index,
}
