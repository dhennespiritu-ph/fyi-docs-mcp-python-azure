"""FYI Document Index tool - background document catalogue."""
import json
import os
import asyncio
import logging
from datetime import datetime
from pathlib import Path
from typing import Any
from dataclasses import dataclass, field
from uuid import uuid4

from ..client import FyiClient
from ..response import tool_error, tool_success

logger = logging.getLogger(__name__)

YEAR_CATEGORY_ID = 201539
WORKTYPE_CATEGORY_ID = 201540

PAGE_SIZE = 100
BATCH_SIZE = 4

DEFAULT_FULL_PAGES = 800
HARD_MAX_FULL_PAGES = 2000

DEFAULT_QUICK_PAGES = 10
HARD_MAX_QUICK_PAGES = 100

REFRESH_INTERVAL_MS = 15 * 60_000
REQUEST_TIMEOUT_MS = 30_000

MAX_RETURNED = 300

INDEX_PATH = Path.cwd() / "data" / "fyi-document-index.json"


@dataclass
class DocumentRecord:
    """Single document record in the index."""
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

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "document_type": self.document_type,
            "client_id": self.client_id,
            "client_name": self.client_name,
            "cabinet": self.cabinet,
            "job_id": self.job_id,
            "job_name": self.job_name,
            "has_job": self.has_job,
            "year": self.year,
            "worktype": self.worktype,
            "created_on": self.created_on,
            "last_modified_on": self.last_modified_on,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DocumentRecord":
        return cls(
            id=data["id"],
            name=data.get("name"),
            document_type=data["document_type"],
            client_id=data.get("client_id"),
            client_name=data.get("client_name"),
            cabinet=data.get("cabinet"),
            job_id=data.get("job_id"),
            job_name=data.get("job_name"),
            has_job=data["has_job"],
            year=data.get("year"),
            worktype=data.get("worktype"),
            created_on=data["created_on"],
            last_modified_on=data["last_modified_on"],
        )


