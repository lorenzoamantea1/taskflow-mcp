"""TaskFlow MCP server — exposes the TaskFlow REST API as tools for AI agents.

Run over stdio (the default MCP transport):

    taskflow-mcp                      # reads TASKFLOW_* env vars
    python -m taskflow_mcp            # same thing

Authentication (env vars):
    TASKFLOW_URL        base URL, default http://localhost:8000
    TASKFLOW_EMAIL      account email  ─┐ preferred: the server logs in and
    TASKFLOW_PASSWORD   account pass   ─┘ re-authenticates automatically
    TASKFLOW_TOKEN      access token    ─┐ alternative: bring your own tokens;
    TASKFLOW_REFRESH_TOKEN refresh token ┘ the server refreshes on expiry
"""
from __future__ import annotations

import asyncio
from typing import Any

from mcp.server.mcpserver import MCPServer

from .client import TaskFlowClient, TaskFlowError

INSTRUCTIONS = (
    "TaskFlow is a project-management app: projects contain tasks on a Kanban "
    "board (statuses: backlog, todo, in_progress, in_review, completed), "
    "teams group projects, and tasks have comments, subtasks and tags. "
    "Start with taskflow_whoami to orient, list_projects / list_tasks to "
    "explore, then create/update/move tools to make changes. IDs are integers; "
    "dates are ISO (YYYY-MM-DD). Tools return the same JSON shapes as the "
    "REST API; errors come back as tool errors with the HTTP status."
)


