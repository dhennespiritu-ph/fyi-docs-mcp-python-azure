"""FYI Connection check and raw list tools."""
from typing import Any
from pydantic import BaseModel, Field

from ..client import FyiClient
from ..response import (
    format_list_summary,
    strip_sensitive,
    summarise_record,
    tool_error,
    tool_success,
)


# Allowed resources for raw list
ALLOWED_RESOURCES = [
    "document",
    "entity",
    "job",
    "task",
    "cabinet",
    "tag",
]

ALLOWED_RESOURCE_SET = set(ALLOWED_RESOURCES)

ALLOWED_FILTERS = {
    "id", "name", "entity_id", "client_id", "job_id",
    "cabinet_id", "status", "is_knowledge", "is_deleted",
    "include_deleted", "email",
}

GENERIC_KEYS = [
    "id", "name", "title", "status", "type", "document_type",
    "created_on", "last_modified_on", "entity_id", "client_id",
    "job_id", "cabinet_id", "is_knowledge", "is_deleted",
]

DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100


class RawListInput(BaseModel):
    """Input schema for fyi_raw_list tool."""

    resource: str = Field(
        description=(
            "Approved FYI resource to list. "
            "This is a diagnostic tool, not the "
            "preferred client document search."
        )
    )
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)
    filters: dict[str, Any] | None = Field(
        default=None,
        description="Optional simple FYI list filters. Only approved filter names and simple values are accepted."
    )

    def model_post_init(self, __context: Any) -> None:
        if self.resource not in ALLOWED_RESOURCE_SET:
            raise ValueError(
                "Unsupported FYI resource. "
                "Allowed: document, entity, job, task, cabinet and tag."
            )


def _as_record(value: Any) -> dict[str, Any]:
    """Convert value to dict if possible."""
    if value is None or not isinstance(value, dict):
        return {}
    return value


def _validate_filters(filters: dict[str, Any]) -> dict[str, Any]:
    """Validate and sanitize filters."""
    if len(filters) > 10:
        raise ValueError("A maximum of 10 filters is allowed.")

    result: dict[str, Any] = {}

    for key, value in filters.items():
        if key not in ALLOWED_FILTERS:
            raise ValueError(f"Unsupported FYI filter: {key}")

        if isinstance(value, str) and value.strip() == "":
            raise ValueError(f"Filter {key} cannot be empty.")

        result[key] = value

    return result


def _safe_error(err: Exception) -> dict[str, Any]:
    """Create a safe error response without exposing internals."""
    import logging
    logger = logging.getLogger(__name__)
    logger.error("[fyi] raw list operation failed: %s", type(err).__name__)

    return tool_error(
        Exception(
            "The FYI operation could not be completed. "
            "Check the server logs or connection status."
        )
    ).to_dict()


async def check_fyi_connection(client: FyiClient, arguments: dict[str, Any]) -> dict[str, Any]:
    """Check FYI API connection."""
    try:
        result = await client.check_connection()

        return tool_success({
            "ok": result["ok"],
            "status": result["status"],
            "region": result["region"],
            "sampleTotal": result.get("sampleTotal"),
            "message": "FYI connection successful" if result["ok"] else "FYI connection failed",
        }).to_dict()

    except Exception as err:
        return _safe_error(err)


async def fyi_raw_list(client: FyiClient, arguments: dict[str, Any]) -> dict[str, Any]:
    """Restricted raw list for approved FYI resources."""
    try:
        args = RawListInput(**arguments)

        resource = args.resource

        filters = _validate_filters(args.filters or {})

        result = await client.list(
            resource,
            {
                "page": args.page,
                "per_page": args.per_page,
                "filters": filters,
            },
        )

        if not isinstance(result["results"], list):
            raise ValueError("FYI returned an invalid list response.")

        records = result["results"]

        items = []
        for record in records:
            if record is not None and isinstance(record, dict):
                items.append(summarise_record(_as_record(record), GENERIC_KEYS))
            else:
                items.append(strip_sensitive(record))

        summary = format_list_summary(
            resource=resource,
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
                "records_returned": len(items),
                "filters_verified": False,
                "complete_inventory": False,
                "note": (
                    "FYI may ignore requested filters. "
                    "Returned records have not been "
                    "independently checked against every "
                    "filter. Only the requested page "
                    "was retrieved."
                ),
            },
        }).to_dict()

    except Exception as err:
        return _safe_error(err)


def register_connection_tools(server: Any, client: FyiClient) -> None:
    """Register connection tools with the MCP server."""

    @server.tool(
        name="check_fyi_connection",
        description=(
            "Checks whether the configured FYI API "
            "credentials and regional connection work. "
            "Performs a small read-only cabinet request. "
            "Returns connection status without exposing "
            "credentials. "
            "Does not download documents, rebuild the "
            "document index or modify FYI."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    async def _check_fyi_connection(arguments: dict[str, Any]) -> dict[str, Any]:
        return await check_fyi_connection(client, arguments)

    @server.tool(
        name="fyi_raw_list",
        description=(
            "Restricted diagnostic tool for listing "
            "approved FYI resources: document, entity, "
            "job, task, cabinet and tag. "
            "Use only when a specialised tool cannot "
            "provide the required information. "
            "FYI may ignore filters, so returned records "
            "are not automatically verified matches. "
            "This tool checks one FYI page at a time "
            "and does not guarantee complete results. "
            "Returns selected metadata only, with "
            "sensitive field names redacted. "
            "Does not retrieve original document files "
            "or convert them using MarkItDown. "
            "Prefer find_all_client_documents for "
            "client document searches. "
            "Read-only."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    async def _fyi_raw_list(arguments: dict[str, Any]) -> dict[str, Any]:
        return await fyi_raw_list(client, arguments)