@dataclass
class SavedIndex:
    """Saved index structure."""
    version: int = 1
    created_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    coverage_complete: bool = False
    pages_scanned: int = 0
    failed_pages: list[int] = field(default_factory=list)
    last_full_scan_at: str | None = None
    last_refresh_type: str | None = None
    quick_refresh_pages: int | None = None
    coverage_note: str | None = None
    refresh_gap_possible: bool = True
    documents: dict[str, DocumentRecord] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "coverage_complete": self.coverage_complete,
            "pages_scanned": self.pages_scanned,
            "failed_pages": self.failed_pages,
            "last_full_scan_at": self.last_full_scan_at,
            "last_refresh_type": self.last_refresh_type,
            "quick_refresh_pages": self.quick_refresh_pages,
            "coverage_note": self.coverage_note,
            "refresh_gap_possible": self.refresh_gap_possible,
            "documents": {k: v.to_dict() for k, v in self.documents.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SavedIndex":
        idx = cls(
            version=data["version"],
            created_at=data["created_at"],
            updated_at=data["updated_at"],
            coverage_complete=data["coverage_complete"],
            pages_scanned=data["pages_scanned"],
            failed_pages=data["failed_pages"],
            last_full_scan_at=data.get("last_full_scan_at"),
            last_refresh_type=data.get("last_refresh_type"),
            quick_refresh_pages=data.get("quick_refresh_pages"),
            coverage_note=data.get("coverage_note"),
            refresh_gap_possible=data.get("refresh_gap_possible", True),
        )
        idx.documents = {
            k: DocumentRecord.from_dict(v) for k, v in data["documents"].items()
        }
        return idx


@dataclass
class ScanResult:
    """Result of a scan operation."""
    documents: dict[str, DocumentRecord]
    deleted: set[str]
    pages_read: int
    reached_end: bool
    duplicates: int
    failed_pages: list[int]


@dataclass
class Progress:
    """Progress of current operation."""
    operation: str  # "full" or "quick"
    started_at: float
    page_limit: int
    pages_processed: int = 0
    documents_checked: int = 0


# Server state
_index: SavedIndex | None = None
_client_lookup: dict[str, list[DocumentRecord]] = {}
_initialization: asyncio.Task | None = None
_refresh_timer: asyncio.TimerHandle | None = None
_progress: Progress | None = None
_load_state: str = "not_loaded"  # not_loaded, missing, loaded, failed
_last_error: str | None = None
_last_failed_refresh_at: float | None = None
_loop: asyncio.AbstractEventLoop | None = None


def _get_loop() -> asyncio.AbstractEventLoop:
    """Get or create event loop."""
    global _loop
    if _loop is None:
        try:
            _loop = asyncio.get_running_loop()
        except RuntimeError:
            _loop = asyncio.new_event_loop()
            asyncio.set_event_loop(_loop)
    return _loop


def _as_record(value: Any) -> dict[str, Any]:
    """Convert value to dict if possible."""
    if value is None or not isinstance(value, dict):
        return {}
    return value


def _nullable_string(value: Any) -> str | None:
    """Get string or None."""
    if value is None:
        return None
    result = str(value).strip()
    return result or None


def _valid_id(value: Any) -> bool:
    """Check if value is a valid ID."""
    return (
        isinstance(value, str) and value.strip() != ""
    ) or (
        isinstance(value, int) and value > 0
    )


def _category(doc: dict[str, Any], category_id: int) -> str | None:
    """Extract category value."""
    categories = doc.get("categories")
    if not isinstance(categories, list):
        return None

    for cat in categories:
        cat_dict = _as_record(cat)
        if cat_dict.get("category_id") == category_id:
            return _nullable_string(cat_dict.get("name"))
    return None


def _simplify(doc: dict[str, Any]) -> DocumentRecord:
    """Convert FYI document to index record."""
    entity = _as_record(doc.get("entity"))
    job = _as_record(doc.get("job"))
    cabinet = _as_record(doc.get("cabinet"))

    job_id = _nullable_string(job.get("id"))

    return DocumentRecord(
        id=str(doc["id"]),
        name=_nullable_string(doc.get("name")),
        document_type=_nullable_string(doc.get("document_type")) or "Unknown",
        client_id=_nullable_string(entity.get("id")),
        client_name=_nullable_string(entity.get("name")),
        cabinet=_nullable_string(cabinet.get("name")),
        job_id=job_id,
        job_name=_nullable_string(job.get("name")),
        has_job=job_id is not None,
        year=_category(doc, YEAR_CATEGORY_ID),
        worktype=_category(doc, WORKTYPE_CATEGORY_ID),
        created_on=str(doc.get("created_on", "")),
        last_modified_on=str(doc.get("last_modified_on", "")),
    )


def _newest_first(a: DocumentRecord, b: DocumentRecord) -> int:
    """Sort by created_on descending, then ID."""
    if b.created_on != a.created_on:
        return -1 if b.created_on > a.created_on else 1
    return -1 if a.id > b.id else 1


def _build_client_lookup(saved: SavedIndex) -> dict[str, list[DocumentRecord]]:
    """Build client ID to documents lookup."""
    lookup: dict[str, list[DocumentRecord]] = {}
    for doc in saved.documents.values():
        if not doc.client_id:
            continue
        if doc.client_id not in lookup:
            lookup[doc.client_id] = []
        lookup[doc.client_id].append(doc)
    return lookup


def _set_current_index(saved: SavedIndex) -> None:
    """Set the current index and rebuild lookup."""
    global _index, _client_lookup
    _index = saved
    _client_lookup = _build_client_lookup(saved)


def _index_age_ms() -> float:
    """Get index age in milliseconds."""
    global _index
    if not _index:
        return float("inf")

    try:
        timestamp = datetime.fromisoformat(_index.updated_at.replace("Z", "+00:00")).timestamp() * 1000
        return max(0, _get_loop().time() * 1000 - timestamp)
    except Exception:
        return float("inf")


def _is_refresh_due() -> bool:
    """Check if index refresh is due."""
    return _index_age_ms() >= REFRESH_INTERVAL_MS


async def _save_index(candidate: SavedIndex) -> None:
    """Save index to disk atomically."""
    INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)

    temporary_path = INDEX_PATH.with_suffix(f".{uuid4().hex}.tmp")

    try:
        with open(temporary_path, "w", encoding="utf-8") as f:
            json.dump(candidate.to_dict(), f, ensure_ascii=False, separators=(",", ":"))
        temporary_path.replace(INDEX_PATH)
        logger.info("[index] saved %d documents", len(candidate.documents))
    finally:
        try:
            temporary_path.unlink(missing_ok=True)
        except Exception:
            pass