def create_server(client: TaskFlowClient) -> MCPServer:
    """Build the MCP server bound to an authenticated TaskFlow client."""
    mcp = MCPServer("TaskFlow", instructions=INSTRUCTIONS)

    # ------------------------------------------------------------------ #
    # orientation                                                         #
    # ------------------------------------------------------------------ #

    @mcp.tool()
    async def taskflow_whoami() -> dict[str, Any]:
        """Show the signed-in TaskFlow account and rough workload counts.

        Call this first to verify the connection and discover the account
        the tools operate on.
        """
        me = await client.get("/api/auth/me")
        teams = await client.get("/api/teams", params={"page_size": 1})
        projects = await client.get("/api/projects", params={"page_size": 1})
        tasks = await client.get("/api/tasks", params={"page_size": 1})
        return {
            "user": {
                "id": me["id"],
                "username": me["username"],
                "email": me["email"],
            },
            "counts": {
                "teams": teams.get("total"),
                "projects": projects.get("total"),
                "tasks": tasks.get("total"),
            },
        }

    # ------------------------------------------------------------------ #
    # projects                                                            #
    # ------------------------------------------------------------------ #

    @mcp.tool()
    async def list_projects(
        query: str | None = None,
        status: str | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        """List projects the account can access.

        Args:
            query: free-text search over project name/description.
            status: one of active, completed, archived (omit for all).
            page: 1-based page number.
            page_size: results per page (max 100).
        """
        params: dict[str, Any] = {"page": page, "page_size": min(page_size, 100)}
        if query:
            params["q"] = query
        if status:
            params["status"] = status
        return await client.get("/api/projects", params=params)

    @mcp.tool()
    async def get_project(project_id: int) -> dict[str, Any]:
        """Get one project, including its members and task counts."""
        return await client.get(f"/api/projects/{project_id}")

    @mcp.tool()
    async def create_project(
        name: str,
        description: str | None = None,
        priority: str | None = None,
        start_date: str | None = None,
        deadline: str | None = None,
        team_id: int | None = None,
    ) -> dict[str, Any]:
        """Create a project. The caller becomes its owner.

        Args:
            name: 1-160 characters.
            description: optional free text.
            priority: low, medium, high or urgent.
            start_date: ISO date YYYY-MM-DD.
            deadline: ISO date YYYY-MM-DD.
            team_id: optional team to link (caller must be in that team).
        """
        body: dict[str, Any] = {"name": name}
        for key, value in (
            ("description", description),
            ("priority", priority),
            ("start_date", start_date),
            ("deadline", deadline),
            ("team_id", team_id),
        ):
            if value is not None:
                body[key] = value
        return await client.post("/api/projects", json=body)

    @mcp.tool()
    async def update_project(
        project_id: int,
        name: str | None = None,
        description: str | None = None,
        priority: str | None = None,
        start_date: str | None = None,
        deadline: str | None = None,
        status: str | None = None,
        team_id: int | None = None,
        unlink_team: bool = False,
    ) -> dict[str, Any]:
        """Update project fields; only the fields you pass are changed.

        Args:
            project_id: target project.
            name: new name (1-160 characters).
            description: new description (empty string clears it).
            priority: low, medium, high or urgent.
            start_date / deadline: ISO dates YYYY-MM-DD.
            status: active, completed or archived — prefer archive_project
                for archiving (it also handles board side effects).
            team_id: link to this team (must be a team you belong to).
            unlink_team: set true to remove the team link (team_id=null).
        """
        body: dict[str, Any] = {}
        for key, value in (
            ("name", name),
            ("description", description),
            ("priority", priority),
            ("start_date", start_date),
            ("deadline", deadline),
            ("status", status),
        ):
            if value is not None:
                body[key] = value
        if unlink_team:
            body["team_id"] = None
        elif team_id is not None:
            body["team_id"] = team_id
        if not body:
            raise TaskFlowError(422, "pass at least one field to update")
        return await client.put(f"/api/projects/{project_id}", json=body)

    @mcp.tool()
    async def archive_project(project_id: int, archived: bool = True) -> dict[str, Any]:
        """Archive or unarchive a project (archived projects leave the board)."""
        return await client.post(
            f"/api/projects/{project_id}/archive", json={"archived": archived}
        )

    # ------------------------------------------------------------------ #
    # tasks                                                               #
    # ------------------------------------------------------------------ #

    @mcp.tool()
    async def list_tasks(
        project_id: int | None = None,
        status: str | None = None,
        priority: str | None = None,
        assignee_id: int | None = None,
        query: str | None = None,
        tag: str | None = None,
        overdue: bool | None = None,
        sort: str = "created_at",
        order: str = "desc",
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        """List tasks the account can access, with rich filtering.

        Args:
            project_id: restrict to one project.
            status: one of backlog, todo, in_progress, in_review, completed.
            priority: low, medium, high or urgent.
            assignee_id: user id, or -1 for unassigned tasks.
            query: full-text search over task title/description.
            tag: exact tag match.
            overdue: true = past due date and not completed.
            sort: created_at, updated_at, due_date, priority, position or title.
            order: asc or desc.
            page / page_size: pagination (page_size max 100).
        """
        params: dict[str, Any] = {"page": page, "page_size": min(page_size, 100)}
        if project_id is not None:
            params["project_id"] = project_id
        if status:
            params["status"] = status
        if priority:
            params["priority"] = priority
        if assignee_id is not None:
            params["assignee_id"] = str(assignee_id) if assignee_id != -1 else "none"
        if query:
            params["q"] = query
        if tag:
            params["tag"] = tag
        if overdue is not None:
            params["overdue"] = str(overdue).lower()
        params["sort"] = sort
        params["order"] = order
        return await client.get("/api/tasks", params=params)

    @mcp.tool()
    async def get_task(task_id: int) -> dict[str, Any]:
        """Get one task with its project, assignee and tag details."""
        return await client.get(f"/api/tasks/{task_id}")

    @mcp.tool()
    async def create_task(
        project_id: int,
        title: str,
        description: str | None = None,
        status: str | None = None,
        priority: str | None = None,
        due_date: str | None = None,
        assigned_user_id: int | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Create a task in a project (caller must have access to it).

        Args:
            project_id: target project.
            title: 1-255 characters.
            description: optional free text.
            status: defaults to todo; backlog, todo, in_progress, in_review,
                completed are valid.
            priority: low, medium, high or urgent.
            due_date: ISO date YYYY-MM-DD.
            assigned_user_id: user id (must be a project member).
            tags: tag names to attach (created if new).
        """
        body: dict[str, Any] = {"project_id": project_id, "title": title}
        for key, value in (
            ("description", description),
            ("status", status),
            ("priority", priority),
            ("due_date", due_date),
            ("assigned_user_id", assigned_user_id),
            ("tags", tags),
        ):
            if value is not None:
                body[key] = value
        return await client.post("/api/tasks", json=body)

    @mcp.tool()
    async def update_task(
        task_id: int,
        title: str | None = None,
        description: str | None = None,
        status: str | None = None,
        priority: str | None = None,
        due_date: str | None = None,
        assigned_user_id: int | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Update task fields; only the fields you pass are changed.

        Args:
            task_id: target task.
            title: new title (1-255 characters).
            description: new description (empty string clears it).
            status: backlog, todo, in_progress, in_review, completed.
                For board ordering, prefer move_task.
            priority: low, medium, high or urgent.
            due_date: ISO date YYYY-MM-DD (omit to keep, use clear_due_date
                below to remove).
            assigned_user_id: project member id.
            tags: replaces the full tag list.
        """
        body: dict[str, Any] = {}
        for key, value in (
            ("title", title),
            ("description", description),
            ("status", status),
            ("priority", priority),
            ("due_date", due_date),
            ("assigned_user_id", assigned_user_id),
            ("tags", tags),
        ):
            if value is not None:
                body[key] = value
        if not body:
            raise TaskFlowError(422, "pass at least one field to update")
        return await client.put(f"/api/tasks/{task_id}", json=body)

    @mcp.tool()
    async def move_task(
        task_id: int,
        status: str,
        before_task_id: int | None = None,
        after_task_id: int | None = None,
    ) -> dict[str, Any]:
        """Move a task to another Kanban column (and position within it).

        The server recomputes board positions, so you only need to say where
        the task should land relative to its neighbours.

        Args:
            task_id: task to move.
            status: destination column (backlog, todo, in_progress,
                in_review, completed).
            before_task_id: place the task directly before this task in the
                destination column.
            after_task_id: place the task directly after this task.
            (neither given: append to the end of the column)
        """
        task = await client.get(f"/api/tasks/{task_id}")
        column = await client.get(
            "/api/tasks",
            params={
                "project_id": task["project_id"],
                "status": status,
                "sort": "position",
                "order": "asc",
                "page_size": 100,
            },
        )
        peers = [t for t in column["items"] if t["id"] != task_id]

        def position_around(anchor_id: int | None, side: str) -> float:
            if anchor_id is None:
                return (peers[-1]["position"] + 1024) if peers else 1024.0
            idx = next((i for i, t in enumerate(peers) if t["id"] == anchor_id), None)
            if idx is None:
                raise TaskFlowError(
                    404, f"task {anchor_id} is not in column '{status}'"
                )
            anchor = peers[idx]["position"]
            if side == "before":
                prev = peers[idx - 1]["position"] if idx > 0 else anchor - 2048
                return (prev + anchor) / 2
            nxt = peers[idx + 1]["position"] if idx + 1 < len(peers) else anchor + 2048
            return (anchor + nxt) / 2

        if before_task_id is not None and after_task_id is not None:
            raise TaskFlowError(422, "pass only one of before_task_id / after_task_id")
        position = position_around(
            before_task_id if before_task_id is not None else after_task_id,
            "before" if before_task_id is not None else "after",
        )
        return await client.patch(
            f"/api/tasks/{task_id}/move", json={"status": status, "position": position}
        )

    @mcp.tool()
    async def delete_task(task_id: int) -> dict[str, Any]:
        """Permanently delete a task (comments and subtasks go with it)."""
        await client.delete(f"/api/tasks/{task_id}")
        return {"ok": True, "deleted": task_id}

    @mcp.tool()
    async def duplicate_task(task_id: int) -> dict[str, Any]:
        """Duplicate a task (fresh checklist, same project and attributes)."""
        return await client.post(f"/api/tasks/{task_id}/duplicate")

    # ------------------------------------------------------------------ #
    # comments & subtasks                                                 #
    # ------------------------------------------------------------------ #

    @mcp.tool()
    async def list_comments(task_id: int) -> dict[str, Any]:
        """List a task's comments, oldest first."""
        return await client.get(f"/api/tasks/{task_id}/comments")

    @mcp.tool()
    async def add_comment(task_id: int, content: str) -> dict[str, Any]:
        """Comment on a task. Mention people with @username to notify them.

        Args:
            task_id: task to comment on.
            content: 1-10000 characters of text.
        """
        return await client.post(f"/api/tasks/{task_id}/comments", json={"content": content})

    @mcp.tool()
    async def list_subtasks(task_id: int) -> dict[str, Any]:
        """List a task's subtask checklist items."""
        return await client.get(f"/api/tasks/{task_id}/subtasks")

    @mcp.tool()
    async def add_subtask(task_id: int, title: str) -> dict[str, Any]:
        """Add a checklist item to a task.

        Args:
            task_id: parent task.
            title: 1-255 characters.
        """
        return await client.post(f"/api/tasks/{task_id}/subtasks", json={"title": title})

    @mcp.tool()
    async def update_subtask(
        task_id: int,
        subtask_id: int,
        title: str | None = None,
        done: bool | None = None,
    ) -> dict[str, Any]:
        """Rename or check/uncheck a subtask.

        Args:
            task_id: parent task.
            subtask_id: the checklist item.
            title: new title (1-255 characters).
            done: true to check it off, false to uncheck.
        """
        body: dict[str, Any] = {}
        if title is not None:
            body["title"] = title
        if done is not None:
            body["done"] = done
        if not body:
            raise TaskFlowError(422, "pass title and/or done")
        return await client.patch(
            f"/api/tasks/{task_id}/subtasks/{subtask_id}", json=body
        )

    # ------------------------------------------------------------------ #
    # teams & activity                                                    #
    # ------------------------------------------------------------------ #

    @mcp.tool()
    async def list_teams() -> dict[str, Any]:
        """List the teams the account belongs to (with members and roles)."""
        return await client.get("/api/teams", params={"page_size": 100})

    @mcp.tool()
    async def create_team(
        name: str,
        description: str | None = None,
        members: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        """Create a team. The caller becomes its owner.

        Args:
            name: 1-120 characters.
            description: optional blurb shown on team cards.
            members: optional initial members, e.g.
                [{"email": "a@x.com", "role": "member"}] — every email must
                already have a TaskFlow account; role is owner/admin/member/
                viewer (the creator is always owner).
        """
        body: dict[str, Any] = {"name": name}
        if description is not None:
            body["description"] = description
        if members:
            body["members"] = members
        return await client.post("/api/teams", json=body)

    @mcp.tool()
    async def list_activity(
        project_id: int | None = None,
        task_id: int | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Recent audit activity (who did what, when) across accessible scope.

        Args:
            project_id: restrict to one project's history.
            task_id: restrict to one task's history.
            limit: 1-100 entries (default 20).
        """
        params: dict[str, Any] = {"limit": max(1, min(limit, 100))}
        if project_id is not None:
            params["project_id"] = project_id
        if task_id is not None:
            params["task_id"] = task_id
        return await client.get("/api/activity", params=params)

    @mcp.tool()
    async def get_overview() -> dict[str, Any]:
        """Analytics snapshot: task/project throughput and workload counters
        across everything the account can access."""
        return await client.get("/api/analytics/overview")

    return mcp


def main() -> None:
    """Console-script entry point: build the client from env and serve stdio."""
    client = TaskFlowClient.from_env()
    server = create_server(client)

    async def run() -> None:
        try:
            await server.run_stdio_async()
        finally:
            await client.close()

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()