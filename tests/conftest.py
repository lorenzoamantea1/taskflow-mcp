"""Shared fixtures: a fake TaskFlow API over httpx.MockTransport.

Routes match on method + path (query strings are ignored by the matcher and
asserted separately via ``FakeTaskFlow.requests``), and a route's responder
is either a ``(status, json)`` tuple or a callable ``request -> Response``
for stateful scenarios (401-then-200, token rotation, …).
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from taskflow_mcp.client import TaskFlowClient

Responder = tuple[int, Any] | Callable[[httpx.Request], httpx.Response]


class FakeTaskFlow:
    def __init__(self) -> None:
        self.routes: list[tuple[str, str, Responder]] = []
        self.requests: list[httpx.Request] = []

    def route(self, method: str, path: str, responder: Responder) -> FakeTaskFlow:
        self.routes.append((method.upper(), path, responder))
        return self

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        for method, path, responder in self.routes:
            if request.method == method and request.url.path == path:
                if callable(responder):
                    return responder(request)
                status, payload = responder
                return httpx.Response(status, json=payload)
        return httpx.Response(
            404, json={"detail": f"unmocked {request.method} {request.url.path}"}
        )

    def requests_to(self, method: str, path: str) -> list[httpx.Request]:
        return [
            r for r in self.requests if r.method == method and r.url.path == path
        ]


@pytest.fixture
def fake() -> FakeTaskFlow:
    return FakeTaskFlow()


@pytest.fixture
def client(fake: FakeTaskFlow) -> TaskFlowClient:
    """Client pre-authenticated with a token (no login round-trip)."""
    return TaskFlowClient(
        "http://tf.test", token="tok", transport=httpx.MockTransport(fake.handler)
    )


@pytest.fixture
def auth_client(fake: FakeTaskFlow) -> TaskFlowClient:
    """Client configured with email/password but no token yet."""
    return TaskFlowClient(
        "http://tf.test",
        email="u@x.com",
        password="pw",
        transport=httpx.MockTransport(fake.handler),
    )