"""A server's entries as the tools the rest of the assistant runs (`tools`), and a
server's result as the text the model reads (`render`).

The entry rule is the whole of what an entry does to a server's tool: it renames it,
hides optional parameters (by leaving them out of its own), and fixes constants. It
never renames a parameter and never transforms a value or a result.
"""

import functools
import json
from typing import TYPE_CHECKING, Any

from assistant.mcp.settings import Entry, Server
from assistant.tools.tool import Tool, ToolResult

if TYPE_CHECKING:
    from assistant.mcp.hub import Hub

CEILING = 200_000  # characters of one result kept, whatever the server sends

_NOT_SHOWN = {
    "image": "[image not shown]",
    "audio": "[audio not shown]",
}


def tools(server: Server, hub: "Hub") -> tuple[Tool, ...]:
    """One tool per entry of `server`, built from the settings alone: no connection is
    needed, so the menu does not depend on whether the server is up."""
    return tuple(_tool(server, entry, hub) for entry in server.definition.entries)


def _tool(server: Server, entry: Entry, hub: "Hub") -> Tool:
    return Tool(
        name=entry.name,
        description=entry.description,
        parameters=entry.parameters,
        run=functools.partial(_run, hub, server.name, entry),
        asks=entry.asks,
        outside_text=entry.outside_text,
        recipients=_recipients(entry) if entry.recipients else None,
        destroys=entry.destroys,
        trust_changing=entry.trust_changing,
        source=server.name,
    )


def _run(hub: "Hub", server_name: str, entry: Entry, **arguments: Any) -> ToolResult:
    return hub.call(server_name, entry, {**arguments, **entry.constants})


def _recipients(entry: Entry):
    """Where a request's addresses are: the values of the entry's recipient arguments,
    joined by a space. A constant is sent with every request, so it is read too."""

    def addresses(arguments: dict) -> str:
        sent = {**arguments, **entry.constants}
        return " ".join(
            value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            for name in entry.recipients
            if (value := sent.get(name)) is not None
        )

    return addresses


def render(result: Any) -> ToolResult:
    """A server's result as the model reads it, one rule for every server: its
    structured content as compact JSON when it has some, else its blocks one to a line.
    A block the model can not read becomes one line saying so. A server's error is a
    failed result. Text over `CEILING` is cut there, with a note of the full length."""
    if result.structured_content is not None:
        text = json.dumps(
            result.structured_content, separators=(",", ":"), ensure_ascii=False
        )
    else:
        text = "\n".join(_block(block) for block in result.content)
    if len(text) > CEILING:
        text = f"{text[:CEILING]}\n[cut: the result was {len(text)} characters]"
    return ToolResult(text, failed=bool(result.is_error))


def _block(block: Any) -> str:
    kind = block.type
    if kind == "text":
        return block.text
    if kind in _NOT_SHOWN:
        return _NOT_SHOWN[kind]
    if kind == "resource_link":
        return str(block.uri)
    if kind == "resource":
        text = getattr(block.resource, "text", None)
        return text if text is not None else "[file not shown]"
    return "[file not shown]"
