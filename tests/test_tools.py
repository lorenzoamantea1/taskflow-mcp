"""Tool-layer tests: call tools through the real MCP server machinery
(schema validation + result conversion) against the fake API."""
from __future__ import annotations

import json

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from taskflow_mcp.client import TaskFlowError
from taskflow_mcp.server import create_server

from .conftest import FakeTaskFlow


@pytest.fixture
def server(fake: FakeTaskFlow, client):
    return create_server(client)


def payload(result) -> dict:
    """Parse the JSON text content of a successful CallToolResult."""
    assert not getattr(result, "isError", False)
    return json.loads(result.content[0].text)


def api_error(excinfo) -> TaskFlowError:
    """Unwrap the SDK's tool-error wrapping to the underlying TaskFlowError.

    ``Tool.run`` re-raises deliberate tool errors as ``ToolError`` with a
    ``"Error executing tool <name>: …"`` prefix; the original (with its HTTP
    status) rides along as ``__cause__``.
    """
    wrapped = excinfo.value
    assert isinstance(wrapped, ToolError)
    cause = wrapped.__cause__
    assert isinstance(cause, TaskFlowError)
    return cause


async def test_all_tools_have_descriptions(server):
    tools = await server.list_tools()
    assert len(tools) == 22
    for tool in tools:
        assert tool.description, f"{tool.name} has no description"


async def test_whoami_aggregates_counts(fake: FakeTaskFlow, server):
    fake.route("GET", "/api/auth/me", (200, {"id": 1, "username": "u", "email": "u@x.com"}))
    fake.route("GET", "/api/teams", (200, {"items": [], "total": 3}))
    fake.route("GET", "/api/projects", (200, {"items": [], "total": 5}))
    fake.route("GET", "/api/tasks", (200, {"items": [], "total": 42}))
    out = payload(await server.call_tool("taskflow_whoami", {}))
    assert out["user"]["email"] == "u@x.com"
    assert out["counts"] == {"teams": 3, "projects": 5, "tasks": 42}


async def test_list_projects_maps_filters_and_caps_page_size(fake: FakeTaskFlow, server):
    fake.route("GET", "/api/projects", (200, {"items": [], "total": 0}))
    await server.call_tool(
        "list_projects",
        {"query": "web", "status": "active", "page": 2, "page_size": 500},
    )
    params = fake.requests_to("GET", "/api/projects")[0].url.params
    assert params["q"] == "web"
    assert params["status"] == "active"
    assert params["page"] == "2"
    assert params["page_size"] == "100"  # capped by the tool


async def test_create_task_body_omits_unset_fields(fake: FakeTaskFlow, server):
    fake.route("POST", "/api/tasks", (201, {"id": 10, "title": "Ship it"}))
    out = payload(
        await server.call_tool(
            "create_task",
            {"project_id": 1, "title": "Ship it", "tags": ["release"], "due_date": "2026-12-31"},
        )
    )
    assert out["id"] == 10
    body = json.loads(fake.requests_to("POST", "/api/tasks")[0].content)
    assert body == {
        "project_id": 1,
        "title": "Ship it",
        "tags": ["release"],
        "due_date": "2026-12-31",
    }


async def test_update_task_without_fields_is_a_local_422(server, fake: FakeTaskFlow):
    with pytest.raises(ToolError) as excinfo:
        await server.call_tool("update_task", {"task_id": 1})
    assert api_error(excinfo).status == 422
    assert not fake.requests  # nothing hit the wire


async def test_update_project_unlink_team_sends_null(fake: FakeTaskFlow, server):
    fake.route("PUT", "/api/projects/4", (200, {"id": 4, "team_id": None}))
    await server.call_tool("update_project", {"project_id": 4, "unlink_team": True})
    body = json.loads(fake.requests_to("PUT", "/api/projects/4")[0].content)
    assert body == {"team_id": None}


async def test_move_task_appends_to_column_end(fake: FakeTaskFlow, server):
    fake.route("GET", "/api/tasks/5", (200, {"id": 5, "project_id": 1}))
    fake.route(
        "GET",
        "/api/tasks",
        (
            200,
            {
                "items": [
                    {"id": 6, "position": 10.0},
                    {"id": 5, "position": 20.0},  # the task itself (filtered out)
                    {"id": 7, "position": 30.0},
                ]
            },
        ),
    )
    fake.route("PATCH", "/api/tasks/5/move", (200, {"id": 5, "status": "todo"}))
    await server.call_tool("move_task", {"task_id": 5, "status": "todo"})
    body = json.loads(fake.requests_to("PATCH", "/api/tasks/5/move")[0].content)
    assert body == {"status": "todo", "position": 30.0 + 1024}


async def test_move_task_before_anchor_uses_midpoint(fake: FakeTaskFlow, server):
    fake.route("GET", "/api/tasks/5", (200, {"id": 5, "project_id": 1}))
    fake.route(
        "GET",
        "/api/tasks",
        (
            200,
            {
                "items": [
                    {"id": 6, "position": 10.0},
                    {"id": 7, "position": 30.0},
                ]
            },
        ),
    )
    fake.route("PATCH", "/api/tasks/5/move", (200, {"id": 5}))
    await server.call_tool(
        "move_task", {"task_id": 5, "status": "todo", "before_task_id": 7}
    )
    body = json.loads(fake.requests_to("PATCH", "/api/tasks/5/move")[0].content)
    assert body["position"] == 20.0  # midpoint of 10 and 30


async def test_move_task_anchor_outside_column_is_404(fake: FakeTaskFlow, server):
    fake.route("GET", "/api/tasks/5", (200, {"id": 5, "project_id": 1}))
    fake.route("GET", "/api/tasks", (200, {"items": [{"id": 6, "position": 10.0}]}))
    with pytest.raises(ToolError) as excinfo:
        await server.call_tool(
            "move_task", {"task_id": 5, "status": "todo", "before_task_id": 999}
        )
    assert api_error(excinfo).status == 404


async def test_add_comment_posts_content(fake: FakeTaskFlow, server):
    fake.route("POST", "/api/tasks/3/comments", (201, {"id": 8, "content": "LGTM @alice"}))
    out = payload(await server.call_tool("add_comment", {"task_id": 3, "content": "LGTM @alice"}))
    assert out["id"] == 8
    body = json.loads(fake.requests_to("POST", "/api/tasks/3/comments")[0].content)
    assert body == {"content": "LGTM @alice"}


async def test_api_error_surfaces_with_status(fake: FakeTaskFlow, server):
    fake.route("GET", "/api/tasks/999", (404, {"detail": "Task not found"}))
    with pytest.raises(ToolError, match="HTTP 404: Task not found") as excinfo:
        await server.call_tool("get_task", {"task_id": 999})
    assert api_error(excinfo).status == 404


async def test_create_team_passes_description_and_members(fake: FakeTaskFlow, server):
    fake.route("POST", "/api/teams", (201, {"id": 2, "name": "Growth"}))
    await server.call_tool(
        "create_team",
        {
            "name": "Growth",
            "description": "Funnel work",
            "members": [{"email": "a@x.com", "role": "member"}],
        },
    )
    body = json.loads(fake.requests_to("POST", "/api/teams")[0].content)
    assert body == {
        "name": "Growth",
        "description": "Funnel work",
        "members": [{"email": "a@x.com", "role": "member"}],
    }