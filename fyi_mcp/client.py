"""HTTP client for the FYI External API."""
import asyncio
import json
import logging
from typing import Any, TypeVar, Generic

import httpx

from .config import get_base_url, get_headers, get_region
from .types import FyiApiError, FyiListResponse, FyiResource, ListOptions

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Configuration constants
REQUEST_TIMEOUT_MS = 30_000
MAX_ATTEMPTS = 3
MAX_RETRY_DELAY_MS = 30_000
DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 500


def _retry_after_ms(value: str | None) -> int:
    """Parse Retry-After header value to milliseconds."""
    if not value:
        return 0

    # Try seconds
    try:
        seconds = float(value)
        if seconds >= 0:
            return int(seconds * 1000)
    except ValueError:
        pass

    # Try HTTP date
    try:
        from email.utils import parsedate_to_datetime
        date = parsedate_to_datetime(value)
        return max(0, int((date.timestamp() - asyncio.get_event_loop().time()) * 1000))
    except Exception:
        pass

    return 0


def _is_retryable_status(status: int) -> bool:
    """Check if HTTP status is retryable."""
    return status in (408, 429, 500, 502, 503, 504)


def _normalise_list_response(
    json_data: Any,
    requested_page: int,
    requested_per_page: int,
) -> FyiListResponse[T]:
    """Normalize FYI list response to standard format."""
    if not isinstance(json_data, dict):
        raise ValueError("FYI returned an invalid list response.")

    # FYI uses either `results` or `result`
    results_raw = json_data.get("results") or json_data.get("result")

    if not isinstance(results_raw, list):
        raise ValueError("FYI list response does not contain a valid results array.")

    results: list[T] = results_raw  # type: ignore

    total = json_data.get("total")
    if not isinstance(total, int) or total < 0:
        total = len(results)

    page = json_data.get("page")
    if not isinstance(page, int) or page < 1:
        page = requested_page

    per_page = json_data.get("per_page")
    if not isinstance(per_page, int) or per_page < 1:
        per_page = requested_per_page

    return {
        "results": results,
        "page": page,
        "per_page": per_page,
        "total": total,
        "raw": json_data,
    }


class FyiClient:
    """HTTP client for the FYI External API.

    Preserves existing authentication and method compatibility.
    """

    def __init__(self) -> None:
        self._base_url = get_base_url()
        self._region = get_region()
        self._client: httpx.AsyncClient | None = None

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def region(self) -> str:
        return self._region

    async def _get_client(self) -> httpx.AsyncClient:
        """Get or create the HTTP client."""
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(REQUEST_TIMEOUT_MS / 1000),
                follow_redirects=False,
            )
        return self._client

    def _headers(self) -> dict[str, str]:
        """Build request headers with authentication."""
        return get_headers()

    async def close(self) -> None:
        """Close the HTTP client."""
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def list(
        self,
        resource: FyiResource,
        options: ListOptions = {},
    ) -> FyiListResponse[dict[str, Any]]:
        """List FYI resources with pagination and filters.

        Args:
            resource: FYI resource type (document, entity, job, task, cabinet, etc.)
            options: Pagination and filter options

        Returns:
            Normalized list response with results, page info, and total count
        """
        page = options.get("page", 1)
        per_page = min(max(options.get("per_page", DEFAULT_PAGE_SIZE), 1), MAX_PAGE_SIZE)

        if not isinstance(page, int) or page < 1:
            raise ValueError("FYI page must be a positive integer.")

        filters = options.get("filters", {})

        data: dict[str, Any] = {
            "page": page,
            "per_page": per_page,
        }

        # Add non-empty filters
        for key, value in filters.items():
            if value not in (None, "", []):
                data[key] = value

        path = resource.strip("/")
        if not path or not path.replace("_", "").replace("-", "").isalnum():
            raise ValueError("Invalid FYI resource path.")

        url = f"{self._base_url.rstrip('/')}/{path}"

        body = json.dumps({
            "metadata": {
                "action": {"value": "list"},
                "data": data,
            },
        })

        # Retry only temporary failures
        for attempt in range(1, MAX_ATTEMPTS + 1):
            client = await self._get_client()

            try:
                response = await client.post(
                    url,
                    headers=self._headers(),
                    content=body,
                )

            except (httpx.TimeoutException, httpx.NetworkError, httpx.RequestError) as err:
                if attempt < MAX_ATTEMPTS:
                    await asyncio.sleep(attempt * 1.0)
                    continue
                raise FyiApiError(
                    "FYI request failed due to a network or connection error.",
                    0,
                    None,
                ) from err

            if not response.is_success:
                status = response.status_code
                retryable = _is_retryable_status(status)
                retry_delay = _retry_after_ms(response.headers.get("retry-after"))

                if retryable and attempt < MAX_ATTEMPTS:
                    if retry_delay > MAX_RETRY_DELAY_MS:
                        raise FyiApiError(
                            "FYI requested an extended retry delay.",
                            status,
                            None,
                        )
                    await asyncio.sleep(max(attempt * 1.0, retry_delay / 1000))
                    continue

                raise FyiApiError(
                    f"FYI API returned HTTP {status} on /{path}.",
                    status,
                    None,
                )

            try:
                json_data = response.json()
            except json.JSONDecodeError as err:
                raise FyiApiError(
                    "FYI returned an invalid JSON response.",
                    response.status_code,
                    None,
                ) from err

            try:
                return _normalise_list_response(json_data, page, per_page)
            except ValueError as err:
                raise FyiApiError(
                    "FYI returned an unexpected list response.",
                    response.status_code,
                    None,
                ) from err

        raise FyiApiError(
            "FYI request failed after retry attempts.",
            0,
            None,
        )

    async def check_connection(self) -> dict[str, Any]:
        """Check FYI API connection with a small cabinet request."""
        try:
            result = await self.list("cabinet", {"page": 1, "per_page": 1})
            return {
                "ok": True,
                "status": 200,
                "baseUrl": self._base_url,
                "region": self._region,
                "sampleTotal": result["total"],
            }
        except FyiApiError as err:
            return {
                "ok": False,
                "status": err.status,
                "baseUrl": self._base_url,
                "region": self._region,
                "error": err.message,
            }
        except Exception as err:
            return {
                "ok": False,
                "status": 0,
                "baseUrl": self._base_url,
                "region": self._region,
                "error": "FYI connection check failed.",
            }

    async def get_document(self, doc_id: str) -> dict[str, Any]:
        """Get a single document by ID."""
        client = await self._get_client()
        url = f"{self._base_url.rstrip('/')}/document"

        body = json.dumps({
            "metadata": {
                "action": {"value": "get"},
                "data": {"id": doc_id},
            },
        })

        response = await client.post(
            url,
            headers=self._headers(),
            content=body,
        )

        if not response.is_success:
            raise FyiApiError(
                f"FYI document get request failed (HTTP {response.status_code}).",
                response.status_code,
                None,
            )

        json_data = response.json()
        data = json_data.get("data")
        if not data or data.get("id") != doc_id:
            raise FyiApiError(
                "FYI returned unexpected document details.",
                response.status_code,
                None,
            )

        return data

    async def download_document(self, doc_id: str) -> httpx.Response:
        """Download a document file (streaming response)."""
        client = await self._get_client()
        url = f"{self._base_url.rstrip('/')}/document"

        body = json.dumps({
            "metadata": {
                "action": {"value": "download"},
                "data": {"id": doc_id},
            },
        })

        response = await client.post(
            url,
            headers=self._headers(),
            content=body,
        )

        return response