async def _commit_index(candidate: SavedIndex) -> None:
    """Commit index (build lookup, save, then update state)."""
    global _index, _client_lookup, _load_state, _last_error, _last_failed_refresh_at

    # Build lookup first
    lookup = _build_client_lookup(candidate)

    # Save to disk
    await _save_index(candidate)

    # Update state
    _index = candidate
    _client_lookup = lookup
    _load_state = "loaded"
    _last_error = None
    _last_failed_refresh_at = None


async def _load_index() -> None:
    """Load index from disk."""
    global _index, _load_state, _last_error

    try:
        with open(INDEX_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)

        # Validate
        if data.get("version") != 1:
            raise ValueError("Unsupported saved index version.")

        if not isinstance(data.get("documents"), dict):
            raise ValueError("Saved index has an invalid document collection.")

        saved = SavedIndex.from_dict(data)
        _set_current_index(saved)
        _load_state = "loaded"
        _last_error = None

        logger.info("[index] loaded %d documents from disk", len(saved.documents))

    except FileNotFoundError:
        _load_state = "missing"
        logger.info("[index] no saved index found")
    except Exception as err:
        _load_state = "failed"
        _last_error = (
            "The saved index could not be read or validated. "
            "Automatic rebuilding is disabled to protect the existing file."
        )
        logger.error("[index] load failed: %s", err)


class FyiRequestError(Exception):
    """FYI request error with retry info."""

    def __init__(self, message: str, status: int, retryable: bool, retry_delay_ms: int = 0):
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.retry_delay_ms = retry_delay_ms


def _retry_after_ms(value: str | None) -> int:
    """Parse Retry-After header."""
    if not value:
        return 0
    try:
        seconds = float(value)
        if seconds >= 0:
            return int(seconds * 1000)
    except ValueError:
        pass
    try:
        from email.utils import parsedate_to_datetime
        date = parsedate_to_datetime(value)
        return max(0, int((date.timestamp() - _get_loop().time()) * 1000))
    except Exception:
        pass
    return 0


async def _fetch_page(client: FyiClient, page: int) -> list[dict[str, Any]]:
    """Fetch a single page of documents from FYI."""
    for attempt in range(1, 4):
        try:
            result = await client.list("document", {
                "page": page,
                "per_page": PAGE_SIZE,
            })

            results = result["results"] or result.get("result")

            if not isinstance(results, list):
                raise FyiRequestError(
                    "FYI returned an unexpected document-list response.",
                    200, False
                )

            records = [_as_record(r) for r in results]

            if any(not _valid_id(r.get("id")) for r in records):
                raise FyiRequestError(
                    "FYI returned a document record without a valid ID.",
                    200, False
                )

            return records

        except FyiRequestError as err:
            if not err.retryable:
                raise
            if attempt == 3:
                raise
            delay = max(attempt * 1.0, err.retry_delay_ms / 1000)
            if err.retry_delay_ms > 60_000:
                raise Exception("FYI requested an extended retry delay.")
            await asyncio.sleep(delay)
        except (TimeoutError, asyncio.TimeoutError, ConnectionError) as err:
            if attempt == 3:
                raise FyiRequestError(str(err), 0, False)
            await asyncio.sleep(attempt * 1.0)

    raise Exception("Unable to retrieve FYI document page.")


