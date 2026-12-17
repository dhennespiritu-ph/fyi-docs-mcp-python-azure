"""Connection tools for FYI Docs."""

from typing import Any

from pydantic import BaseModel, Field

from ..client import FyiClient
from ..utils.response import (
    format_list_summary,
    strip_sensitive,
    summarise_record,
    tool_error,
    tool_success,
)

# Generic keys for raw list
GENERIC_KEYS = [
    "id",
    "name",
    "title",
    "status",
    "type",
    "created_on",
    "last_modified_on",
    "entity_id",
    "email",
]


class RawListInput(BaseModel):
    """Input schema for fyi_raw_list tool."""
    resource: str = Field(..., min_length=1, description="FYI resource path segment, e.g. document, entity, job, task, cabinet, user, tag")
    page: int | None = Field(default=None, ge=1, description="Page number (1-indexed)")
    per_page: int | None = Field(default=None, ge=1, le=100, description="Results per page (max 100)")
    filters: dict[str, Any] | None = Field(default=None, description="Additional FYI list filters as key/value pairs")


async def check_fyi_connection(client: FyiClient, args: dict = None) -> Any:
    """Verify FYI API credentials and regional base URL by listing a single cabinet."""
    try:
        result = await client.check_connection()
        return tool_success({
            **result,
            "message": "FYI connection successful" if result["ok"] else "FYI connection failed",
        })
    except Exception as err:
        return tool_error(err)


async def fyi_raw_list(client: FyiClient, args: RawListInput) -> Any:
    """Low-level read-only list against any FYI External API resource."""
    try:
        resource = args.resource.strip("/").lower()

        # Safety: only allow simple resource path segments
        import re
        if not re.match(r"^[a-z][a-z0-9_-]*$", resource):
            return tool_error(ValueError(
                "Invalid resource name. Use a single path segment like document or entity."
            ))

        page = args.page or 1
        per_page = args.per_page or 25
        filters = args.filters or {}

        result = await client.list(resource, {
            "page": page,
            "per_page": per_page,
            "filters": filters,
        })

        items = []
        for r in result.results:
            if r and isinstance(r, dict):
                items.append(summarise_record(r, GENERIC_KEYS))
            else:
                items.append(strip_sensitive(r))

        return tool_success(
            format_list_summary(
                resource=resource,
                page=result.page,
                per_page=result.per_page,
                total=result.total,
                items=items,
            ),
        )
    except Exception as err:
        return tool_error(err)


# Tool definitions for MCP registration
CHECK_FYI_CONNECTION_TOOL = {
    "name": "check_fyi_connection",
    "title": "Check FYI connection",
    "description": "Verify FYI API credentials and regional base URL by listing a single cabinet. Does not return secrets.",
    "inputSchema": {"type": "object", "properties": {}},
    "annotations": {
        "readOnlyHint": True,
        "openWorldHint": False,
    },
    "handler": check_fyi_connection,
}

FYI_RAW_LIST_TOOL = {
    "name": "fyi_raw_list",
    "title": "FYI raw list",
    "description": (
        "Low-level read-only list against any FYI External API resource (POST list action). "
        "Use when a specialised tool is not enough. Results are summarised; secrets redacted."
    ),
    "inputSchema": RawListInput.model_json_schema(),
    "annotations": {
        "readOnlyHint": True,
        "openWorldHint": False,
    },
    "handler": fyi_raw_list,
}
