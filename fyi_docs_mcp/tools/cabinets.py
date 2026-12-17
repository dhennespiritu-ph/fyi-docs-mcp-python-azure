"""Cabinet listing tool for FYI Docs."""

from typing import Any

from pydantic import BaseModel, Field

from ..client import FyiClient
from ..utils.response import (
    format_list_summary,
    summarise_record,
    tool_error,
    tool_success,
)

# Keys to include in cabinet summaries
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


class ListCabinetsInput(BaseModel):
    """Input schema for list_cabinets tool."""
    query: str | None = Field(default=None, description="Wildcard name search for cabinets")
    is_knowledge: bool | None = Field(default=None, description="If true, only knowledge cabinets; if false, exclude them")
    include_deleted: bool | None = Field(default=None, description="Include soft-deleted cabinets")
    page: int | None = Field(default=None, ge=1, description="Page number (1-indexed)")
    per_page: int | None = Field(default=None, ge=1, le=100, description="Results per page (max 100 for tools)")


async def list_cabinets(client: FyiClient, args: ListCabinetsInput) -> Any:
    """List filing cabinets in FYI. Cabinets organise documents and control access."""
    try:
        filters: dict[str, Any] = {}
        if args.query:
            filters["name"] = args.query
        if args.is_knowledge is not None:
            filters["is_knowledge"] = args.is_knowledge
        if args.include_deleted is not None:
            filters["include_deleted"] = args.include_deleted

        page = args.page or 1
        per_page = args.per_page or 50

        result = await client.list("cabinet", {
            "page": page,
            "per_page": per_page,
            "filters": filters,
        })

        items = [
            summarise_record(r, CABINET_KEYS)
            for r in result.results
        ]

        return tool_success(
            format_list_summary(
                resource="cabinet",
                page=result.page,
                per_page=result.per_page,
                total=result.total,
                items=items,
            ),
        )
    except Exception as err:
        return tool_error(err)


# Tool definition for MCP registration
LIST_CABINETS_TOOL = {
    "name": "list_cabinets",
    "title": "List FYI cabinets",
    "description": "List filing cabinets in FYI. Cabinets organise documents and control access. Read-only.",
    "inputSchema": ListCabinetsInput.model_json_schema(),
    "annotations": {
        "readOnlyHint": True,
        "openWorldHint": False,
    },
    "handler": list_cabinets,
}