async def _scan(client: FyiClient, max_pages: int) -> ScanResult:
    """Scan FYI document list."""
    documents: dict[str, DocumentRecord] = {}
    deleted: set[str] = set()
    seen: set[str] = set()
    failed_pages: list[int] = []

    pages_read = 0
    reached_end = False
    duplicates = 0

    for start in range(1, max_pages + 1, BATCH_SIZE):
        page_numbers = list(range(start, min(start + BATCH_SIZE, max_pages + 1)))

        tasks = [_fetch_page(client, p) for p in page_numbers]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Check for failures
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                failed_pages.append(page_numbers[i])

        if failed_pages:
            raise Exception(
                f"FYI page retrieval failed ({', '.join(map(str, failed_pages))}). "
                "The previous index has been preserved."
            )

        for batch in results:
            if isinstance(batch, Exception):
                continue

            pages_read += 1

            if len(batch) < PAGE_SIZE:
                reached_end = True

            for record in batch:
                doc_id = str(record["id"])

                if doc_id in seen:
                    duplicates += 1
                seen.add(doc_id)

                if record.get("is_deleted") is True:
                    deleted.add(doc_id)
                    documents.pop(doc_id, None)
                    continue

                if doc_id in deleted:
                    continue

                next_doc = _simplify(record)
                previous = documents.get(doc_id)

                if not previous or next_doc.last_modified_on >= previous.last_modified_on:
                    documents[doc_id] = next_doc

            if _progress:
                _progress.documents_checked += len(batch)

        if _progress:
            _progress.pages_processed = pages_read

        logger.info(
            "[index] %s: %d/%d pages, %d documents",
            _progress.operation if _progress else "scan",
            pages_read, max_pages, len(documents)
        )

    return ScanResult(
        documents=documents,
        deleted=deleted,
        pages_read=pages_read,
        reached_end=reached_end,
        duplicates=duplicates,
        failed_pages=failed_pages,
    )


def _start_operation(operation: str, page_limit: int) -> bool:
    """Start a new index operation."""
    global _progress
    if _progress:
        return False

    _progress = Progress(
        operation=operation,
        started_at=_get_loop().time(),
        page_limit=page_limit,
    )
    return True


def _record_failure(operation: str, err: Exception) -> None:
    """Record operation failure."""
    global _last_error, _last_failed_refresh_at
    _last_error = f"The {operation} index update failed. The previous saved index was preserved if available."
    _last_failed_refresh_at = _get_loop().time()
    logger.error("[index] %s update failed: %s", operation, err)


async def _full_build(client: FyiClient, max_pages: int = DEFAULT_FULL_PAGES) -> None:
    """Full index build."""
    if not _start_operation("full", max_pages):
        return

    logger.info("[index] full scan started, limit %d pages", max_pages)

    try:
        previous = _index
        result = await _scan(client, max_pages)

        reached_end_without_duplicates = (
            result.reached_end
            and result.duplicates == 0
            and len(result.failed_pages) == 0
        )

        documents: dict[str, DocumentRecord] = (
            {} if reached_end_without_duplicates
            else {**previous.documents} if previous else {}
        )

        for doc_id, record in result.documents.items():
            documents[doc_id] = record

        for doc_id in result.deleted:
            documents.pop(doc_id, None)

        now = datetime.utcnow().isoformat()

        coverage_note = (
            "The list endpoint reached its end without detected duplicate records. "
            "Concurrent FYI changes and access restrictions can still affect coverage."
            if reached_end_without_duplicates
            else "The scan may be incomplete. Older saved records have been preserved where available."
        )

        candidate = SavedIndex(
            version=1,
            created_at=previous.created_at if previous else now,
            updated_at=now,
            coverage_complete=reached_end_without_duplicates,
            pages_scanned=result.pages_read,
            failed_pages=result.failed_pages,
            last_full_scan_at=now,
            last_refresh_type="full",
            quick_refresh_pages=0,
            refresh_gap_possible=not reached_end_without_duplicates,
            coverage_note=coverage_note,
            documents=documents,
        )

        await _commit_index(candidate)

        logger.info("[index] full scan finished: %d documents", len(candidate.documents))

        if not candidate.coverage_complete:
            logger.warning("[index] WARNING: historical coverage may be incomplete")

    except Exception as err:
        _record_failure("full", err)
    finally:
        _progress = None


