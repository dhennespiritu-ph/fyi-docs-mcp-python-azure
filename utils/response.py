"""Response utilities for MCP tools."""

import json
import re
from typing import Any

from fyi_types import FyiApiError

# Keys that must never appear in summarised tool output
SENSITIVE_KEY_PATTERN = re.compile(
    r"secret|password|token|authorization|access.?key|api.?key", re.IGNORECASE
)


class ToolTextResult:
    """MCP tool text result."""
    def __init__(self, content: list[dict[str, str]], isError: bool = False):
        self.content = content
        self.isError = isError

    def to_dict(self) -> dict[str, Any]:
        result = {"content": self.content}
        if self.isError:
            result["isError"] = True
        return result


def summarise_record(
    record: dict[str, Any],
    preferred_keys: list[str],
) -> dict[str, Any]:
    """Pick a stable subset of fields from an FYI record for LLM-friendly summaries."""
    out: dict[str, Any] = {}
    for key in preferred_keys:
        if key in record and record[key] is not None:
            out[key] = record[key]

    # Always include id/name-like fields when present
    for key in ["id", "name", "title", "status", "email"]:
        if key not in out and key in record and record[key] is not None:
            out[key] = record[key]

    return strip_sensitive(out)


def strip_sensitive(value: Any, depth: int = 0) -> Any:
    """Recursively redact sensitive keys from a value."""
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
    return ToolTextResult(content=[{"type": "text", "text": text}])


def tool_error(err: Exception) -> ToolTextResult:
    """Create an error tool result."""
    if isinstance(err, FyiApiError):
        message = f"{err.message}{f' (HTTP {err.status})' if err.status else ''}"
    elif isinstance(err, Exception):
        message = str(err)
    else:
        message = str(err)

    return ToolTextResult(
        isError=True,
        content=[{"type": "text", "text": f"Error: {message}"}],
    )


def format_list_summary(
    resource: str,
    page: int,
    per_page: int,
    total: int,
    items: list[Any],
) -> dict[str, Any]:
    """Format a list summary for tool output."""
    return {
        "resource": resource,
        "page": page,
        "per_page": per_page,
        "total": total,
        "count": len(items),
        "items": items,
    }
