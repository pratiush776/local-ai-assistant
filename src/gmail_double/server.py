"""The double on the wire: the toolkit's low-level server over standard input and
output, listing the pinned tool definitions as they are (the toolkit's own way of
deriving a tool's format from a function would not give Google's).

With the approval `ask`, a conversation holding mail the mailbox's owner did not send
is held back until the user allows it, as Google does. A client that declared it can
be asked (the elicitation capability) is asked the question Google asks, carried the
way the protocol of 2026-07-28 carries it: the call's answer is an input-required
result holding the question, and the client calls again with the user's answer. A
client that can not be asked gets the result with that mail held back. With `allowed`
nothing is held back.

With `send_asks` other than "none", `send_message` asks for a confirmation before it
sends, the same way (`CONFIRMATIONS`): "confirm" asks for nothing but the answer,
"flag" for one yes or no, "approval" for one choice among four as Google asks a send
(`SEND_CHOICES`), "text" for a line of text, "twice" asks two "confirm"
questions at once.
Unless every question is accepted with what it asks for (yes, for "flag"), nothing is
sent and the call's answer is an error result, `CANCELED`; also for a client that can
not be asked.
"""

import json

import anyio
import mcp_types as types
from mcp import MCPError
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp_types.version import HANDSHAKE_PROTOCOL_VERSIONS

from gmail_double.tools import CONTRACT, Double, Refused, Thread

TOOLS = [types.Tool.model_validate(tool) for tool in CONTRACT["tools"]]

APPROVALS = ("allowed", "ask")
QUESTION = "approval"  # the key of the one question in an input-required result
CHOICE = "approval_choice"
CHOICES = {
    "ALLOW_ONCE": "Allow once",
    "ALLOW_TOOL_ALWAYS": "Always allow this tool",
    "DENY_ONCE": "Don't allow",
}
SUBJECTS_SHOWN = 3

# The confirmation `send_message` asks before it sends, by `send_asks`: the keys of its
# questions and the form each asks to be filled.
_NOTHING = {"type": "object", "properties": {}}
_FLAG = {
    "type": "object",
    "properties": {"confirm": {"type": "boolean", "title": "Send"}},
    "required": ["confirm"],
}
_TEXT = {
    "type": "object",
    "properties": {"note": {"type": "string", "title": "Add a note"}},
    "required": ["note"],
}
# The approval Google asks for a send (seen 2026-12-14 on a real mailbox as "a form,
# one answer: a string of 4 choices"; its words were not recorded). The first three
# options are the ones Google asks for held mail (`CHOICES`); the fourth is the
# double's own stand-in for the one not known.
SEND_CHOICES = {**CHOICES, "DENY_TOOL_ALWAYS": "Never allow this tool"}
SENDS = ("ALLOW_ONCE", "ALLOW_TOOL_ALWAYS")  # the answers that let the send go
_APPROVAL = {
    "type": "object",
    "properties": {
        CHOICE: {
            "enum": list(SEND_CHOICES),
            "enumNames": list(SEND_CHOICES.values()),
            "title": "Allow mcp to use send_message?",
            "type": "string",
        }
    },
    "required": [CHOICE],
}
CONFIRMATIONS = {
    "none": {},
    "approval": {"confirm": _APPROVAL},
    "confirm": {"confirm": _NOTHING},
    "flag": {"confirm": _FLAG},
    "text": {"confirm": _TEXT},
    "twice": {"confirm": _NOTHING, "confirm_again": _NOTHING},
}
CANCELED = "Action canceled. The user declined the confirmation request."


