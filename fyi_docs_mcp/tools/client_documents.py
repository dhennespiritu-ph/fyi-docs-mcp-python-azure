"""Find all documents for a client (or its client group) tool."""

import asyncio
from typing import Any

from pydantic import BaseModel, Field

from ..client import FyiClient
from ..utils.response import tool_error, tool_success

# FYI category that holds the year (value is the category option name, e.g. "2026")
YEAR_CATEGORY_ID = 201539
PAGE_SIZE = 100
MAX_PAGES = 10
MAX_MEMBERS = 50
MAX_DOCS_RETURNED = 300
MAX_ENTITY_SCAN_PAGES = 400
ENTITY_CACHE_MINUTES = 60


class FindClientDocumentsInput(BaseModel):
    """Input schema for find_client_documents tool."""
    entity_id: str | int | None = Field(default=None, description="Client (entity) id")
    group_id: str | int | None = Field(default=None, description="Client group id (searches the whole group)")
    year: str | None = Field(default=None, description="Year to match, e.g. 2026")
    this_client_only: bool = Field(default=True, description="Default true: only the given client. Set false to include the client's whole group.")


async def fetch_all(
    client: FyiClient,
    resource: str,
    filters: dict[str, Any],
) -> tuple[list[dict[str, Any]], bool]:
    """Fetch all pages up to MAX_PAGES for a resource."""
    items: list[dict[str, Any]] = []
    for page in range(1, MAX_PAGES + 1):
        result = await client.list(resource, {
            "page": page,
            "per_page": PAGE_SIZE,
            "filters": filters,
        })
        batch = result.results
        items.extend(batch)
        if len(batch) < PAGE_SIZE:
            return items, False
    return items, True


