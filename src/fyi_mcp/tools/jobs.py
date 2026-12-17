"""FYI Job list tool."""
from typing import Any
from pydantic import BaseModel, Field

from ..client import FyiClient
from ..response import (
    format_list_summary,
    summarise_record,
    tool_error,
    tool_success,
)


# Job keys to include in summaries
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

DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100


class ListJobsInput(BaseModel):
    """Input schema for list_jobs tool."""

    query: str | None = Field(
        default=None,
        description="Optional job name search."
    )
    entity_id: str | int | None = Field(
        default=None,
        description="Optional FYI client/entity ID."
    )
    status: str | None = Field(
        default=None,
        description="Optional FYI job status."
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
        description="Maximum jobs requested per page."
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


def _normalise(value: Any) -> str:
    """Normalize string for comparison."""
    return str(value or "").strip().lower()


def _job_client_id(job: dict[str, Any]) -> Any:
    """Extract client ID from job."""
    return (
        _as_record(job.get("entity")).get("id")
        or job.get("entity_id")
        or job.get("client_id")
    )


def _matches_name(job: dict[str, Any], query: str) -> bool:
    """Check if job name/title matches query (wildcard-aware)."""
    name = _normalise(job.get("name") or job.get("title"))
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


def _matches_filters(
    job: dict[str, Any],
    args: dict[str, Any],
) -> bool:
    """Check if job matches filters."""
    if args.get("entity_id") is not None:
        if not _same_id(_job_client_id(job), args["entity_id"]):
            return False

    if args.get("query") and not _matches_name(job, args["query"]):
        return False

    if args.get("status"):
        if _normalise(job.get("status")) != _normalise(args["status"]):
            return False

    return True


async def list_jobs(client: FyiClient, arguments: dict[str, Any]) -> dict[str, Any]:
    """List FYI jobs."""
    try:
        args = ListJobsInput(**arguments)

        filters: dict[str, Any] = {}

        if args.query:
            filters["name"] = args.query

        if args.entity_id is not None:
            filters["entity_id"] = args.entity_id

        if args.status:
            filters["status"] = args.status

        result = await client.list("job", {
            "page": args.page,
            "per_page": args.per_page,
            "filters": filters,
        })

        if not isinstance(result["results"], list):
            raise ValueError("FYI returned an invalid job list.")

        records = [
            _as_record(job)
            for job in result["results"]
            if job.get("id") is not None and job.get("is_deleted") is not True
        ]

        matching = [job for job in records if _matches_filters(job, args.model_dump())]

        # Remove duplicate job records by ID
        unique = {}
        for job in matching:
            unique[str(job["id"])] = job

        verified = list(unique.values())

        items = []
        for job in verified:
            summary = summarise_record(job, JOB_KEYS)
            # Preserve the client ID when FYI returns it inside the entity object
            client_id = _job_client_id(job)
            if client_id is not None and summary.get("entity_id") is None:
                summary["entity_id"] = client_id
            items.append(summary)

        summary_data = format_list_summary(
            resource="job",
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
                "records_excluded": len(records) - len(matching),
                "duplicate_records_removed": len(matching) - len(verified),
                "complete_job_inventory": False,
                "note": (
                    "Only the requested FYI page was checked. "
                    "FYI may ignore search filters. "
                    "Returned jobs were checked against "
                    "the requested criteria. "
                    "Other matching jobs may exist on "
                    "different pages."
                ),
            },
        }).to_dict()

    except Exception as err:
        return tool_error(err).to_dict()


def register_job_tools(server: Any, client: FyiClient) -> None:
    """Register job tools with the MCP server."""

    @server.tool(
        name="list_jobs",
        description=(
            "Searches FYI jobs by optional name, client ID "
            "and status. "
            "FYI may ignore some filters, so returned jobs "
            "are checked locally before being returned. "
            "When a client ID is requested, jobs without "
            "a confirmed matching client ID are excluded. "
            "Searches one FYI page at a time. "
            "An empty result does not prove that a client "
            "has no jobs. "
            "Returns job records, not documents or files. "
            "Use find_all_client_documents to find client files. "
            "Read-only."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    async def _list_jobs(arguments: dict[str, Any]) -> dict[str, Any]:
        return await list_jobs(client, arguments)