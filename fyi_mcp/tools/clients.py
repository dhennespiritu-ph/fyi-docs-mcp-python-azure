"""FYI Client search tool."""
from typing import Any
from pydantic import BaseModel, Field

from ..client import FyiClient
from ..response import (
    format_list_summary,
    summarise_record,
    tool_error,
    tool_success,
)


# Client keys to include in summaries
CLIENT_KEYS = [
    "id",
    "name",
    "email",
    "status",
    "source",
    "phone",
    "created_on",
    "last_modified_on",
    "external_id",
    "client_code",
    "entity_group_id",
]

DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100


class SearchClientsInput(BaseModel):
    """Input schema for search_clients tool."""

    query: str | None = Field(
        default=None,
        description="Search FYI clients by name. Wildcard matching depends on FYI's API."
    )
    email: str | None = Field(
        default=None,
        description="Optional exact client email filter."
    )
    status: str | None = Field(
        default=None,
        description="Optional FYI client status filter."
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
        description="Maximum clients requested per page."
    )


def _as_record(value: Any) -> dict[str, Any]:
    """Convert value to dict if possible."""
    if value is None or not isinstance(value, dict):
        return {}
    return value


def _text(value: Any) -> str | None:
    """Get trimmed string or None."""
    if value is None:
        return None
    result = str(value).strip()
    return result or None


def _normalise(value: Any) -> str:
    """Normalize string for comparison."""
    return str(value or "").strip().lower()


def _matches_name(client: dict[str, Any], query: str) -> bool:
    """Check if client name matches query (wildcard-aware)."""
    name = _normalise(client.get("name"))
    if not name:
        return False

    requested = _normalise(query)
    parts = [p for p in requested.split("%") if p]  # Simple wildcard handling

    if not parts:
        return False

    position = 0
    for part in parts:
        found = name.find(part, position)
        if found == -1:
            return False
        position = found + len(part)

    return True


def _matches_known_filters(
    client: dict[str, Any],
    args: dict[str, Any],
) -> bool:
    """Check if client matches known filter values."""
    if args.get("query") and not _matches_name(client, args["query"]):
        return False

    if args.get("email"):
        if _normalise(client.get("email")) != _normalise(args["email"]):
            return False

    if args.get("status"):
        if _normalise(client.get("status")) != _normalise(args["status"]):
            return False

    return True


def _has_unverified_fields(
    client: dict[str, Any],
    args: dict[str, Any],
) -> bool:
    """Check if client has fields that couldn't be verified against filters."""
    return (
        (args.get("query") is not None and _text(client.get("name")) is None)
        or (args.get("email") is not None and _text(client.get("email")) is None)
        or (args.get("status") is not None and _text(client.get("status")) is None)
    )


async def search_clients(client: FyiClient, arguments: dict[str, Any]) -> dict[str, Any]:
    """Search FYI client/entity records."""
    try:
        args = SearchClientsInput(**arguments)

        filters: dict[str, Any] = {}

        if args.query:
            filters["name"] = args.query

        if args.email:
            filters["email"] = args.email

        if args.status:
            filters["status"] = args.status

        result = await client.list("entity", {
            "page": args.page,
            "per_page": args.per_page,
            "filters": filters,
        })

        if not isinstance(result["results"], list):
            raise ValueError("FYI returned an invalid client list.")

        records = [
            _as_record(entity)
            for entity in result["results"]
            if entity.get("id") is not None and entity.get("is_deleted") is not True
        ]

        matching = [entity for entity in records if _matches_known_filters(entity, args.model_dump())]

        # Remove duplicate entity records by ID
        unique = {}
        for entity in matching:
            unique[str(entity["id"])] = entity

        verified = list(unique.values())

        items = [summarise_record(entity, CLIENT_KEYS) for entity in verified]

        summary = format_list_summary(
            resource="entity (client)",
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
                    1 for entity in verified if _has_unverified_fields(entity, args.model_dump())
                ),
                "complete_client_inventory": False,
                "note": (
                    "Only the requested FYI page was checked. "
                    "FYI may ignore filters. "
                    "Local matching reduces unrelated results "
                    "but cannot guarantee that all matching "
                    "clients were found. "
                    "If no matches are returned, try another "
                    "page or a different search term."
                ),
            },
        }).to_dict()

    except Exception as err:
        return tool_error(err).to_dict()


def register_client_tools(server: Any, client: FyiClient) -> None:
    """Register client tools with the MCP server."""

    @server.tool(
        name="search_clients",
        description=(
            "Searches FYI client/entity records by name, "
            "email or status. "
            "FYI may ignore some search filters, so "
            "returned records are checked locally. "
            "Only records matching the supplied criteria "
            "are returned. "
            "Searches one FYI page at a time and may not "
            "find every matching client. "
            "If no clients are returned, do not assume "
            "that the client does not exist. "
            "When multiple clients share a name, "
            "confirm the correct client ID before "
            "retrieving documents. "
            "This tool finds client records only. "
            "Use find_all_client_documents to find "
            "documents for confirmed client IDs. "
            "Read-only."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    async def _search_clients(arguments: dict[str, Any]) -> dict[str, Any]:
        return await search_clients(client, arguments)