def categories_of(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Get categories from a document."""
    return doc.get("categories", []) if isinstance(doc.get("categories"), list) else []


def year_of(doc: dict[str, Any]) -> str | None:
    """Extract year from document categories."""
    c = next((x for x in categories_of(doc) if x.get("category_id") == YEAR_CATEGORY_ID), None)
    return str(c["name"]) if c and c.get("name") is not None else None


def shape(doc: dict[str, Any], job: dict[str, Any]) -> dict[str, Any]:
    """Shape a document with job info."""
    entity = doc.get("entity", {}) or {}
    return {
        "id": doc.get("id"),
        "name": doc.get("name"),
        "document_type": doc.get("document_type"),
        "status": doc.get("status"),
        "client_id": entity.get("id") or job.get("entity_id"),
        "client_name": entity.get("name"),
        "cabinet": (doc.get("cabinet") or {}).get("name"),
        "job_id": job.get("id"),
        "job_name": job.get("name"),
        "year": year_of(doc),
        "other_categories": [
            x.get("name") for x in categories_of(doc)
            if x.get("category_id") != YEAR_CATEGORY_ID
        ],
        "thread_id": doc.get("thread_id"),
        "created_on": doc.get("created_on"),
        "last_modified_on": doc.get("last_modified_on"),
    }


async def get_entity(client: FyiClient, id: str | int) -> dict[str, Any] | None:
    """Get an entity by ID, trying both id and entity_id filters."""
    for key in ["id", "entity_id"]:
        try:
            result = await client.list("entity", {
                "page": 1,
                "per_page": PAGE_SIZE,
                "filters": {key: id},
            })
            for e in result.results:
                if str(e.get("id")) == str(id):
                    return e
        except Exception:
            continue
    return None


def group_of(e: dict[str, Any]) -> str | int | None:
    """Get group ID from entity."""
    return (
        e.get("entity_group_id")
        or (e.get("entity_group") or {}).get("id")
    )


# Entity cache
_entity_cache: dict[str, Any] | None = None


async def get_all_entities(client: FyiClient) -> tuple[list[dict[str, Any]], bool]:
    """Get all entities (with caching)."""
    global _entity_cache
    import time

    now = time.time()
    if _entity_cache and (now - _entity_cache["at"]) < ENTITY_CACHE_MINUTES * 60:
        return _entity_cache["items"], _entity_cache["truncated"]

    items: list[dict[str, Any]] = []
    reached_end = False

    for start in range(1, MAX_ENTITY_SCAN_PAGES + 1, 5):
        pages = list(range(start, min(start + 5, MAX_ENTITY_SCAN_PAGES + 1)))
        results = await asyncio.gather(*[
            client.list("entity", {"page": p, "per_page": PAGE_SIZE})
            for p in pages
        ])

        for r in results:
            batch = r.results
            items.extend(batch)
            if len(batch) < PAGE_SIZE:
                reached_end = True
                break
        if reached_end:
            break

    _entity_cache = {
        "at": now,
        "items": items,
        "truncated": not reached_end,
    }
    return items, not reached_end


async def find_group_members(
    client: FyiClient,
    group_id: str | int,
) -> tuple[list[dict[str, Any]], str, bool]:
    """Find all members of a client group."""
    # 1. Try FYI filters
    for key in ["entity_group_id", "group_id", "entity_group", "entity_group.id"]:
        try:
            first = await client.list("entity", {
                "page": 1,
                "per_page": PAGE_SIZE,
                "filters": {key: group_id},
            })
            items = first.results
            if items and all(str(group_of(e)) == str(group_id) for e in items):
                all_result = await fetch_all(client, "entity", {key: group_id})
                return all_result[0], f"FYI filter: {key}", all_result[1]
        except Exception:
            continue

    # 2. Fallback: scan full client list
    all_entities, truncated = await get_all_entities(client)
    members = [e for e in all_entities if str(group_of(e)) == str(group_id)]
    return members, "scanned full client list", truncated


async def find_client_documents(client: FyiClient, args: FindClientDocumentsInput) -> Any:
    """Find all documents for a client (or its client group)."""
    try:
        if args.entity_id is None and args.group_id is None:
            return tool_error(ValueError("Give entity_id or group_id."))

        want_group = args.group_id is not None or args.this_client_only is False

        # 1. Work out which clients to search
        group_id: str | int | None = args.group_id
        members: list[dict[str, Any]] = []
        members_truncated = False
        mode = ""
        group_method: str | None = None

        if not want_group:
            e = await get_entity(client, args.entity_id)
            members = [e or {"id": args.entity_id, "name": None}]
            mode = "this client only"
        else:
            if group_id is None:
                e = await get_entity(client, args.entity_id)
                gid = group_of(e) if e else None
                if gid is None:
                    members = [e or {"id": args.entity_id, "name": None}]
                    mode = (e and "client has no group, searched this client only") or "client lookup failed, searched by id only"
                else:
                    group_id = gid

            if group_id is not None and not members:
                g_members, method, truncated = await find_group_members(client, group_id)
                members = [e for e in g_members if e.get("is_deleted") is not True]
                members_truncated = truncated
                group_method = method
                mode = "whole client group"

                # Make sure the client asked for is always included
                if args.entity_id is not None:
                    if not any(str(m.get("id")) == str(args.entity_id) for m in members):
                        e = await get_entity(client, args.entity_id)
                        members.append(e or {"id": args.entity_id, "name": None})

        if not members:
            return tool_error(ValueError("No clients found to search."))

        if len(members) > MAX_MEMBERS:
            members_truncated = True
            members = members[:MAX_MEMBERS]

        # 2. For each client, find jobs, then the documents under each job
        docs_by_id: dict[str, dict[str, Any]] = {}
        per_client: list[dict[str, Any]] = []
        docs_truncated = False
        jobs_truncated = False

        for m in members:
            job_res = await fetch_all(client, "job", {"entity_id": m.get("id")})
            if job_res[1]:
                jobs_truncated = True
            jobs = [
                j for j in job_res[0]
                if j.get("entity_id") is None or str(j.get("entity_id")) == str(m.get("id"))
            ]

            client_docs = 0
            for i in range(0, len(jobs), 5):
                batch = jobs[i:i + 5]
                results = await asyncio.gather(*[
                    fetch_all(client, "document", {"job_id": j.get("id")})
                    for j in batch
                ])

                for res, job in zip(results, batch):
                    if res[1]:
                        docs_truncated = True
                    for d in res[0]:
                        if d.get("is_deleted") is True:
                            continue
                        key = str(d.get("id"))
                        if key not in docs_by_id:
                            docs_by_id[key] = shape(d, job)
                            client_docs += 1

            per_client.append({
                "client_id": m.get("id"),
                "jobs": len(jobs),
                "documents": client_docs,
            })

        # 3. Sort newest first and apply the year filter
        all_docs = sorted(
            docs_by_id.values(),
            key=lambda d: str(d.get("created_on", "")),
            reverse=True,
        )

        matched = all_docs
        year_not_set: list[dict[str, Any]] = []
        other_years = 0

        if args.year:
            matched = [d for d in all_docs if d.get("year") == args.year]
            year_not_set = [d for d in all_docs if d.get("year") is None]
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
            "note": "Documents not filed under any job are not included.",
        }

        return tool_success({
            "summary": summary,
            "clients": [{"id": m.get("id"), "name": m.get("name")} for m in members],
            "documents": matched[:MAX_DOCS_RETURNED],
            "year_not_set": year_not_set[:MAX_DOCS_RETURNED],
        })
    except Exception as err:
        return tool_error(err)


# Tool definition for MCP registration
FIND_CLIENT_DOCUMENTS_TOOL = {
    "name": "find_client_documents",
    "title": "Find all documents for a client (or its client group)",
    "description": (
        "Lists every document filed under the jobs of ONE client (emails, workpapers, returns, statements), "
        "with cabinet, job and year. Give entity_id (a client id). By default only that client is searched. "
        "To include every client in the same client group, set this_client_only to false, or give group_id. "
        "Optionally give a year such as 2026 to return only documents with that year set; "
        "documents with no year set are listed separately and are never guessed. "
        "Documents not filed under any job are not included. Read-only."
    ),
    "inputSchema": FindClientDocumentsInput.model_json_schema(),
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
    "handler": find_client_documents,
}
