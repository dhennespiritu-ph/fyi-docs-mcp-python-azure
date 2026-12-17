"""FYI Client Documents tool - find all documents for a client."""
import json
from typing import Any
from pydantic import BaseModel, Field

from ..client import FyiClient
from ..response import tool_error, tool_success


YEAR_CATEGORY_ID = 201539

PAGE_SIZE = 100
MAX_PAGES = 30
MAX_MEMBERS = 50
MAX_DOCS_RETURNED = 300
MAX_ENTITY_SCAN_PAGES = 400
ENTITY_CACHE_MINUTES = 60


class FindClientDocumentsInput(BaseModel):
    """Input schema for find_client_documents tool."""

    entity_id: str | int | None = Field(default=None)
    group_id: str | int | None = Field(default=None)
    year: str | None = Field(default=None)
    this_client_only: bool = Field(
        default=True,
        description="True searches only the client. False includes its group."
    )


def _as_record(value: Any) -> dict[str, Any]:
    """Convert value to dict if possible."""
    if value is None or not isinstance(value, dict):
        return {}
    return value


def _same_id(a: Any, b: Any) -> bool:
    """Check if two IDs match (string comparison)."""
    return (
        a is not None
        and b is not None
        and str(a) == str(b)
    )


def _categories_of(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Get categories from document."""
    cats = doc.get("categories")
    return cats if isinstance(cats, list) else []


def _year_of(doc: dict[str, Any]) -> str | None:
    """Extract year category from document."""
    for cat in _categories_of(doc):
        if cat.get("category_id") == YEAR_CATEGORY_ID:
            name = cat.get("name")
            return str(name) if name is not None else None
    return None


def _group_of(entity: dict[str, Any]) -> Any:
    """Extract entity group ID."""
    return (
        entity.get("entity_group_id")
        or _as_record(entity.get("entity_group")).get("id")
    )


def _entity_id_of_job(job: dict[str, Any]) -> Any:
    """Extract entity ID from job."""
    return job.get("entity_id") or _as_record(job.get("entity")).get("id")


def _job_id_of_document(doc: dict[str, Any]) -> Any:
    """Extract job ID from document."""
    return _as_record(doc.get("job")).get("id")


# Entity cache
_entity_cache: dict[str, Any] | None = None
_entity_cache_time: float = 0


async def _fetch_all(
    client: FyiClient,
    resource: str,
    filters: dict[str, Any],
    max_pages: int = MAX_PAGES,
) -> tuple[list[dict[str, Any]], bool]:
    """Fetch all pages of a resource."""
    items: list[dict[str, Any]] = []

    for page in range(1, max_pages + 1):
        result = await client.list(resource, {
            "page": page,
            "per_page": PAGE_SIZE,
            "filters": filters,
        })

        if not isinstance(result["results"], list):
            raise ValueError(f"Invalid FYI response for {resource}, page {page}")

        batch = result["results"]

        items.extend(batch)

        if len(batch) < PAGE_SIZE:
            return items, False

    return items, True


async def _get_entity(client: FyiClient, entity_id: str | int) -> dict[str, Any] | None:
    """Get a single entity by ID."""
    for key in ["id", "entity_id"]:
        try:
            result = await client.list("entity", {
                "page": 1,
                "per_page": PAGE_SIZE,
                "filters": {key: entity_id},
            })

            match = next(
                (entity for entity in result["results"] if _same_id(entity.get("id"), entity_id)),
                None
            )

            if match:
                return match

        except Exception:
            continue

    return None


async def _get_all_entities(client: FyiClient) -> tuple[list[dict[str, Any]], bool]:
    """Get all entities with caching."""
    global _entity_cache, _entity_cache_time

    import time
    now = time.time()

    if _entity_cache and (now - _entity_cache_time) < ENTITY_CACHE_MINUTES * 60:
        return _entity_cache["items"], _entity_cache["truncated"]

    result = await _fetch_all(client, "entity", {}, MAX_ENTITY_SCAN_PAGES)

    # Remove duplicates
    unique = {}
    for entity in result[0]:
        if entity.get("id") is not None:
            unique[str(entity["id"])] = entity

    _entity_cache = {
        "items": list(unique.values()),
        "truncated": result[1],
    }
    _entity_cache_time = now

    return _entity_cache["items"], _entity_cache["truncated"]


async def _find_group_members(
    client: FyiClient,
    group_id: str | int,
) -> tuple[list[dict[str, Any]], str, bool]:
    """Find all members of an entity group."""
    # Test known possible FYI filter names
    for key in [
        "entity_group_id",
        "group_id",
        "entity_group",
        "entity_group.id",
    ]:
        try:
            result = await client.list("entity", {
                "page": 1,
                "per_page": PAGE_SIZE,
                "filters": {key: group_id},
            })

            first = result["results"]

            if (
                first
                and all(_same_id(_group_of(entity), group_id) for entity in first)
            ):
                all_result = await _fetch_all(client, "entity", {key: group_id})

                members = [
                    entity
                    for entity in all_result[0]
                    if entity.get("is_deleted") is not True
                    and _same_id(_group_of(entity), group_id)
                ]

                return members, f"FYI filter: {key}", all_result[1]

        except Exception:
            continue

    # Fallback: scan the entity list and filter locally
    all_entities = await _get_all_entities(client)

    members = [
        entity
        for entity in all_entities[0]
        if entity.get("is_deleted") is not True
        and _same_id(_group_of(entity), group_id)
    ]

    return members, "scanned entity list", all_entities[1]


def _shape(doc: dict[str, Any], job: dict[str, Any], requested_client_id: Any) -> dict[str, Any]:
    """Shape document output."""
    entity = _as_record(doc.get("entity"))
    cabinet = _as_record(doc.get("cabinet"))

    return {
        "id": doc.get("id"),
        "name": doc.get("name"),
        "document_type": doc.get("document_type"),
        "status": doc.get("status"),
        "client_id": entity.get("id") or _entity_id_of_job(job) or requested_client_id,
        "client_name": entity.get("name"),
        "cabinet": cabinet.get("name"),
        "job_id": job.get("id"),
        "job_name": job.get("name"),
        "year": _year_of(doc),
        "other_categories": [
            cat.get("name")
            for cat in _categories_of(doc)
            if cat.get("category_id") != YEAR_CATEGORY_ID
        ],
        "thread_id": doc.get("thread_id"),
        "created_on": doc.get("created_on"),
        "last_modified_on": doc.get("last_modified_on"),
    }


async def find_client_documents(client: FyiClient, arguments: dict[str, Any]) -> dict[str, Any]:
    """Find FYI documents linked to client jobs."""
    try:
        args = FindClientDocumentsInput(**arguments)

        if args.entity_id is None and args.group_id is None:
            return tool_error(ValueError("Provide entity_id or group_id.")).to_dict()

        want_group = args.group_id is not None or args.this_client_only is False

        group_id: str | int | None = args.group_id
        members: list[dict[str, Any]] = []
        members_truncated = False
        mode = ""
        group_method: str | None = None

        # Determine client scope
        if not want_group:
            entity = await _get_entity(client, args.entity_id)
            members = [entity or {"id": args.entity_id, "name": None}]
            mode = "this client only"
        else:
            if group_id is None:
                entity = await _get_entity(client, args.entity_id)
                if not entity:
                    return tool_error(ValueError(
                        "Cannot identify the client's group. "
                        "Provide group_id or use this_client_only=true."
                    )).to_dict()

                found_group = _group_of(entity)
                if found_group is None:
                    members = [entity]
                    mode = "client has no group"
                else:
                    group_id = str(found_group)

            if group_id is not None and not members:
                group_result = await _find_group_members(client, group_id)
                members, group_method, members_truncated = group_result

                if members_truncated:
                    return tool_error(ValueError(
                        "The group member list is incomplete. "
                        "Cannot safely return a complete group result."
                    )).to_dict()

                mode = "whole client group"

        # Remove duplicate members
        unique_members = {}
        for member in members:
            if member.get("id") is not None:
                unique_members[str(member["id"])] = member

        members = list(unique_members.values())

        if not members:
            return tool_error(ValueError("No clients found.")).to_dict()

        if len(members) > MAX_MEMBERS:
            return tool_error(ValueError(
                f"Group contains more than {MAX_MEMBERS} clients. "
                "The search was not performed."
            )).to_dict()

        # Find jobs and documents
        documents: dict[str, dict[str, Any]] = {}
        per_client: list[dict[str, Any]] = []
        jobs_truncated = False
        docs_truncated = False

        for member in members:
            job_result = await _fetch_all(client, "job", {"entity_id": member["id"]})

            if job_result[1]:
                jobs_truncated = True

            # Only use jobs confirmed to belong to this client
            jobs = [
                job for job in job_result[0]
                if _same_id(_entity_id_of_job(job), member["id"])
            ]

            client_document_count = 0

            for i in range(0, len(jobs), 5):
                batch = jobs[i:i + 5]

                results = await asyncio.gather(*[
                    _fetch_all(client, "document", {"job_id": job["id"]})
                    for job in batch
                ])

                for result, job in zip(results, batch):
                    if result[1]:
                        docs_truncated = True

                    for doc in result[0]:
                        if doc.get("is_deleted") is True or doc.get("id") is None:
                            continue

                        # Confirm the returned document belongs to the requested job
                        if not _same_id(_job_id_of_document(doc), job["id"]):
                            continue

                        # Confirm the document's client when present
                        doc_client_id = _as_record(doc.get("entity")).get("id")
                        if doc_client_id is not None and not _same_id(doc_client_id, member["id"]):
                            continue

                        document_id = str(doc["id"])
                        if document_id not in documents:
                            documents[document_id] = _shape(doc, job, member["id"])
                            client_document_count += 1

            per_client.append({
                "client_id": member["id"],
                "jobs": len(jobs),
                "documents": client_document_count,
            })

        # Sort by creation date (newest first)
        all_docs = sorted(
            documents.values(),
            key=lambda d: str(d.get("created_on", "")),
            reverse=True,
        )

        matched = all_docs
        year_not_set: list[dict[str, Any]] = []
        other_years = 0

        if args.year:
            matched = [doc for doc in all_docs if doc.get("year") == args.year]
            year_not_set = [doc for doc in all_docs if doc.get("year") is None]
            other_years = len(all_docs) - len(matched) - len(year_not_set)

        summary = {
            "search_mode": mode,
            "group_id": group_id,
            "group_lookup_method": group_method,
            "clients_searched": len(members),
            "per_client": per_client,
            "documents_found_total": len(all_docs),
            "year_requested": args.year,
            "year_matched": len(matched) if args.year else None,
            "year_not_set": len(year_not_set) if args.year else None,
            "other_years_left_out": other_years if args.year else None,
            "clients_list_truncated": members_truncated,
            "jobs_list_truncated": jobs_truncated,
            "documents_list_truncated": docs_truncated,
            "returned_limit": MAX_DOCS_RETURNED,
            "results_truncated": len(matched) > MAX_DOCS_RETURNED,
            "coverage_complete": not members_truncated and not jobs_truncated and not docs_truncated,
            "note": (
                "Only job-linked documents are included. "
                "Use find_all_client_documents to find "
                "documents without jobs."
            ),
        }

        return tool_success({
            "summary": summary,
            "clients": [
                {"id": m["id"], "name": m.get("name")}
                for m in members
            ],
            "documents": matched[:MAX_DOCS_RETURNED],
            "year_not_set": year_not_set[:MAX_DOCS_RETURNED],
        }).to_dict()

    except Exception as err:
        return tool_error(err).to_dict()


# Import asyncio at module level for the function
import asyncio


def register_client_document_tools(server: Any, client: FyiClient) -> None:
    """Register client document tools with the MCP server."""

    @server.tool(
        name="find_client_documents",
        description=(
            "Finds documents directly from FYI that are linked to verified client jobs. "
            "By default, searches only the specified client. "
            "Include the client group only when explicitly requested or when group_id is provided. "
            "Supports filtering by FYI Year. "
            "Documents without a Year are returned separately. "
            "This tool does not include documents without jobs. "
            "For broader client document searches, including correspondence and permanent documents without jobs, "
            "prefer find_all_client_documents. "
            "Returns document records and IDs only. Does not download original files or extract text. "
            "Use get_document_file to download original files. "
            "Use get_document_content to extract supported text. "
            "Use MarkItDown through an authorised file-transfer workflow when structured conversion or OCR is needed. "
            "Treat Link records as references rather than downloadable files. "
            "Report incomplete or truncated results clearly. "
            "Read-only."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    async def _find_client_documents(arguments: dict[str, Any]) -> dict[str, Any]:
        return await find_client_documents(client, arguments)