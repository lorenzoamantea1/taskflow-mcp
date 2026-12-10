"""TaskFlowClient: auth lifecycle, 401 recovery, error mapping."""
from __future__ import annotations

import json

import httpx
import pytest

from taskflow_mcp.client import TaskFlowClient, TaskFlowError

from .conftest import FakeTaskFlow


async def test_get_sends_bearer_and_returns_json(fake: FakeTaskFlow, client):
    fake.route("GET", "/api/auth/me", (200, {"id": 1, "username": "u"}))
    out = await client.get("/api/auth/me")
    assert out == {"id": 1, "username": "u"}
    request = fake.requests_to("GET", "/api/auth/me")[0]
    assert request.headers["Authorization"] == "Bearer tok"
    await client.close()


async def test_lazy_login_when_unauthenticated(fake: FakeTaskFlow, auth_client):
    fake.route(
        "POST",
        "/api/auth/login",
        (200, {"access_token": "fresh", "refresh_token": "ref", "user": {"id": 1}}),
    )
    fake.route("GET", "/api/auth/me", (200, {"id": 1}))
    out = await auth_client.get("/api/auth/me")
    assert out == {"id": 1}
    login = fake.requests_to("POST", "/api/auth/login")[0]
    assert json.loads(login.content) == {"email": "u@x.com", "password": "pw"}
    me = fake.requests_to("GET", "/api/auth/me")[0]
    assert me.headers["Authorization"] == "Bearer fresh"
    await auth_client.close()


async def test_401_refreshes_and_retries_once(fake: FakeTaskFlow):
    client = TaskFlowClient(
        "http://tf.test",
        token="expired",
        refresh_token="ref1",
        transport=httpx.MockTransport(fake.handler),
    )
    state = {"me_hits": 0}

    def me(request: httpx.Request) -> httpx.Response:
        state["me_hits"] += 1
        if state["me_hits"] == 1:
            return httpx.Response(401, json={"detail": "token expired"})
        assert request.headers["Authorization"] == "Bearer fresh"
        return httpx.Response(200, json={"id": 1})

    fake.route("GET", "/api/auth/me", me)
    fake.route(
        "POST",
        "/api/auth/refresh",
        (200, {"access_token": "fresh", "refresh_token": "ref2"}),
    )

    out = await client.get("/api/auth/me")
    assert out == {"id": 1}
    assert state["me_hits"] == 2  # exactly one retry
    refresh = fake.requests_to("POST", "/api/auth/refresh")[0]
    assert json.loads(refresh.content) == {"refresh_token": "ref1"}
    await client.close()


async def test_401_relogins_when_no_refresh_token(fake: FakeTaskFlow):
    # Env can carry both credentials and a stale token: when the refresh is
    # impossible the client must fall back to a full login.
    client = TaskFlowClient(
        "http://tf.test",
        token="expired",
        email="u@x.com",
        password="pw",
        transport=httpx.MockTransport(fake.handler),
    )
    state = {"me_hits": 0}

    def me(request: httpx.Request) -> httpx.Response:
        state["me_hits"] += 1
        if state["me_hits"] == 1:
            return httpx.Response(401, json={"detail": "expired"})
        return httpx.Response(200, json={"id": 1})

    fake.route("GET", "/api/auth/me", me)
    fake.route(
        "POST",
        "/api/auth/login",
        (200, {"access_token": "fresh", "user": {"id": 1}}),
    )
    out = await client.get("/api/auth/me")
    assert out == {"id": 1}
    assert state["me_hits"] == 2
    assert len(fake.requests_to("POST", "/api/auth/login")) == 1
    await client.close()


async def test_error_maps_status_and_detail(fake: FakeTaskFlow, client):
    fake.route("GET", "/api/tasks/404", (404, {"detail": "Task not found"}))
    with pytest.raises(TaskFlowError) as excinfo:
        await client.get("/api/tasks/404")
    assert excinfo.value.status == 404
    assert excinfo.value.detail == "Task not found"
    assert "HTTP 404" in str(excinfo.value)
    await client.close()


async def test_validation_error_list_detail_does_not_crash(fake: FakeTaskFlow, client):
    fake.route(
        "POST",
        "/api/tasks",
        (422, {"detail": [{"loc": ["body", "title"], "msg": "field required"}]}),
    )
    with pytest.raises(TaskFlowError) as excinfo:
        await client.post("/api/tasks", json={})
    assert excinfo.value.status == 422
    assert "field required" in str(excinfo.value)
    await client.close()


async def test_unauthenticated_call_is_a_clean_error(fake: FakeTaskFlow):
    client = TaskFlowClient("http://tf.test", transport=httpx.MockTransport(fake.handler))
    with pytest.raises(TaskFlowError) as excinfo:
        await client.get("/api/auth/me")
    assert excinfo.value.status == 401
    assert "TASKFLOW_EMAIL" in str(excinfo.value)
    await client.close()


async def test_from_env_reads_taskflow_vars(monkeypatch):
    monkeypatch.setenv("TASKFLOW_URL", "http://tf.test/")
    monkeypatch.setenv("TASKFLOW_EMAIL", "env@x.com")
    monkeypatch.setenv("TASKFLOW_PASSWORD", "envpw")
    monkeypatch.setenv("TASKFLOW_REFRESH_TOKEN", "refx")
    built = TaskFlowClient.from_env()
    assert built._base_url == "http://tf.test"  # trailing slash stripped
    assert built._email == "env@x.com"
    assert built._password == "envpw"
    assert built._refresh_token == "refx"
    assert built._token is None
    await built.close()