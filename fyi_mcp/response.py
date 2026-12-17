"""Response utilities for FYI MCP tools."""
import re
import json
from typing import Any


# Keys that must never appear in summarised tool output
SENSITIVE_KEY_PATTERN = re.compile(r"secret|password|token|authorization|access.?key|api.?key", re.IGNORECASE)


class ToolTextResult:
    """MCP tool text result."""

    def __init__(self, content: str, is_error: bool = False):
        self.content = [{"type": "text", "text": content}]
        self.is_error = is_error

    def to_dict(self) -> dict[str, Any]:
        result = {"content": self.content}
        if self.is_error:
            result["isError"] = True
        return result


def summarise_record(record: dict[str, Any], preferred_keys: list[str]) -> dict[str, Any]:
    """Pick a stable subset of fields from an FYI record for LLM-friendly summaries."""
    out: dict[str, Any] = {}

    # Add preferred keys
    for key in preferred_keys:
        if key in record and record[key] is not None:
            out[key] = record[key]

    # Always include id/name-like fields when present
    for key in ["id", "name", "title", "status", "email"]:
        if key not in out and key in record and record[key] is not None:
            out[key] = record[key]

    return strip_sensitive(out)


def strip_sensitive(value: Any, depth: int = 0) -> Any:
    """Recursively strip sensitive keys from response data."""
    if depth > 6:
        return "[truncated]"

    if isinstance(value, list):
        return [strip_sensitive(v, depth + 1) for v in value]

    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if SENSITIVE_KEY_PATTERN.search(k):
                out[k] = "[redacted]"
            else:
                out[k] = strip_sensitive(v, depth + 1)
        return out

    return value


def tool_success(payload: Any) -> ToolTextResult:
    """Create a successful tool result."""
    if isinstance(payload, str):
        text = payload
    else:
        text = json.dumps(payload, indent=2, default=str)
    return ToolTextResult(text, is_error=False)


def tool_error(err: Exception) -> ToolTextResult:
    """Create an error tool result."""
    if hasattr(err, "status") and hasattr(err, "message"):
        # FyiApiError
        message = f"{err.message}{f' (HTTP {err.status})' if err.status else ''}"
    elif isinstance(err, Exception):
        message = str(err)
    else:
        message = str(err)

    return ToolTextResult(f"Error: {message}", is_error=True)


def format_list_summary(
    resource: str,
    page: int,
    per_page: int,
    total: int,
    items: list[Any],
) -> dict[str, Any]:
    """Format a standard list summary response."""
    return {
        "resource": resource,
        "page": page,
        "per_page": per_page,
        "total": total,
        "count": len(items),
        "items": items,
    }