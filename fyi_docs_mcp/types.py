"""FYI API types and models."""

from typing import Any

from pydantic import BaseModel, Field


class ListOptions(BaseModel):
    """Options for FYI list operations."""
    page: int | None = Field(default=None, ge=1)
    per_page: int | None = Field(default=None, ge=1, le=500)
    filters: dict[str, Any] = Field(default_factory=dict)


class FyiListRequest(BaseModel):
    """FYI list action payload (POST body)."""
    metadata: dict[str, Any] = Field(default_factory=dict)


class FyiListResponse(BaseModel):
    """Normalised list response (FYI uses either `results` or `result`)."""
    results: list[dict[str, Any]] = Field(default_factory=list)
    page: int = 1
    per_page: int = 25
    total: int = 0
    raw: Any = None


FyiResource = str


class FyiApiError(Exception):
    """FYI API error with status code and response body."""
    def __init__(self, message: str, status: int, body: Any = None):
        super().__init__(message)
        self.status = status
        self.body = body