def build(double: Double, approval: str, send_asks: str = "none") -> Server:
    always: set[str] = set()  # the tools allowed for the life of the process

    async def list_tools(ctx, params) -> types.ListToolsResult:
        return types.ListToolsResult(tools=TOOLS)

    async def call_tool(
        ctx, params: types.CallToolRequestParams
    ) -> types.CallToolResult | types.InputRequiredResult:
        if params.name not in {tool.name for tool in TOOLS}:
            raise MCPError(types.INVALID_PARAMS, f"Unknown tool: {params.name}")
        arguments = params.arguments or {}
        confirmations = (
            CONFIRMATIONS[send_asks] if params.name == "send_message" else {}
        )
        if confirmations:
            if params.input_responses is None and _can_ask(ctx):
                return types.InputRequiredResult(
                    input_requests={
                        key: _confirmation(arguments, schema)
                        for key, schema in confirmations.items()
                    }
                )
            if not _confirmed(params, confirmations):
                return types.CallToolResult(
                    content=[types.TextContent(type="text", text=CANCELED)],
                    is_error=True,
                )
        try:
            held = []
            if approval == "ask" and params.name not in always:
                held = [t for t in double.touched(params.name, arguments) if t.received]
            if held:
                answer = _answer(params)
                if answer is None and _can_ask(ctx):
                    return types.InputRequiredResult(
                        input_requests={QUESTION: _question(params.name, held)}
                    )
                if answer == "ALLOW_TOOL_ALWAYS":
                    always.add(params.name)
                if answer in ("ALLOW_ONCE", "ALLOW_TOOL_ALWAYS"):
                    held = []
            result = double.call(params.name, arguments, {t.id for t in held})
        except Refused as exc:
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=str(exc))], is_error=True
            )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=render(result))],
            structured_content=result,
        )

    return Server("gmail_double", on_list_tools=list_tools, on_call_tool=call_tool)


def _can_ask(ctx) -> bool:
    """Whether the client declared it can be asked, on a connection that carries a
    question in an input-required result."""
    capabilities = ctx.session.client_capabilities
    return (
        ctx.protocol_version not in HANDSHAKE_PROTOCOL_VERSIONS
        and capabilities is not None
        and capabilities.elicitation is not None
    )


def _question(tool: str, held: list[Thread]) -> types.ElicitRequest:
    subjects = ", ".join(f'"{t.subject}"' for t in held[:SUBJECTS_SHOWN])
    more = len(held) - SUBJECTS_SHOWN
    if more > 0:
        subjects += f" and {more} more"
    emails = "email" if len(held) == 1 else "emails"
    message = (
        f"{tool} wants to read {len(held)} {emails} you received from other people: "
        f"{subjects}."
    )
    schema = {
        "properties": {
            CHOICE: {
                "enum": list(CHOICES),
                "enumNames": list(CHOICES.values()),
                "title": f"Allow mcp to use {tool}?",
                "type": "string",
            }
        },
        "required": [CHOICE],
        "type": "object",
    }
    return types.ElicitRequest(
        params=types.ElicitRequestFormParams(message=message, requested_schema=schema)
    )


def _confirmation(arguments: dict, schema: dict) -> types.ElicitRequest:
    to = ", ".join(str(a) for a in arguments.get("to") or ())
    return types.ElicitRequest(
        params=types.ElicitRequestFormParams(
            message=f"Send this email to {to}?", requested_schema=schema
        )
    )


def _confirmed(params: types.CallToolRequestParams, asked: dict[str, dict]) -> bool:
    """Whether every question of `asked` was accepted with what it asks for: a yes for
    a yes or no, some text for a line of text."""
    responses = params.input_responses or {}
    for key, schema in asked.items():
        response = responses.get(key)
        if not isinstance(response, types.ElicitResult) or response.action != "accept":
            return False
        content = response.content or {}
        for name, spec in schema["properties"].items():
            value = content.get(name)
            if spec["type"] == "boolean" and value is not True:
                return False
            if spec["type"] == "string" and not isinstance(value, str):
                return False
            if "enum" in spec and value not in SENDS:
                return False
    return True


def _answer(params: types.CallToolRequestParams) -> str | None:
    """The user's answer to the question, when the call carries one: the choice when
    they accepted, else "DENY_ONCE" (declined, cancelled, or no choice of ours)."""
    response = (params.input_responses or {}).get(QUESTION)
    if response is None:
        return None
    if not isinstance(response, types.ElicitResult) or response.action != "accept":
        return "DENY_ONCE"
    choice = (response.content or {}).get(CHOICE)
    return choice if choice in CHOICES else "DENY_ONCE"


def render(result: dict) -> str:
    """The text block of a result: the structured content as JSON, indented by two
    spaces (observed 2026-12-04)."""
    return json.dumps(result, indent=2, ensure_ascii=False)


def serve(double: Double, approval: str, send_asks: str = "none") -> None:
    """Answer over standard input and output until the client closes them."""
    server = build(double, approval, send_asks)

    async def run() -> None:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    anyio.run(run)
