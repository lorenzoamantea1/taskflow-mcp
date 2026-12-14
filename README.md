# TaskFlow MCP server

An [MCP](https://modelcontextprotocol.io) (Model Context Protocol) server
that lets AI agents — Claude Desktop, Claude Code, any MCP client — read and
change a running [TaskFlow](https://github.com/lorenzoamantea1/TaskFlow)
instance through 22 tools: projects, Kanban moves, comments, subtasks, teams,
activity and analytics.

It talks to the TaskFlow REST API over HTTP, so it works against any
deployment (local `docker compose` stack or remote), not just a checkout of
this repo. It imports no backend code.

The TaskFlow app also renders this guide in-app at **`/mcp`** (sidebar →
*MCP*), with the setup snippets pre-filled with your instance's API URL; the
integration view of the protocol lives in the TaskFlow repo's
[`docs/MCP.md`](https://github.com/lorenzoamantea1/TaskFlow/blob/master/docs/MCP.md).

## Quick start

```bash
git clone https://github.com/lorenzoamantea1/taskflow-mcp
cd taskflow-mcp
uv venv .venv
VIRTUAL_ENV=.venv uv pip install -e .

export TASKFLOW_URL=http://localhost:8000      # any TaskFlow instance
export TASKFLOW_EMAIL=you@example.com
export TASKFLOW_PASSWORD='…'

.venv/bin/taskflow-mcp        # serves MCP over stdio
# or: .venv/bin/python -m taskflow_mcp
```

The process waits on stdio like every MCP server — you never interact with it
directly; an MCP client spawns it.

## Connect a client

**Claude Desktop** — `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "taskflow": {
      "command": "/absolute/path/to/taskflow-mcp/.venv/bin/taskflow-mcp",
      "env": {
        "TASKFLOW_URL": "http://localhost:8000",
        "TASKFLOW_EMAIL": "you@example.com",
        "TASKFLOW_PASSWORD": "…"
      }
    }
  }
}
```

**Claude Code**:

```bash
claude mcp add taskflow \
  -e TASKFLOW_URL=http://localhost:8000 \
  -e TASKFLOW_EMAIL=you@example.com \
  -e TASKFLOW_PASSWORD='…' \
  -- /absolute/path/to/taskflow-mcp/.venv/bin/taskflow-mcp
```

**DeepSeek Harness** — through a configuration-only bundle that inserts the
shipped `@deepseek-ai/dsh-mcp-client` plugin: a directory with a
`package.json` manifest (`"dsh": { "bundle": { "patch": "./cordis.patch.yml" } }`)
and this `cordis.patch.yml`, installed from **Plugins → Add plugin**:

```yaml
- insert:
    - id: taskflow-mcp
      name: '@deepseek-ai/dsh-mcp-client'
      config:
        serverName: taskflow
        transport: stdio
        command: /absolute/path/to/taskflow-mcp/.venv/bin/taskflow-mcp
        env:
          TASKFLOW_URL: http://localhost:8000
          TASKFLOW_EMAIL: you@example.com
          TASKFLOW_PASSWORD: "…"
        failOnStartupError: true
```

Tools appear as `mcp__taskflow__*` in every session of the profile.

**Pi** — `~/.pi/agent/mcp.json` (user level; a trusted project's
`.pi/mcp.json` overrides per name):

```json
{
  "mcpServers": {
    "taskflow": {
      "command": "/absolute/path/to/taskflow-mcp/.venv/bin/taskflow-mcp",
      "env": {
        "TASKFLOW_URL": "http://localhost:8000",
        "TASKFLOW_EMAIL": "you@example.com",
        "TASKFLOW_PASSWORD": "…"
      }
    }
  }
}
```

Or `pi mcp add taskflow --env KEY=VALUE -- <bin>`; `/mcp` inspects and
reconnects inside a session.

**Hermes** — `~/.hermes/config.yaml`:

```yaml
mcp_servers:
  taskflow:
    command: "/absolute/path/to/taskflow-mcp/.venv/bin/taskflow-mcp"
    env:
      TASKFLOW_URL: "http://localhost:8000"
      TASKFLOW_EMAIL: "you@example.com"
      # ${VAR} placeholders resolve from the environment (including
      # ~/.hermes/.env) at connect time.
      TASKFLOW_PASSWORD: "…"
```

Or `hermes mcp add taskflow --command <bin> --env KEY=VALUE`; `/reload mcp`
picks it up in a running session; `tools.include`/`tools.exclude` filters the
exposed surface.

**Any other client** — same shape: a stdio command plus the env vars above.
The server advertises the name `TaskFlow` and on-connect instructions that
tell the agent to start with `taskflow_whoami`.

## Authentication

| Env var | Mode |
| --- | --- |
| `TASKFLOW_URL` | Base URL of the TaskFlow API (default `http://localhost:8000`) |
| `TASKFLOW_EMAIL` + `TASKFLOW_PASSWORD` | **Preferred.** The server logs in lazily on the first tool call and re-logs in automatically whenever a token expires (access tokens live 30 minutes). |
| `TASKFLOW_TOKEN` (+ optional `TASKFLOW_REFRESH_TOKEN`) | Bring your own tokens. On a 401 the server rotates the refresh token; without one it errors cleanly. |

Email/password wins when both are set. Everything is per-process environment
— the server never writes credentials to disk, and it only ever acts with the
permissions of the account it logs in as (an agent acting as a *viewer* on a
team cannot change that team's projects, same as in the TaskFlow UI).

## Tool reference

All tools return the same JSON shapes as the TaskFlow REST API; errors come
back as tool errors carrying the HTTP status and the API's own message
(e.g. `HTTP 404: Task not found`).

### Orientation

| Tool | What it does |
| --- | --- |
| `taskflow_whoami` | Current account + counts of teams/projects/tasks — the recommended first call |
| `get_overview` | Analytics snapshot: throughput and workload counters |
| `list_activity` | Recent audit-log entries, optionally filtered by `project_id`/`task_id` |

### Projects

| Tool | Notes |
| --- | --- |
| `list_projects` | Filters: `query`, `status`; paginated (`page_size` capped at 100) |
| `get_project` | Full project incl. member list |
| `create_project` | `name*`, optional `description`, `priority`, `start_date`, `deadline`, `team_id` |
| `update_project` | Partial; `unlink_team: true` detaches the project from its team |
| `archive_project` | `archived: true/false` toggle |

### Tasks & Kanban

| Tool | Notes |
| --- | --- |
| `list_tasks` | Rich filters: `project_id`, `status`/`priority` (CSV), `assignee_id` (user id or `"none"`), `query`, `tag`, `overdue`, `sort`/`order` |
| `get_task` | Full task incl. subtasks |
| `create_task` | `project_id*`, `title*`, optional `status`, `priority`, `due_date`, `assigned_user_id`, `tags` |
| `update_task` | Partial update; sending no fields is rejected locally (422) |
| `move_task` | Move a card to another column (`status*`); optionally place it relative to `before_task_id`/`after_task_id` — the server computes the float position midpoint |
| `delete_task` | Hard delete |
| `duplicate_task` | Copies the task (not comments/subtasks) into the same project |

### Comments & subtasks

| Tool | Notes |
| --- | --- |
| `list_comments` / `add_comment` | `add_comment` content supports `@username` mentions |
| `list_subtasks` / `add_subtask` / `update_subtask` | `update_subtask` can rename or toggle `done` |

### Teams

| Tool | Notes |
| --- | --- |
| `list_teams` | Teams the account belongs to |
| `create_team` | `name*`, optional `description`, optional `members: [{email, role}]` |

## Behaviour notes

- **Position math.** `move_task` implements the board's float-position
  scheme: appending lands at `last + 1024`; inserting before/after a card
  lands at the midpoint between neighbours. Two agents moving cards
  concurrently can still collide on a position — the API resolves ties
  deterministically, same as the UI.
- **No side effects on connect.** Tools are only executed when the agent
  calls them; `initialize`/`tools/list` never touch TaskFlow.
- **Rate limits.** The API's auth rate limit (10 login attempts/min/IP) is
  respected because the server logs in at most once per session and only
  re-authenticates on 401.

## Development

```bash
uv venv .venv
VIRTUAL_ENV=.venv uv pip install -e ".[dev]" ruff
.venv/bin/ruff check taskflow_mcp/ tests/
.venv/bin/pytest          # 20 tests, fully mocked — no stack needed
```

Layout:

```
├── pyproject.toml            # taskflow-mcp package + console script
├── taskflow_mcp/
│   ├── __init__.py
│   ├── __main__.py           # python -m taskflow_mcp
│   ├── client.py             # auth lifecycle, 401 retry, error mapping
│   └── server.py             # the 22 MCP tool definitions
└── tests/                    # conftest fake API + client/tool tests
```

Test notes:

- `tests/test_client.py` — the auth lifecycle: lazy login, refresh-then-retry
  on 401, re-login when no refresh token exists, HTTP status/detail mapping
  (including FastAPI's list-shaped 422 `detail`), and `TASKFLOW_*` env parsing.
- `tests/test_tools.py` — every tool call goes through the real MCP machinery
  (`server.call_tool`, so schema validation and result conversion run too)
  against a `httpx.MockTransport` fake API: filter/param mapping, body
  shaping (unset fields omitted, `unlink_team` → `null`), Kanban midpoint
  position math, local 422s for empty updates, and error surfacing.

`TaskFlowError` subclasses the SDK's `ToolError` on purpose: mcp 2.x only
surfaces `ToolError` messages to the model as `is_error` results — anything
else is genericised to "Error executing tool …". The HTTP status stays
available on the exception for tests and programmatic use.

[![M8ven Score](https://m8ven.ai/badge/mcp/lorenzoamantea1-taskflow-mcp-as783h?v=302cd6a0f0c1a8200ab11885dbceb51c)](https://m8ven.ai/mcp/lorenzoamantea1-taskflow-mcp-as783h?s=readme)
