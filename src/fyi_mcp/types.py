"""Type definitions for FYI API."""
from typing import TypeVar, Generic, TypedDict
from dataclasses import dataclass


T = TypeVar("T")


class FyiListRequest(TypedDict):
    """FYI list action payload (POST body)."""
    metadata: dict


class FyiListResponse(TypedDict, Generic[T]):
    """Normalised list response (FYI uses either `results` or `result`)."""
    results: list[T]
    page: int
    per_page: int
    total: int
    raw: object


FyiResource = str  # "document", "entity", "job", "task", "cabinet", etc.


class ListOptions(TypedDict, total=False):
    """Options for FYI list requests."""
    page: int
    per_page: int
    filters: dict[str, object]


class FyiApiError(Exception):
    """FYI API error with status code and response body."""

    def __init__(self, message: str, status: int, body: object = None):
        super().__init__(message)
        self.status = status
        self.body = body