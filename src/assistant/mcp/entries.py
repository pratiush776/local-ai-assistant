"""A server's entries as the tools the rest of the assistant runs (`tools`), and a
server's result as the text the model reads (`render`).

The entry rule is the whole of what an entry does to a server's tool: it renames it,
hides optional parameters (by leaving them out of its own), fixes constants, and leaves
named fields out of its results (`leave_out`). It never renames a parameter, never
transforms a value, and never renames or adds a field of a result.
"""

import functools
import json
from typing import TYPE_CHECKING, Any

from assistant import app_view
from assistant.mcp import shapers
from assistant.mcp.settings import Entry, Server, Withheld
from assistant.tools.tool import Tool, ToolResult

if TYPE_CHECKING:
    from assistant.mcp.hub import Hub

CEILING = 200_000  # characters of one result kept, whatever the server sends

_NOT_SHOWN = {
    "image": "[image not shown]",
    "audio": "[audio not shown]",
}


def tools(server: Server, hub: "Hub") -> tuple[Tool, ...]:
    """The tools `server` puts on the menu: its shaper's (`mcp.shapers`) when its
    definition names one, else one per entry. Built from the settings alone: no
    connection is needed, so the menu does not depend on whether the server is up."""
    if server.definition.shaper is not None:
        return shapers.SHAPERS[server.definition.shaper].tools(server, hub)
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


def leave_out(value: Any, paths: tuple[str, ...]) -> Any:
    """`value` without the fields `paths` name. A path is one or more field names
    joined by dots, and names every field whose path from the top of `value` ends with
    it, lists counting for nothing: `viewUrl` names a `viewUrl` at any depth, and
    `messages.id` names `threads[].messages[].id` but not `threads[].id`."""
    ends = [tuple(path.split(".")) for path in paths]

    def named(at: tuple[str, ...]) -> bool:
        return any(at[-len(end) :] == end for end in ends if len(end) <= len(at))

    def kept(value: Any, above: tuple[str, ...]) -> Any:
        if isinstance(value, dict):
            return {
                name: kept(inner, (*above, name))
                for name, inner in value.items()
                if not named((*above, name))
            }
        if isinstance(value, list):
            return [kept(inner, above) for inner in value]
        return value

    return kept(value, ()) if ends else value


def render(
    result: Any, omit: tuple[str, ...] = (), withheld: Withheld | None = None
) -> ToolResult:
    """A server's result as the model reads it, one rule for every server: its
    structured content as compact JSON when it has some, without the fields `omit`
    names (`leave_out`), else its blocks one to a line, quoted (`app_view.quoted`). A
    block the model can not read becomes one line saying so. A server's error is a
    failed result, on one line and not quoted: the person may read it too. Text over
    `CEILING` is cut there, with a note of the full length.

    When the structured content has the top-level field `withheld` names (the server
    held something back), that field is left out too and `withheld.say` follows on a
    line of its own; it stands alone when nothing else is left."""
    said = None
    if result.structured_content is not None:
        content = result.structured_content
        if (
            withheld is not None
            and isinstance(content, dict)
            and withheld.field in content
        ):
            content = {k: v for k, v in content.items() if k != withheld.field}
            said = withheld.say
        content = leave_out(content, omit)
        if said is not None and content == {}:
            text = ""
        else:
            text = json.dumps(content, separators=(",", ":"), ensure_ascii=False)
    else:
        blocks = [_block(block) for block in result.content]
        if result.is_error:
            text = app_view.one_line(" ".join(blocks))
        else:
            text = "\n".join(map(app_view.quoted, blocks))
    if len(text) > CEILING:
        text = f"{text[:CEILING]}\n[cut: the result was {len(text)} characters]"
    if said is not None:
        text = f"{text}\n{said}" if text else said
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
