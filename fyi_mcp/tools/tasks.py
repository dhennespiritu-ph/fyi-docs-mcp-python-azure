"""FYI Task list tool."""
from typing import Any
from pydantic import BaseModel, Field

from ..client import FyiClient
from ..response import (
    format_list_summary,
    summarise_record,
    tool_error,
    tool_success,
)


# Task keys to include in summaries
TASK_KEYS = [
    "id",
    "name",
    "title",
    "subject",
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

DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100
MAX_DETAIL_CHECKS = 25
DETAIL_BATCH_SIZE = 5
REQUEST_TIMEOUT_MS = 30_000


class ListTasksInput(BaseModel):
    """Input schema for list_tasks tool."""

    query: str | None = Field(
        default=None,
        description="Optional task name or subject search."
    )
    entity_id: str | int | None = Field(
        default=None,
        description="Optional FYI client/entity ID."
    )
    job_id: str | int | None = Field(
        default=None,
        description="Optional FYI job ID."
    )
    status: str | None = Field(
        default=None,
        description="Optional FYI task status."
    )
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)


def _as_record(value: Any) -> dict[str, Any]:
    """Convert value to dict if possible."""
    if value is None or not isinstance(value, dict):
        return {}
    return value


def _same_id(a: Any, b: Any) -> bool:
    """Check if two IDs match (string comparison)."""
    return a is not None and b is not None and str(a) == str(b)


def _normalise(value: Any) -> str:
    """Normalize string for comparison."""
    return str(value or "").strip().lower()


def _task_client_id(task: dict[str, Any]) -> Any:
    """Extract client ID from task."""
    return (
        _as_record(task.get("entity")).get("id")
        or task.get("entity_id")
        or task.get("client_id")
        or _as_record(task.get("job")).get("entity_id")
    )


def _task_job_id(task: dict[str, Any]) -> Any:
    """Extract job ID from task."""
    return (
        _as_record(task.get("job")).get("id")
        or task.get("job_id")
    )


def _task_name(task: dict[str, Any]) -> str:
    """Get normalized task name."""
    return _normalise(
        task.get("subject")
        or task.get("name")
        or task.get("title")
    )


def _matches_name(task: dict[str, Any], query: str) -> bool:
    """Check if task name matches query (wildcard-aware)."""
    name = _task_name(task)
    if not name:
        return False

    parts = [p for p in _normalise(query).split("%") if p]
    if not parts:
        return False

    position = 0
    for part in parts:
        found = name.find(part, position)
        if found == -1:
            return False
        position = found + len(part)

    return True


def _matches_filters(
    task: dict[str, Any],
    args: dict[str, Any],
) -> bool:
    """Check if task matches filters."""
    if args.get("entity_id") is not None:
        if not _same_id(_task_client_id(task), args["entity_id"]):
            return False

    if args.get("job_id") is not None:
        if not _same_id(_task_job_id(task), args["job_id"]):
            return False

    if args.get("query") and not _matches_name(task, args["query"]):
        return False

    if args.get("status"):
        if _normalise(task.get("status")) != _normalise(args["status"]):
            return False

    return True


def _needs_details(
    task: dict[str, Any],
    args: dict[str, Any],
) -> bool:
    """Check if task details need to be fetched for verification."""
    return (
        (args.get("entity_id") is not None and _task_client_id(task) is None)
        or (args.get("job_id") is not None and _task_job_id(task) is None)
        or (args.get("query") is not None and not _task_name(task))
    )


async def _get_task_details(client: FyiClient, task_id: str) -> dict[str, Any]:
    """Get task details from FYI API."""
    headers = client._headers()
    base_url = client.base_url.rstrip("/")
    url = f"{base_url}/task"

    import json
    body = json.dumps({
        "metadata": {
            "action": {"value": "get"},
            "data": {"id": task_id},
        },
    })

    http_client = await client._get_client()
    response = await http_client.post(
        url,
        headers={**headers, "Content-Type": "application/json"},
        content=body,
        timeout=REQUEST_TIMEOUT_MS / 1000,
    )

    if not response.is_success:
        raise ValueError(f"FYI task detail request failed ({response.status_code}).")

    json_data = response.json()
    task = _as_record(json_data.get("data"))

    if not _same_id(task.get("id"), task_id):
        raise ValueError("FYI returned unexpected task details.")

    return task


