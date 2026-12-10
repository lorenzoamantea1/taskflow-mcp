"""TaskFlow MCP server — let AI agents drive TaskFlow over the Model
Context Protocol (stdio). See docs/MCP.md for setup and the tool list."""
from .client import TaskFlowClient, TaskFlowError

__all__ = ["TaskFlowClient", "TaskFlowError", "create_server", "main"]


def __getattr__(name: str):
    # Lazy re-export so importing the package doesn't require the `mcp`
    # SDK to be installed (e.g. for docs tooling).
    if name in {"create_server", "main"}:
        from . import server

        return getattr(server, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")