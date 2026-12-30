"""MCP stdio transport using the official Python SDK."""

from __future__ import annotations

import json

from anyio import to_thread
from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from edaq import __version__

from ._worker import invoke
from .tools import list_tools


async def _serve_stdio() -> None:
    """Serve MCP over the official newline-safe stdio transport."""
    server = Server("edaq", version=__version__)

    @server.list_tools()
    async def describe():
        return [types.Tool(**tool) for tool in list_tools()]

    @server.call_tool(validate_input=False)
    async def call(name: str, arguments: dict) -> types.CallToolResult:
        result = await to_thread.run_sync(invoke, name, arguments)
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))],
            structuredContent=result,
            isError=not result["ok"],
        )

    async with stdio_server() as (incoming, outgoing):
        await server.run(incoming, outgoing, server.create_initialization_options())
