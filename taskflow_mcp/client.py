"""Minimal async TaskFlow REST client with automatic re-authentication.

TaskFlow access tokens live 30 minutes. The client transparently refreshes
(or re-logs in with email/password) on a 401 and retries the call exactly
once, so long-lived MCP sessions never fail on token expiry.
"""
from __future__ import annotations

import os
from typing import Any

import httpx
from mcp.server.mcpserver.exceptions import ToolError

DEFAULT_BASE_URL = "http://localhost:8000"


class TaskFlowError(ToolError):
    """A TaskFlow API call failed.

    Subclasses the SDK's ``ToolError`` on purpose: mcp 2.x only surfaces
    ``ToolError`` messages to the model as ``is_error`` tool results — any
    other exception is genericised to "Error executing tool …". Carrying the
    HTTP status keeps tests (and any non-MCP caller) able to react to
    404/403/409 without parsing the message.
    """

    def __init__(self, status: int, detail: str) -> None:
        self.status = status
        self.detail = detail
        super().__init__(f"HTTP {status}: {detail}")


def _detail(response: httpx.Response) -> str:
    """Best-effort human-readable error detail from an error response."""
    try:
        payload = response.json()
    except ValueError:
        return (response.text or "request failed")[:200]
    if isinstance(payload, dict):
        detail = payload.get("detail")
        if isinstance(detail, str):
            return detail[:300]
        if detail is not None:
            return str(detail)[:300]
    return (response.text or "request failed")[:200]


class TaskFlowClient:
    """Authenticated wrapper around the TaskFlow REST API.

    Auth modes (first match wins):
      1. ``email`` + ``password`` — logs in lazily, re-logs in on 401.
      2. ``token`` (+ optional ``refresh_token``) — uses the token as-is,
         refreshes on 401 when a refresh token is available.
    """

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        *,
        email: str | None = None,
        password: str | None = None,
        token: str | None = None,
        refresh_token: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._email = email
        self._password = password
        self._token = token
        self._refresh_token = refresh_token
        self._http = httpx.AsyncClient(
            base_url=self._base_url, timeout=30.0, transport=transport
        )

    @classmethod
    def from_env(cls) -> TaskFlowClient:
        """Build the client from TASKFLOW_* environment variables."""
        env = os.environ
        token = env.get("TASKFLOW_TOKEN") or None
        refresh_token = env.get("TASKFLOW_REFRESH_TOKEN") or None
        return cls(
            env.get("TASKFLOW_URL", DEFAULT_BASE_URL),
            email=env.get("TASKFLOW_EMAIL") or None,
            password=env.get("TASKFLOW_PASSWORD") or None,
            token=token,
            refresh_token=refresh_token,
        )

    async def close(self) -> None:
        await self._http.aclose()

    # -- auth ------------------------------------------------------------ #

    async def _login(self) -> None:
        if not (self._email and self._password):
            raise TaskFlowError(
                401,
                "not authenticated: set TASKFLOW_EMAIL + TASKFLOW_PASSWORD "
                "(or TASKFLOW_TOKEN) for the MCP server",
            )
        response = await self._http.post(
            "/api/auth/login",
            json={"email": self._email, "password": self._password},
        )
        if response.status_code != 200:
            raise TaskFlowError(response.status_code, _detail(response))
        self._absorb_session(response.json())

    async def _try_refresh(self) -> bool:
        """Attempt a refresh-token rotation; True when a new token is live."""
        if not self._refresh_token:
            return False
        response = await self._http.post(
            "/api/auth/refresh", json={"refresh_token": self._refresh_token}
        )
        if response.status_code != 200:
            return False
        self._absorb_session(response.json())
        return True

    def _absorb_session(self, payload: dict[str, Any]) -> None:
        self._token = payload["access_token"]
        if payload.get("refresh_token"):
            self._refresh_token = payload["refresh_token"]

    # -- requests ---------------------------------------------------------- #

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
    ) -> Any:
        """Perform an authenticated request, re-authenticating once on 401."""
        for attempt in (0, 1):
            if not self._token:
                await self._login()
            response = await self._http.request(
                method,
                path,
                params=params,
                json=json,
                headers={"Authorization": f"Bearer {self._token}"},
            )
            if response.status_code == 401 and attempt == 0:
                # Expired access token: rotate it (or re-login) and retry once.
                if not await self._try_refresh():
                    await self._login()
                continue
            if response.status_code >= 400:
                raise TaskFlowError(response.status_code, _detail(response))
            if not response.content:
                return None
            return response.json()
        raise TaskFlowError(0, "authentication failed unexpectedly")  # pragma: no cover

    async def get(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        return await self.request("GET", path, params=params)

    async def post(self, path: str, *, json: Any = None) -> Any:
        return await self.request("POST", path, json=json)

    async def put(self, path: str, *, json: Any = None) -> Any:
        return await self.request("PUT", path, json=json)

    async def patch(self, path: str, *, json: Any = None) -> Any:
        return await self.request("PATCH", path, json=json)

    async def delete(self, path: str) -> Any:
        return await self.request("DELETE", path)