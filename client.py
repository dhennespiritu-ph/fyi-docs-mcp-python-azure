"""HTTP client for the FYI External API."""

from typing import Any

import httpx

from config import AppConfig, get_config
from fyi_types import FyiApiError, FyiListResponse, FyiResource, ListOptions


class FyiClient:
    """HTTP client for the FYI External API.
    Uses httpx for async HTTP; credentials never logged.
    """

    def __init__(self, config: AppConfig | None = None):
        self.config = config or get_config()
        self._client: httpx.AsyncClient | None = None

    @property
    def base_url(self) -> str:
        return self.config.base_url

    @property
    def region(self) -> str:
        return self.config.region

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "x-fyi-access-id": self.config.access_id,
            "x-fyi-access-secret": self.config.access_secret,
        }
        if self.config.application_id:
            headers["x-fyi-application-id"] = self.config.application_id
        if self.config.api_user:
            headers["x-api-user"] = self.config.api_user
        return headers

    async def _get_client(self) -> httpx.AsyncClient:
        """Get or create the async HTTP client."""
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=30.0)
        return self._client

    async def close(self) -> None:
        """Close the HTTP client."""
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def list(
        self,
        resource: FyiResource,
        options: ListOptions = None,
    ) -> FyiListResponse:
        """POST a list action to a resource endpoint."""
        options = options or ListOptions()
        page = options.page or 1
        per_page = min(max(options.per_page or 25, 1), 500)
        filters = options.filters or {}

        # Drop undefined/null filter values so the API only sees real filters
        data: dict[str, Any] = {"page": page, "per_page": per_page}
        for key, value in filters.items():
            if value is not None and value != "":
                data[key] = value

        path = resource.lstrip("/")
        url = f"{self.config.base_url}/{path}"
        body = {
            "metadata": {
                "action": {"value": "list"},
                "data": data,
            },
        }

        client = await self._get_client()
        try:
            response = await client.post(
                url,
                headers=self._headers(),
                json=body,
            )
        except httpx.RequestError as err:
            raise FyiApiError(f"FYI network error: {err}", 0, None) from err

        text = response.text
        json_data: Any = None
        if text:
            try:
                json_data = response.json()
            except Exception:
                json_data = {"raw": text}

        if not response.is_success:
            raise FyiApiError(
                f"FYI API {response.status_code} on /{path}",
                response.status_code,
                json_data,
            )

        return self._normalize_list_response(json_data, page, per_page)

    def _normalize_list_response(
        self,
        json_data: Any,
        page: int,
        per_page: int,
    ) -> FyiListResponse:
        """Normalize FYI list response (handles both `results` and `result`)."""
        if not json_data or not isinstance(json_data, dict):
            return FyiListResponse(
                results=[],
                page=page,
                per_page=per_page,
                total=0,
                raw=json_data,
            )

        results_raw = json_data.get("results") or json_data.get("result") or []
        results = results_raw if isinstance(results_raw, list) else []

        total = json_data.get("total")
        if not isinstance(total, int):
            total = len(results) if isinstance(results_raw, list) else 0

        return FyiListResponse(
            results=results,
            page=json_data.get("page", page) if isinstance(json_data.get("page"), int) else page,
            per_page=json_data.get("per_page", per_page) if isinstance(json_data.get("per_page"), int) else per_page,
            total=total,
            raw=json_data,
        )

    async def check_connection(self) -> dict[str, Any]:
        """Lightweight connectivity check — list one cabinet."""
        try:
            result = await self.list("cabinet", ListOptions(page=1, per_page=1))
            return {
                "ok": True,
                "status": 200,
                "baseUrl": self.config.base_url,
                "region": self.config.region,
                "sampleTotal": result.total,
            }
        except FyiApiError as err:
            return {
                "ok": False,
                "status": err.status,
                "baseUrl": self.config.base_url,
                "region": self.config.region,
                "error": err.message,
            }
        except Exception as err:
            return {
                "ok": False,
                "status": 0,
                "baseUrl": self.config.base_url,
                "region": self.config.region,
                "error": str(err),
            }


# Convenience function for getting a client instance
async def get_fyi_client(config: AppConfig | None = None) -> FyiClient:
    """Get an FYI client instance."""
    return FyiClient(config)
