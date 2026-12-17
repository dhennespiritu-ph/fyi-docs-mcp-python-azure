"""FYI Document search tool."""
from typing import Any
from pydantic import BaseModel, Field

from ..client import FyiClient
from ..response import (
    format_list_summary,
    summarise_record,
    tool_error,
    tool_success,
)


# Document keys to include in summaries
DOC_KEYS = [
    "id",
    "name",
    "title",
    "document_type",
    "status",
    "cabinet_id",
    "entity_id",
    "client_id",
    "job_id",
    "created_on",
    "last_modified_on",
    "keywords",
    "type",
    "source",
]

DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100


class SearchDocumentsInput(BaseModel):
    """Input schema for search_documents tool."""

    query: str | None = Field(
        default=None,
        description="Optional FYI document name/title search. FYI may not honour every search filter."
    )
    entity_id: str | int | None = Field(
        default=None,
        description="Optional client/entity ID. For reliable client document searches, prefer find_all_client_documents."
    )
    cabinet_id: str | int | None = Field(
        default=None,
        description="Optional FYI cabinet ID."
    )
    job_id: str | int | None = Field(
        default=None,
        description="Optional FYI job ID."
    )
    status: str | None = Field(
        default=None,
        description="Optional FYI document status."
    )
    page: int = Field(
        default=1,
        ge=1,
        description="FYI page number, starting at 1."
    )
    per_page: int = Field(
        default=DEFAULT_PAGE_SIZE,
        ge=1,
        le=MAX_PAGE_SIZE,
        description="Maximum documents requested per page."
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


def _entity_id(doc: dict[str, Any]) -> Any:
    """Extract entity ID from document."""
    return (
        _as_record(doc.get("entity")).get("id")
        or doc.get("entity_id")
        or doc.get("client_id")
    )


def _cabinet_id(doc: dict[str, Any]) -> Any:
    """Extract cabinet ID from document."""
    return (
        _as_record(doc.get("cabinet")).get("id")
        or doc.get("cabinet_id")
    )


def _job_id(doc: dict[str, Any]) -> Any:
    """Extract job ID from document."""
    return (
        _as_record(doc.get("job")).get("id")
        or doc.get("job_id")
    )


def _matches_known_filters(
    doc: dict[str, Any],
    args: dict[str, Any],
) -> bool:
    """Check if document matches known filter values."""
    if args.get("entity_id") is not None and _entity_id(doc) is not None:
        if not _same_id(_entity_id(doc), args["entity_id"]):
            return False

    if args.get("cabinet_id") is not None and _cabinet_id(doc) is not None:
        if not _same_id(_cabinet_id(doc), args["cabinet_id"]):
            return False

    if args.get("job_id") is not None and _job_id(doc) is not None:
        if not _same_id(_job_id(doc), args["job_id"]):
            return False

    if args.get("status") is not None and doc.get("status") is not None:
        if str(doc["status"]).lower() != str(args["status"]).lower():
            return False

    # Don't try to reproduce FYI wildcard matching locally
    return True


def _has_unverified_filters(
    doc: dict[str, Any],
    args: dict[str, Any],
) -> bool:
    """Check if document has fields that couldn't be verified against filters."""
    return (
        (args.get("entity_id") is not None and _entity_id(doc) is None)
        or (args.get("cabinet_id") is not None and _cabinet_id(doc) is None)
        or (args.get("job_id") is not None and _job_id(doc) is None)
        or (args.get("status") is not None and doc.get("status") is None)
        or args.get("query") is not None
    )


async def search_documents(client: FyiClient, arguments: dict[str, Any]) -> dict[str, Any]:
    """Search FYI document records."""
    try:
        args = SearchDocumentsInput(**arguments)

        filters: dict[str, Any] = {}

        if args.query:
            filters["name"] = args.query

        if args.entity_id is not None:
            filters["entity_id"] = args.entity_id

        if args.cabinet_id is not None:
            filters["cabinet_id"] = args.cabinet_id

        if args.job_id is not None:
            filters["job_id"] = args.job_id

        if args.status:
            filters["status"] = args.status

        result = await client.list("document", {
            "page": args.page,
            "per_page": args.per_page,
            "filters": filters,
        })

        if not isinstance(result["results"], list):
            raise ValueError("FYI returned an invalid document list.")

        records = [
            _as_record(doc)
            for doc in result["results"]
            if doc.get("id") is not None and doc.get("is_deleted") is not True
        ]

        matching = [doc for doc in records if _matches_known_filters(doc, args.model_dump())]
        unverified = [doc for doc in matching if _has_unverified_filters(doc, args.model_dump())]

        items = [summarise_record(doc, DOC_KEYS) for doc in matching]

        summary = format_list_summary(
            resource="document",
            page=result["page"],
            per_page=result["per_page"],
            total=result["total"],
            items=items,
        )

        return tool_success({
            **summary,
            "verification": {
                "requested_page": args.page,
                "requested_per_page": args.per_page,
                "records_received": len(records),
                "records_returned": len(matching),
                "records_excluded_by_known_conflicts": len(records) - len(matching),
                "records_with_unverified_filters": len(unverified),
                "complete_client_inventory": False,
                "note": (
                    "FYI filters may be ignored. Only this returned page was checked. "
                    "Missing fields and wildcard name matching cannot be fully verified here. "
                    "Use find_all_client_documents for client-wide searches."
                ),
            },
        }).to_dict()

    except Exception as err:
        return tool_error(err).to_dict()


# Tool registration function
def register_document_tools(server: Any, client: FyiClient) -> None:
    """Register document tools with the MCP server."""

    @server.tool(
        name="search_documents",
        description=(
            "Searches FYI's document-list endpoint using optional "
            "name, client, cabinet, job and status filters. "
            "FYI may ignore some filters. "
            "Records with known conflicting filter values are excluded. "
            "Records with missing fields or unverified name matching "
            "are identified as unverified. "
            "This tool searches one FYI page at a time and does not "
            "guarantee a complete client document inventory. "
            "For reliable client and fiscal-year searches, "
            "prefer find_all_client_documents. "
            "This tool returns document records only. "
            "Use get_document_file to download original files. "
            "Use get_document_content for supported direct text extraction. "
            "MarkItDown is for document conversion, not downloading. "
            "Link records are references rather than downloadable files. "
            "Read-only."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    async def _search_documents(arguments: dict[str, Any]) -> dict[str, Any]:
        return await search_documents(client, arguments)