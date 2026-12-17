"""Job listing tool for FYI Docs."""

from typing import Any

from pydantic import BaseModel, Field

from ..client import FyiClient
from ..utils.response import (
    format_list_summary,
    summarise_record,
    tool_error,
    tool_success,
)

# Keys to include in job summaries
JOB_KEYS = [
    "id",
    "name",
    "title",
    "status",
    "state",
    "entity_id",
    "client_id",
    "job_type",
    "job_type_id",
    "created_on",
    "last_modified_on",
    "due_date",
    "start_date",
]


class ListJobsInput(BaseModel):
    """Input schema for list_jobs tool."""
    query: str | None = Field(default=None, description="Wildcard name search for jobs")
    entity_id: str | int | None = Field(default=None, description="Filter by client/entity id")
    status: str | None = Field(default=None, description="Job status filter")
    page: int | None = Field(default=None, ge=1, description="Page number (1-indexed)")
    per_page: int | None = Field(default=None, ge=1, le=100, description="Results per page (max 100 for tools)")


async def list_jobs(client: FyiClient, args: ListJobsInput) -> Any:
    """List jobs in FYI with optional name, entity, and status filters."""
    try:
        filters: dict[str, Any] = {}
        if args.query:
            filters["name"] = args.query
        if args.entity_id is not None:
            filters["entity_id"] = args.entity_id
        if args.status:
            filters["status"] = args.status

        page = args.page or 1
        per_page = args.per_page or 25

        result = await client.list("job", {
            "page": page,
            "per_page": per_page,
            "filters": filters,
        })

        items = [
            summarise_record(r, JOB_KEYS)
            for r in result.results
        ]

        return tool_success(
            format_list_summary(
                resource="job",
                page=result.page,
                per_page=result.per_page,
                total=result.total,
                items=items,
            ),
        )
    except Exception as err:
        return tool_error(err)


# Tool definition for MCP registration
LIST_JOBS_TOOL = {
    "name": "list_jobs",
    "title": "List FYI jobs",
    "description": "List jobs in FYI with optional name, entity, and status filters. Read-only.",
    "inputSchema": ListJobsInput.model_json_schema(),
    "annotations": {
        "readOnlyHint": True,
        "openWorldHint": False,
    },
    "handler": list_jobs,
}
