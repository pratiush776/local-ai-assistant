"""A small outside server for the door's tests, run as a child process.

`python tools_server.py` serves over stdio; `python tools_server.py http <port>` serves
Streamable HTTP on the loopback address.
"""

import asyncio
import os
import sys
from typing import Annotated

import mcp_types as types
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel

server = MCPServer("tools")


@server.tool()
def echo(text: str) -> str:
    """Say the text back."""
    return text


@server.tool()
def count(n: int, label: str = "items") -> dict[str, int | str]:
    """A count, as structured content."""
    return {"n": n, "label": label}


@server.tool()
def search(query: str, page_size: int) -> str:
    """What was asked for, with the page size."""
    return f"{query} ({page_size})"


@server.tool()
def oops() -> str:
    """Always fails, in the tool's own words."""
    raise ToolError("the mailbox is locked")


@server.tool()
async def slow(seconds: float) -> str:
    """Answer after `seconds`."""
    await asyncio.sleep(seconds)
    return "late"


@server.tool()
def pid() -> int:
    """This process's id."""
    return os.getpid()


@server.tool()
def die() -> str:
    """End this process in the middle of the call."""
    os._exit(1)


@server.tool()
async def ask_model(ctx: Context) -> str:
    """Ask the client for its model."""
    answer = await ctx.session.create_message(
        [
            types.SamplingMessage(
                role="user", content=types.TextContent(type="text", text="hi")
            )
        ],
        max_tokens=5,
    )
    return str(answer)


class Count(BaseModel):
    n: int


@server.tool()
def broken() -> Annotated[types.CallToolResult, Count]:
    """Declares an integer `n` and returns text in it."""
    return types.CallToolResult(content=[], structured_content={"n": "many"})


# The output schema stays declared, but this server does not check its own result:
# the client is the one that finds it broken.
server._tool_manager.get_tool("broken").fn_metadata.output_model = None


if __name__ == "__main__":
    if sys.argv[1:2] == ["http"]:
        server.run("streamable-http", port=int(sys.argv[2]))
    else:
        server.run()
