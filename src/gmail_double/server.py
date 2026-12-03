"""The double on the wire: the toolkit's low-level server over standard input and
output, listing the pinned tool definitions as they are (the toolkit's own way of
deriving a tool's format from a function would not give Google's)."""

import json

import anyio
import mcp_types as types
from mcp import MCPError
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from gmail_double.tools import CONTRACT, Double, Refused

TOOLS = [types.Tool.model_validate(tool) for tool in CONTRACT["tools"]]


def build(double: Double) -> Server:
    async def list_tools(ctx, params) -> types.ListToolsResult:
        return types.ListToolsResult(tools=TOOLS)

    async def call_tool(
        ctx, params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        if params.name not in {tool.name for tool in TOOLS}:
            raise MCPError(types.INVALID_PARAMS, f"Unknown tool: {params.name}")
        try:
            result = double.call(params.name, params.arguments or {})
        except Refused as exc:
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=str(exc))], is_error=True
            )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=render(result))],
            structured_content=result,
        )

    return Server("gmail_double", on_list_tools=list_tools, on_call_tool=call_tool)


def render(result: dict) -> str:
    """The text block of a result: the structured content as JSON."""
    return json.dumps(result, ensure_ascii=False)


def serve(double: Double) -> None:
    """Answer over standard input and output until the client closes them."""
    server = build(double)

    async def run() -> None:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    anyio.run(run)
