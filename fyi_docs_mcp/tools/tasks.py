"""Task listing tool for FYI Docs."""

from typing import Any

from pydantic import BaseModel, Field

from ..client import FyiClient
from ..utils.response import (
    format_list_summary,
    summarise_record,
    tool_error,
    tool_success,
)

# Keys to include in task summaries
TASK_KEYS = [
    "id",
    "name",
    "title",
    "status",
    "entity_id",
    "client_id",
    "job_id",
    "assignee",
    "assigned_to",
    "due_date",
    "created_on",
    "last_modified_on",
    "priority",
]


class ListTasksInput(BaseModel):
    """Input schema for list_tasks tool."""
    query: str | None = Field(default=None, description="Wildcard name search for tasks")
    entity_id: str | int | None = Field(default=None, description="Filter by client/entity id")
    job_id: str | int | None = Field(default=None, description="Filter by job id")
    status: str | None = Field(default=None, description="Task status filter")
    page: int | None = Field(default=None, ge=1, description="Page number (1-indexed)")
    per_page: int | None = Field(default=None, ge=1, le=100, description="Results per page (max 100 for tools)")


async def list_tasks(client: FyiClient, args: ListTasksInput) -> Any:
    """List tasks in FYI with optional name, entity, job, and status filters."""
    try:
        filters: dict[str, Any] = {}
        if args.query:
            filters["name"] = args.query
        if args.entity_id is not None:
            filters["entity_id"] = args.entity_id
        if args.job_id is not None:
            filters["job_id"] = args.job_id
        if args.status:
            filters["status"] = args.status

        page = args.page or 1
        per_page = args.per_page or 25

        result = await client.list("task", {
            "page": page,
            "per_page": per_page,
            "filters": filters,
        })

        items = [
            summarise_record(r, TASK_KEYS)
            for r in result.results
        ]

        return tool_success(
            format_list_summary(
                resource="task",
                page=result.page,
                per_page=result.per_page,
                total=result.total,
                items=items,
            ),
        )
    except Exception as err:
        return tool_error(err)


# Tool definition for MCP registration
LIST_TASKS_TOOL = {
    "name": "list_tasks",
    "title": "List FYI tasks",
    "description": "List tasks in FYI with optional name, entity, job, and status filters. Read-only.",
    "inputSchema": ListTasksInput.model_json_schema(),
    "annotations": {
        "readOnlyHint": True,
        "openWorldHint": False,
    },
    "handler": list_tasks,
}