async def _quick_refresh(client: FyiClient, pages: int = DEFAULT_QUICK_PAGES) -> None:
    """Quick index refresh."""
    global _index
    if not _index:
        return

    if not _start_operation("quick", pages):
        return

    try:
        previous = _index

        result = await _scan(client, pages)

        documents = {**previous.documents}

        added = 0
        updated = 0
        removed = 0

        for doc_id, record in result.documents.items():
            existing = documents.get(doc_id)

            if not existing:
                documents[doc_id] = record
                added += 1
                continue

            if (record.last_modified_on and existing.last_modified_on
                    and record.last_modified_on < existing.last_modified_on):
                continue

            if record != existing:
                documents[doc_id] = record
                updated += 1

        for doc_id in result.deleted:
            if doc_id in documents:
                del documents[doc_id]
                removed += 1

        refresh_gap_possible = not result.reached_end or result.duplicates > 0

        candidate = SavedIndex(
            version=previous.version,
            created_at=previous.created_at,
            updated_at=datetime.utcnow().isoformat(),
            coverage_complete=previous.coverage_complete and not refresh_gap_possible,
            pages_scanned=previous.pages_scanned,
            failed_pages=previous.failed_pages,
            last_full_scan_at=previous.last_full_scan_at,
            last_refresh_type="quick",
            quick_refresh_pages=result.pages_read,
            refresh_gap_possible=refresh_gap_possible,
            coverage_note=(
                "Quick refresh checks only a limited portion of FYI's document list. "
                "Older changes or deletions not returned by FYI may be missing."
            ),
            documents=documents,
        )

        await _commit_index(candidate)

        logger.info("[index] quick update complete: %d added, %d updated, %d deleted", added, updated, removed)

    except Exception as err:
        _record_failure("quick", err)
    finally:
        _progress = None


def _schedule_refresh(client: FyiClient) -> None:
    """Schedule automatic refresh."""
    global _refresh_timer, _loop

    if _refresh_timer:
        return

    def check_refresh():
        global _refresh_timer
        loop = _get_loop()
        if _index and not _progress and _is_refresh_due():
            if (_last_failed_refresh_at is None
                    or loop.time() - _last_failed_refresh_at >= REFRESH_INTERVAL_MS / 1000):
                asyncio.run_coroutine_threadsafe(_quick_refresh(client), loop)
        # Reschedule
        _refresh_timer = loop.call_later(REFRESH_INTERVAL_MS / 1000, check_refresh)

    loop = _get_loop()
    _refresh_timer = loop.call_later(REFRESH_INTERVAL_MS / 1000, check_refresh)


async def _initialize(client: FyiClient) -> None:
    """Initialize the index."""
    global _initialization

    if _initialization is None:
        async def init_task():
            await _load_index()
            _schedule_refresh(client)

            if _load_state == "missing":
                await _full_build(client)
            elif _index and _is_refresh_due():
                await _quick_refresh(client)

        _initialization = asyncio.create_task(init_task())

    await _initialization


def _get_progress() -> dict[str, Any] | None:
    """Get current progress info."""
    global _progress
    if not _progress:
        return None
    return {
        "operation": _progress.operation,
        "pages_processed": _progress.pages_processed,
        "page_limit": _progress.page_limit,
        "documents_checked": _progress.documents_checked,
        "running_seconds": round(_get_loop().time() - _progress.started_at),
    }


def _index_summary(saved: SavedIndex) -> dict[str, Any]:
    """Get index summary."""
    return {
        "stored_in": "data/fyi-document-index.json",
        "documents_indexed": len(saved.documents),
        "clients_indexed": len(_client_lookup),
        "created_at": saved.created_at,
        "updated_at": saved.updated_at,
        "updated_minutes_ago": int(_index_age_ms() / 60_000),
        "stale": _is_refresh_due(),
        "coverage_complete": saved.coverage_complete,
        "coverage_note": saved.coverage_note or (
            "Previous full scan reached its reported end."
            if saved.coverage_complete
            else "Historical documents may be missing."
        ),
        "pages_scanned": saved.pages_scanned,
        "failed_pages": saved.failed_pages,
        "last_full_scan_at": saved.last_full_scan_at or saved.created_at,
        "last_refresh_type": saved.last_refresh_type,
        "quick_refresh_pages": saved.quick_refresh_pages,
        "refresh_gap_possible": saved.refresh_gap_possible,
        "update_running": _progress.operation if _progress else None,
        "last_error": _last_error,
    }


def _unavailable_index() -> dict[str, Any]:
    """Return unavailable index response."""
    if _progress:
        return tool_success({
            "status": "building",
            "progress": _get_progress(),
            "last_error": _last_error,
            "next_step": "The initial document index is being built. Check get_document_index_status before retrying.",
        }).to_dict()

    return tool_error(Exception(
        _last_error or "The saved document index is unavailable."
    )).to_dict()