async def list_tasks(client: FyiClient, arguments: dict[str, Any]) -> dict[str, Any]:
    """List and verify FYI tasks."""
    try:
        args = ListTasksInput(**arguments)

        filters: dict[str, Any] = {}

        if args.query:
            filters["name"] = args.query

        if args.entity_id is not None:
            filters["entity_id"] = args.entity_id

        if args.job_id is not None:
            filters["job_id"] = args.job_id

        if args.status:
            filters["status"] = args.status

        result = await client.list("task", {
            "page": args.page,
            "per_page": args.per_page,
            "filters": filters,
        })

        if not isinstance(result["results"], list):
            raise ValueError("FYI returned an invalid task list.")

        records = [
            _as_record(task)
            for task in result["results"]
            if task.get("id") is not None and task.get("is_deleted") is not True
        ]

        # Remove duplicates
        unique = {}
        for task in records:
            unique[str(task["id"])] = task

        candidates = list(unique.values())

        detail_checks = 0
        detail_failures = 0
        unverified = 0
        verified: list[dict[str, Any]] = []

        for i in range(0, len(candidates), DETAIL_BATCH_SIZE):
            batch = candidates[i:i + DETAIL_BATCH_SIZE]

            processed = []
            for task in batch:
                if not _needs_details(task, args.model_dump()):
                    processed.append({"task": task, "verified": True})
                    continue

                if detail_checks >= MAX_DETAIL_CHECKS:
                    unverified += 1
                    processed.append({"task": task, "verified": False})
                    continue

                detail_checks += 1

                try:
                    details = await _get_task_details(client, str(task["id"]))
                    processed.append({"task": details, "verified": True})
                except Exception:
                    detail_failures += 1
                    processed.append({"task": task, "verified": False})

            for item in processed:
                if not item["verified"]:
                    continue
                if not _matches_filters(item["task"], args.model_dump()):
                    continue
                verified.append(item["task"])

        items = []
        for task in verified:
            summary = summarise_record(task, TASK_KEYS)

            client_id = _task_client_id(task)
            job_id = _task_job_id(task)

            if client_id is not None:
                summary["entity_id"] = client_id
            if job_id is not None:
                summary["job_id"] = job_id

            items.append(summary)

        summary_data = format_list_summary(
            resource="task",
            page=result["page"],
            per_page=result["per_page"],
            total=result["total"],
            items=items,
        )

        return tool_success({
            **summary_data,
            "verification": {
                "requested_page": args.page,
                "requested_per_page": args.per_page,
                "records_received": len(records),
                "records_returned": len(verified),
                "detail_checks": detail_checks,
                "detail_failures": detail_failures,
                "unverified_due_to_limit": unverified,
                "complete_task_inventory": False,
                "note": (
                    "Only one FYI task-list page was inspected. "
                    "Individual task details were retrieved where needed, "
                    "up to the configured limit. "
                    "FYI may ignore list filters. "
                    "Additional matching tasks may exist elsewhere."
                ),
            },
        }).to_dict()

    except Exception as err:
        return tool_error(err).to_dict()


def register_task_tools(server: Any, client: FyiClient) -> None:
    """Register task tools with the MCP server."""

    @server.tool(
        name="list_tasks",
        description=(
            "Lists FYI tasks using optional name, client, "
            "job and status filters. "
            "FYI may ignore filters or omit client/job "
            "relationships in list results. "
            "When necessary, retrieves individual task details "
            "to verify relationships, limited to 25 tasks per call. "
            "Only verified matching tasks are returned when "
            "client or job filters are supplied. "
            "This is a page-level search, not a complete task inventory. "
            "An empty result does not prove that a client has no tasks. "
            "Returns task information, not original documents. "
            "Read-only."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    async def _list_tasks(arguments: dict[str, Any]) -> dict[str, Any]:
        return await list_tasks(client, arguments)