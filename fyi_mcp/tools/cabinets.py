"""FYI Cabinet list tool."""
from typing import Any
from pydantic import BaseModel, Field

from ..client import FyiClient
from ..response import (
    format_list_summary,
    summarise_record,
    tool_error,
    tool_success,
)


# Cabinet keys to include in summaries
CABINET_KEYS = [
    "id",
    "name",
    "type",
    "is_knowledge",
    "is_deleted",
    "jobs_enabled",
    "tags_enabled",
    "created_on",
    "last_modified_on",
]

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 100


class ListCabinetsInput(BaseModel):
    """Input schema for list_cabinets tool."""

    query: str | None = Field(
        default=None,
        description="Optional cabinet name search. FYI may ignore name filters."
    )
    is_knowledge: bool | None = Field(
        default=None,
        description="True returns knowledge cabinets. False excludes knowledge cabinets."
    )
    include_deleted: bool = Field(
        default=False,
        description="Include deleted cabinets when true. Deleted cabinets are excluded by default."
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
        description="Maximum cabinets requested per page."
    )


def _as_record(value: Any) -> dict[str, Any]:
    """Convert value to dict if possible."""
    if value is None or not isinstance(value, dict):
        return {}
    return value


def _normalise(value: Any) -> str:
    """Normalize string for comparison."""
    return str(value or "").strip().lower()


def _matches_name(cabinet: dict[str, Any], query: str) -> bool:
    """Check if cabinet name matches query (wildcard-aware)."""
    name = _normalise(cabinet.get("name"))
    if not name:
        return False

    requested = _normalise(query)
    parts = [p for p in requested.split("%") if p]

    if not parts:
        return False

    position = 0
    for part in parts:
        found = name.find(part, position)
        if found == -1:
            return False
        position = found + len(part)

    return True


def _is_deleted(cabinet: dict[str, Any]) -> bool:
    """Check if cabinet is deleted."""
    return cabinet.get("is_deleted") is True


def _matches_filters(
    cabinet: dict[str, Any],
    args: dict[str, Any],
) -> bool:
    """Check if cabinet matches filters."""
    # Exclude deleted cabinets unless requested
    if not args.get("include_deleted") and _is_deleted(cabinet):
        return False

    # Verify cabinet name
    if args.get("query") and not _matches_name(cabinet, args["query"]):
        return False

    # Verify knowledge classification
    if args.get("is_knowledge") is not None:
        if not isinstance(cabinet.get("is_knowledge"), bool):
            return False
        if cabinet.get("is_knowledge") != args["is_knowledge"]:
            return False

    return True


def _has_unverified_fields(
    cabinet: dict[str, Any],
    args: dict[str, Any],
) -> bool:
    """Check if cabinet has fields that couldn't be verified against filters."""
    return (
        (args.get("query") is not None and not isinstance(cabinet.get("name"), str))
        or (args.get("is_knowledge") is not None and not isinstance(cabinet.get("is_knowledge"), bool))
        or cabinet.get("is_deleted") is None
    )


async def list_cabinets(client: FyiClient, arguments: dict[str, Any]) -> dict[str, Any]:
    """List FYI filing cabinets."""
    try:
        args = ListCabinetsInput(**arguments)

        filters: dict[str, Any] = {}

        if args.query:
            filters["name"] = args.query

        if args.is_knowledge is not None:
            filters["is_knowledge"] = args.is_knowledge

        if args.include_deleted:
            filters["include_deleted"] = True

        result = await client.list("cabinet", {
            "page": args.page,
            "per_page": args.per_page,
            "filters": filters,
        })

        if not isinstance(result["results"], list):
            raise ValueError("FYI returned an invalid cabinet list.")

        records = [
            _as_record(cabinet)
            for cabinet in result["results"]
            if cabinet.get("id") is not None
        ]

        matching = [cabinet for cabinet in records if _matches_filters(cabinet, args.model_dump())]

        # Remove duplicate cabinet records by ID
        unique = {}
        for cabinet in matching:
            unique[str(cabinet["id"])] = cabinet

        verified = list(unique.values())

        items = [summarise_record(cabinet, CABINET_KEYS) for cabinet in verified]

        summary = format_list_summary(
            resource="cabinet",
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
                "records_returned": len(verified),
                "records_excluded": len(records) - len(matching),
                "duplicate_records_removed": len(matching) - len(verified),
                "records_with_unverified_fields": sum(
                    1 for cabinet in verified if _has_unverified_fields(cabinet, args.model_dump())
                ),
                "complete_cabinet_inventory": False,
                "note": (
                    "Only the requested FYI page was checked. "
                    "FYI may ignore search filters. "
                    "Returned cabinets were checked locally. "
                    "Additional matching cabinets may exist "
                    "on other pages."
                ),
            },
        }).to_dict()

    except Exception as err:
        return tool_error(err).to_dict()


def register_cabinet_tools(server: Any, client: FyiClient) -> None:
    """Register cabinet tools with the MCP server."""

    @server.tool(
        name="list_cabinets",
        description=(
            "Lists FYI filing cabinets using optional "
            "name and knowledge-cabinet filters. "
            "Deleted cabinets are excluded by default. "
            "Set include_deleted=true to include them. "
            "FYI may ignore some filters, so returned "
            "cabinet records are checked locally. "
            "Searches one FYI page at a time and may "
            "not return every matching cabinet. "
            "Cabinets organise FYI documents, but this "
            "tool does not grant or verify individual "
            "staff access permissions. "
            "Use find_all_client_documents to find "
            "client documents by cabinet name. "
            "This tool returns cabinet information only. "
            "It does not download or convert documents. "
            "Read-only."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    async def _list_cabinets(arguments: dict[str, Any]) -> dict[str, Any]:
        return await list_cabinets(client, arguments)