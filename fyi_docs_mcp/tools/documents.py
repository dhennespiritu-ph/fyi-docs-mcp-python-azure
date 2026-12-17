"""Document search tool for FYI Docs."""

from typing import Any

from pydantic import BaseModel, Field

from ..client import FyiClient
from ..utils.response import (
    format_list_summary,
    summarise_record,
    tool_error,
    tool_success,
)

# Keys to include in document summaries
DOC_KEYS = [
    "id",
    "name",
    "title",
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


class SearchDocumentsInput(BaseModel):
    """Input schema for search_documents tool."""
    query: str | None = Field(default=None, description="Wildcard name/title search for documents")
    entity_id: str | int | None = Field(default=None, description="Filter by client/entity id")
    cabinet_id: str | int | None = Field(default=None, description="Filter by cabinet id")
    job_id: str | int | None = Field(default=None, description="Filter by job id")
    status: str | None = Field(default=None, description="Document status filter")
    page: int | None = Field(default=None, ge=1, description="Page number (1-indexed)")
    per_page: int | None = Field(default=None, ge=1, le=100, description="Results per page (max 100 for tools)")


async def search_documents(client: FyiClient, args: SearchDocumentsInput) -> Any:
    """Search and list documents in FYI Docs."""
    try:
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

        page = args.page or 1
        per_page = args.per_page or 25

        result = await client.list("document", {
            "page": page,
            "per_page": per_page,
            "filters": filters,
        })

        items = [
            summarise_record(r, DOC_KEYS)
            for r in result.results
        ]

        return tool_success(
            format_list_summary(
                resource="document",
                page=result.page,
                per_page=result.per_page,
                total=result.total,
                items=items,
            ),
        )
    except Exception as err:
        return tool_error(err)


# Tool definition for MCP registration
SEARCH_DOCUMENTS_TOOL = {
    "name": "search_documents",
    "title": "Search FYI documents",
    "description": (
        "Search and list documents in FYI Docs. Supports name query and filters by entity (client), "
        "cabinet, job, and status. Read-only."
    ),
    "inputSchema": SearchDocumentsInput.model_json_schema(),
    "annotations": {
        "readOnlyHint": True,
        "openWorldHint": False,
    },
    "handler": search_documents,
}