class FindAllClientDocumentsInput:
    """Input schema for find_all_client_documents tool."""
    entity_ids: list[str | int]
    year: str | None = None
    document_type: str | None = None
    cabinet: str | None = None
    worktype: str | None = None
    offset: int = 0
    limit: int = MAX_RETURNED
    year_not_set_offset: int = 0


async def find_all_client_documents(client: FyiClient, arguments: dict[str, Any]) -> dict[str, Any]:
    """Find client documents using saved index."""
    await _initialize(client)

    current = _index
    if not current:
        return _unavailable_index()

    # Parse arguments
    entity_ids = arguments.get("entity_ids", [])
    if not entity_ids:
        return tool_error(ValueError("entity_ids is required.")).to_dict()

    wanted = set(str(id).strip() for id in entity_ids)
    year = arguments.get("year")
    document_type = arguments.get("document_type")
    cabinet = arguments.get("cabinet")
    worktype = arguments.get("worktype")
    offset = arguments.get("offset", 0)
    limit = min(arguments.get("limit", MAX_RETURNED), MAX_RETURNED)
    year_not_set_offset = arguments.get("year_not_set_offset", 0)

    # Validate year format
    if year and not (year.isdigit() and len(year) == 4):
        return tool_error(ValueError("Year must be a 4-digit number.")).to_dict()

    # Retrieve only requested clients' documents
    documents = []
    for client_id in wanted:
        documents.extend(_client_lookup.get(client_id, []))

    # Apply filters
    if document_type:
        doc_type = document_type.lower()
        documents = [d for d in documents if d.document_type.lower() == doc_type]

    if cabinet:
        cab = cabinet.lower()
        documents = [d for d in documents if (d.cabinet or "").lower() == cab]

    if worktype:
        wt = worktype.lower()
        documents = [d for d in documents if (d.worktype or "").lower() == wt]

    all_client_documents = len(documents)

    no_year = [d for d in documents if d.year is None] if year else []

    if year:
        documents = [d for d in documents if d.year == year]

    # Sort newest first
    documents.sort(key=lambda d: d.created_on, reverse=True)
    no_year.sort(key=lambda d: d.created_on, reverse=True)

    matched_with_job = sum(1 for d in documents if d.has_job)
    reference_count = sum(1 for d in documents if d.document_type.lower() == "link")

    returned_documents = documents[offset:offset + limit]
    returned_no_year = no_year[year_not_set_offset:year_not_set_offset + limit]

    next_offset = offset + len(returned_documents) if offset + len(returned_documents) < len(documents) else None
    next_no_year_offset = (year_not_set_offset + len(returned_no_year)
                           if year_not_set_offset + len(returned_no_year) < len(no_year) else None)

    return tool_success({
        "status": "ready",
        "summary": {
            "clients_searched": len(wanted),
            "documents_for_clients": all_client_documents,
            "year_requested": year,
            "year_matched": len(documents) if year else None,
            "year_not_set": len(no_year),
            "matched_with_job": matched_with_job,
            "matched_without_job": len(documents) - matched_with_job,
            "matched_file_records": len(documents) - reference_count,
            "matched_link_references": reference_count,
            "index": _index_summary(current),
            "returned_limit": limit,
            "returned_count": len(returned_documents),
            "results_truncated": next_offset is not None,
            "year_not_set_truncated": next_no_year_offset is not None,
            "next_offset": next_offset,
            "next_year_not_set_offset": next_no_year_offset,
            "note": (
                "File records are not confirmed downloads. "
                "Retrieve original files using get_document_file. "
                "Link records should be treated as references."
            ),
        },
        "documents": [d.to_dict() for d in returned_documents],
        "year_not_set": [d.to_dict() for d in returned_no_year],
    }).to_dict()


async def get_document_index_status(client: FyiClient, arguments: dict[str, Any]) -> dict[str, Any]:
    """Check saved FYI document index status."""
    await _initialize(client)

    return tool_success({
        "status": (
            "ready" if _index else
            "building" if _progress else
            "failed"
        ),
        "storage_status": _load_state,
        "index": _index_summary(_index) if _index else None,
        "progress": _get_progress(),
        "last_error": _last_error,
    }).to_dict()


