"""The user's files and remembered facts: `search_knowledge`, `deep_search`."""

from assistant.app_view import quoted
from assistant.knowledge import evidence
from assistant.knowledge.evidence import Evidence
from assistant.tools.tool import Tool, ToolResult, tag


def _passages(found: list[Evidence]) -> str:
    """The passages `found` as the model reads them, each under its source tag (`tag`),
    which the answer cites it by (outside a turn, its id), its lines marked as somebody
    else's words (`quoted`)."""
    return "\n\n".join(f"{tag(e.id) or f'[{e.id}]'}\n{quoted(e.text)}" for e in found)


def _miss() -> ToolResult | None:
    from assistant.tools import registry

    if registry.get("erase_memory") is None:
        return None
    return ToolResult(
        "No matching passages for this query. This result says nothing about how "
        "many memories, files or Spaces exist. Use the Knowledge tabs to list them."
    )


def _search_knowledge(query: str) -> ToolResult:
    """The default knowledge lookup, through the knowledge-layer router (Step 4). L2 is
    the front door: self-contained cards answer from their essence, pointer cards are
    walked into a scoped search of only the documents they name. The text channel is what
    the model reads (passages after their source tags: `_passages`); the data channel
    carries the Evidence the turn keeps as its sources.

    A LEAN result — L2 surfaced nothing — is not a blind sweep of the library; it is the
    honest 'I don't have that'. The model is told it may offer to dig deeper with
    deep_search, so a thin index becomes an offer, never a silent whole-corpus scan."""
    con = evidence.consult(query)
    if not con.evidence:
        hint = (
            " Nothing is in the knowledge index for this. If it may still be in her files "
            "or past conversations, offer to read every file through (deep)."
            if con.lean
            else ""
        )
        return _miss() or ToolResult(f"Nothing relevant found.{hint}")
    return ToolResult(_passages(con.evidence), data={"evidence": con.evidence})


def _deep_search(query: str) -> ToolResult:
    """The on-demand escape hatch: brute-force over EVERYTHING — all of L2 and all of L3,
    unscoped. Reserved for when a normal search came up empty or the user asks to look
    deeper; it reads the whole detail store, not a pointer's shelf, so it is slower by
    design and never on the default path."""
    ev = evidence.deep_search(query)
    if not ev:
        return _miss() or ToolResult(
            "Even a full search of every file and memory found nothing."
        )
    return ToolResult(_passages(ev), data={"evidence": ev})


search_knowledge = Tool(
    name="search_knowledge",
    description="Search the user's own documents and notes for what they say. "
    "Not for email, people or contact details — the mailbox holds those.",
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "What to look up in the user's files and memory.",
            }
        },
        "required": ["query"],
    },
    run=_search_knowledge,
    asks=False,
    outside_text=True,
)

# deep_search is search_knowledge's deeper sibling: a brute-force read over all of L2 and
# L3, the content most likely to carry a poisoned uploaded document or harvested
# takeaway. It is fenced and taints the turn exactly as search_knowledge does.
deep_search = Tool(
    name="deep_search",
    description="Exhaustively search ALL files and memory (slow). Use ONLY "
    "after search_knowledge comes up empty or when asked to look deeper — not first.",
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "What to dig for across every file and memory.",
            }
        },
        "required": ["query"],
    },
    run=_deep_search,
    asks=False,
    outside_text=True,
)
