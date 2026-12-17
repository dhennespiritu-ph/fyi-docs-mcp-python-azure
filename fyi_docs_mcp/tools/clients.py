"""Client/entity search tool for FYI Docs."""

from typing import Any

from pydantic import BaseModel, Field

from ..client import FyiClient
from ..utils.response import (
    format_list_summary,
    summarise_record,
    tool_error,
    tool_success,
)

# Keys to include in client summaries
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
]


class SearchClientsInput(BaseModel):
    """Input schema for search_clients tool."""
    query: str | None = Field(default=None, description="Wildcard name search for clients (entities)")
    email: str | None = Field(default=None, description="Filter by email")
    status: str | None = Field(default=None, description="Entity/client status filter")
    page: int | None = Field(default=None, ge=1, description="Page number (1-indexed)")
    per_page: int | None = Field(default=None, ge=1, le=100, description="Results per page (max 100 for tools)")


async def search_clients(client: FyiClient, args: SearchClientsInput) -> Any:
    """Search and list clients in FYI. Clients are entities on the /entity endpoint."""
    try:
        filters: dict[str, Any] = {}
        if args.query:
            filters["name"] = args.query
        if args.email:
            filters["email"] = args.email
        if args.status:
            filters["status"] = args.status

        page = args.page or 1
        per_page = args.per_page or 25

        result = await client.list("entity", {
            "page": page,
            "per_page": per_page,
            "filters": filters,
        })

        items = [
            summarise_record(r, CLIENT_KEYS)
            for r in result.results
        ]

        return tool_success(
            format_list_summary(
                resource="entity (client)",
                page=result.page,
                per_page=result.per_page,
                total=result.total,
                items=items,
            ),
        )
    except Exception as err:
        return tool_error(err)


# Tool definition for MCP registration
SEARCH_CLIENTS_TOOL = {
    "name": "search_clients",
    "title": "Search FYI clients",
    "description": (
        "Search and list clients in FYI. Clients are entities on the /entity endpoint. Read-only."
    ),
    "inputSchema": SearchClientsInput.model_json_schema(),
    "annotations": {
        "readOnlyHint": True,
        "openWorldHint": False,
    },
    "handler": search_clients,
}
