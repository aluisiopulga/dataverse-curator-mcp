"""A small async client for the Dataverse native and search APIs."""

from __future__ import annotations

from typing import Any

import httpx

from .config import Settings


class DataverseError(RuntimeError):
    """The Dataverse API refused a request or could not be reached."""


class DataverseClient:
    """Calls the Dataverse API with the configured URL and optional token."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        headers = {"Accept": "application/json", "User-Agent": "dataverse-curator-mcp"}
        if settings.api_token:
            headers["X-Dataverse-key"] = settings.api_token
        self._http = httpx.AsyncClient(
            base_url=settings.url,
            headers=headers,
            timeout=settings.timeout,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = await self._http.request(method, path, **kwargs)
        except httpx.HTTPError as error:
            raise DataverseError(f"Could not reach Dataverse: {error.__class__.__name__}") from error

        try:
            body = response.json()
        except ValueError:
            body = None

        if response.status_code >= 400 or not isinstance(body, dict) or body.get("status") == "ERROR":
            message = body.get("message") if isinstance(body, dict) else None
            raise DataverseError(f"Dataverse answered {response.status_code}: {message or response.reason_phrase}")
        return body.get("data")

    async def search(self, params: dict[str, Any]) -> dict[str, Any]:
        return await self._request("GET", "/api/search", params=params)

    async def dataset(self, persistent_id: str) -> dict[str, Any]:
        return await self._request("GET", "/api/datasets/:persistentId/", params={"persistentId": persistent_id})

    async def dataverse(self, alias: str) -> dict[str, Any]:
        return await self._request("GET", f"/api/dataverses/{alias}")

    async def metric(self, name: str, parent_alias: str | None = None) -> int:
        params = {"parentAlias": parent_alias} if parent_alias else None
        data = await self._request("GET", f"/api/info/metrics/{name}", params=params)
        return int((data or {}).get("count", 0))

    async def create_dataset(self, alias: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", f"/api/dataverses/{alias}/datasets", json=payload)