class RefreshDocumentIndexInput:
    """Input schema for refresh_document_index tool."""
    mode: str = "quick"  # "quick" or "full"
    max_pages: int | None = None


async def refresh_document_index(client: FyiClient, arguments: dict[str, Any]) -> dict[str, Any]:
    """Refresh or rebuild saved FYI document index."""
    await _initialize(client)

    if _progress:
        return tool_success({
            "status": "already_running",
            "progress": _get_progress(),
        }).to_dict()

    mode = arguments.get("mode", "quick")
    max_pages = arguments.get("max_pages")

    if mode == "quick":
        if not _index:
            return tool_error(ValueError(
                "A saved index is required for a quick refresh. "
                "Check storage or explicitly request a full rebuild."
            )).to_dict()

        pages = max_pages or DEFAULT_QUICK_PAGES
        if pages > HARD_MAX_QUICK_PAGES:
            return tool_error(ValueError(
                f"Quick refresh is limited to {HARD_MAX_QUICK_PAGES} pages."
            )).to_dict()

        asyncio.create_task(_quick_refresh(client, pages))

        return tool_success({
            "status": "started",
            "mode": "quick",
            "max_pages": pages,
            "next_step": "Check get_document_index_status for progress.",
        }).to_dict()

    # Full rebuild
    pages = max_pages or DEFAULT_FULL_PAGES
    if pages > HARD_MAX_FULL_PAGES:
        return tool_error(ValueError(
            f"Full rebuild is limited to {HARD_MAX_FULL_PAGES} pages."
        )).to_dict()

    asyncio.create_task(_full_build(client, pages))

    return tool_success({
        "status": "started",
        "mode": "full",
        "max_pages": pages,
        "next_step": "Check get_document_index_status for progress.",
    }).to_dict()


def register_document_index_tools(server: Any, client: FyiClient) -> None:
    """Register document index tools with the MCP server."""

    @server.tool(
        name="find_all_client_documents",
        description=(
            "Preferred tool for finding documents for confirmed FYI client IDs. "
            "Searches the saved index without rebuilding it for every request. "
            "Includes documents with and without jobs. "
            "Filter by FYI Year, document type, cabinet or work type. "
            "For prior-year annual accounts, search the year before the stated accounts year. "
            "For example, prior year for FY2026 is FY2025. "
            "Include only the specified client IDs unless group scope is explicitly requested. "
            "Returns document records and IDs, not original files or extracted text. "
            "Use get_document_file to download original files. "
            "Use get_document_content for supported direct text extraction. "
            "Use MarkItDown through an authorised file-transfer workflow only when conversion is needed. "
            "Link records are references rather than downloadable files. "
            "Documents without a Year are returned separately when a Year is requested. "
            "Do not guess their fiscal year. "
            "Check coverage_complete, stale and pagination indicators. "
            "Never describe incomplete results as a complete document inventory. "
            "Read-only."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    async def _find_all_client_documents(arguments: dict[str, Any]) -> dict[str, Any]:
        return await find_all_client_documents(client, arguments)

    @server.tool(
        name="get_document_index_status",
        description=(
            "Returns index availability, freshness, historical coverage and background update progress. "
            "Does not return client documents. "
            "Use to check whether an index rebuild or refresh has completed. "
            "Does not explicitly start another scan."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    async def _get_document_index_status(arguments: dict[str, Any]) -> dict[str, Any]:
        return await get_document_index_status(client, arguments)

    @server.tool(
        name="refresh_document_index",
        description=(
            "Maintenance operation for explicitly authorised operators. "
            "Do not invoke during ordinary client document searches. "
            "Quick mode checks the newest 10 pages by default. "
            "Full mode scans up to 800 pages by default. "
            "Optional max_pages allows extended historical coverage. "
            "Incomplete rebuilds preserve older saved records where available. "
            "The operation runs in the background. "
            "Check get_document_index_status for progress. "
            "Does not modify documents in FYI."
        ),
        annotations={
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    )
    async def _refresh_document_index(arguments: dict[str, Any]) -> dict[str, Any]:
        return await refresh_document_index(client, arguments)