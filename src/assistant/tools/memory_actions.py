"""Explicit Knowledge requests. A deletion requires the selected memory, a
person's request and approval of the unchanged row. No text goes on the receipt.
"""

import re
from collections.abc import Callable, Sequence
from pathlib import Path

from assistant.agent import snapshot
from assistant.app_view import Conflict, NotFound, Ref
from assistant.conversations import record
from assistant.tools import approval_guard
from assistant.tools.tool import Card, Failure, Row, Tool, ToolResult

NAME = "erase_memory"
SOURCE = "personal_memory"
SELECT = "Open the exact memory in Knowledge → Memories, then ask me to forget it."
CORRECT = "I can’t edit a memory in chat yet. Open it in Knowledge → Memories and choose Correct."
CHANGED = "I couldn’t verify the selected memory. Please open it again in Knowledge."
REMOVED = "I removed that saved memory. The original chat is unchanged."
KEPT = "I kept the memory."

_LEAD = re.compile(
    r"^(?:(?:hey |okay |ok |um |uh |so |splash |please |(?:can|could|will|would) you (?:just )?|i (?:want|need) you to ))+"
)
_REMOVE = re.compile(
    r"(?:delete|erase|forget|remove) (?:it|this|that|the selected|the open|the current|the (?:saved )?memory)"
    r"(?: (?:one|memory|saved memory|entry|item))?(?: from (?:my |your |the )?(?:memory|memories|knowledge))?"
)
_EDIT = re.compile(
    r"^(?:change|update|fix|correct|rewrite|edit) (?:it|this|that|(?:the |my )?(?:selected |saved )?memory)\b"
)
_DELETE = re.compile(r"\b(?:delete|remove|erase|forget|discard|clear|wipe|trash)\b")
_MEMORY = re.compile(r"\b(?:memory|memories)\b")
_OPEN = re.compile(
    r"(?:open|show(?: me)?|bring up|switch to|take me to|go to) (?:the |my )?knowledge(?: app| tab| panel)?"
)
_CLOSE = re.compile(
    r"(?:close|dismiss) (?:the )?(?:it|this|that|knowledge|knowledge app|app|panel)"
)
_LIST = re.compile(
    r"(?:open |show (?:me )?|list |go to |switch to |take me to |what about |"
    r"what |what are |what s in |how many |do i have |are there )?"
    r"(?:the |my |your |all |any |saved )*(memories|spaces)"
    r"(?: tab| list| do i have| do you have| are there| have you saved| in knowledge)?"
)
_WHO = re.compile(
    r"\b(?:who|did (?:you|i)|have you|was it|didn t you|what happened|you didn t|i did|i was the one)\b"
)
_PAST = re.compile(r"\b(?:deleted?|removed?|erased?|forgot(?:ten)?|forget|deletion)\b")
_OTHER = re.compile(r"\b(?:files?|drafts?|reminders?|events?|emails?|chats?|spaces?)\b")
_CLAIM = re.compile(
    r"\b(?:i(?: ve| have)?|we(?: ve| have)?) (?:already |just |successfully |now )*"
    r"(?:deleted|removed|erased|forgot(?:ten)?)\b"
    r"|\bmemory (?:has been |was |is )?(?:deleted|removed|erased|forgotten)\b"
)


def _words(text: str) -> str:
    words = " ".join(re.findall(r"\w+", text.casefold()))
    return _LEAD.sub("", words).removesuffix(" please").removesuffix(" for me")


def _selected(shown: snapshot.Snapshot | None) -> Ref | None:
    if (
        shown
        and shown.app == "knowledge"
        and shown.open
        and shown.open.kind == "memory"
    ):
        return shown.open
    return None


def _memory_context(shown: snapshot.Snapshot | None, text: str) -> bool:
    return bool(
        _selected(shown)
        or _MEMORY.search(text)
        or (
            shown
            and shown.app == "knowledge"
            and shown.what
            and shown.what.tab == "memories"
        )
    )


def _receipt(entries: Sequence[record.Entry]) -> str | None:
    """Read the durable change notes. A tool call or an approval is not proof."""
    confirmed = set()
    for entry in reversed(entries):
        p = entry.payload
        if entry.kind == "note":
            data = p["data"]
            if (
                p["what"] == snapshot.HAND
                and data["app"] == "knowledge"
                and data["action"] == "erase"
            ):
                return "You removed that memory yourself in Knowledge."
            if p["what"] == "confirmed":
                confirmed.add(data["request_id"])
        elif entry.kind == "assistant":
            for request in p["requests"]:
                if request["name"] == NAME:
                    if request["id"] in confirmed:
                        return "I removed that memory after you approved it."
                    return "I don’t have a confirmed memory deletion for that request."
                if request["name"] == "delete_file":
                    return "That was a file request. It didn’t remove a memory."
    return None


def plan(
    text: str,
    shown: snapshot.Snapshot | None,
    entries: Callable[[], list[record.Entry]],
) -> dict | str | None:
    words = _words(text)
    if _OPEN.fullmatch(words):
        return {"name": "screen", "arguments": {"action": "open", "app": "knowledge"}}
    if _CLOSE.fullmatch(words) and (
        (shown and shown.app == "knowledge") or "knowledge" in words
    ):
        if not shown or shown.app != "knowledge":
            return "Knowledge isn’t open."
        return {"name": "screen", "arguments": {"action": "close"}}
    if match := _LIST.fullmatch(words):
        return {
            "name": "screen",
            "arguments": {"action": "open", "app": "knowledge", "tab": match[1]},
        }
    if (
        (_MEMORY.search(words) or not _OTHER.search(words))
        and _WHO.search(words)
        and (
            _PAST.search(words)
            or words
            in {
                "who did that",
                "who did it",
                "did you do it",
                "i did it",
                "what happened to that memory",
            }
        )
    ):
        if line := _receipt(entries()):
            return line
        if _MEMORY.search(words):
            return "I can’t verify who removed a memory from this chat."
    if _REMOVE.fullmatch(words) and (target := _selected(shown)):
        return {"name": NAME, "arguments": {"memory_id": target.id}}
    if (
        _memory_context(shown, words)
        and _EDIT.search(words)
        and not _OTHER.search(words)
    ):
        return CORRECT
    if _memory_context(shown, words) and _DELETE.search(words):
        if re.search(r"\b(?:don t|do not|never|stop|cancel)\b", words):
            return "I haven’t changed anything."
        return SELECT
    return None


def check_report(text: str, shown: snapshot.Snapshot | None) -> bool:
    """Only hold generated text for memory discussions and attribution follow-ups."""
    words = _words(text)
    return _memory_context(shown, words) or bool(
        _PAST.search(words) and not _OTHER.search(words)
    )


def verified(text: str, entries: Callable[[], list[record.Entry]]) -> str:
    """Only a receipt, never model narration, can claim a memory was removed."""
    words = _words(text)
    if _CLAIM.search(words) and (_MEMORY.search(words) or not _OTHER.search(words)):
        return (
            _receipt(entries())
            or "I don’t have a confirmed memory deletion in this chat."
        )
    return text


def blocked(
    name: str, tool: Tool | None, text: str, shown: snapshot.Snapshot | None
) -> str | None:
    """Applies also to previously queued approvals, before they can run."""
    words = _words(text)
    if name == NAME:
        if not _REMOVE.fullmatch(words) or not _selected(shown):
            return SELECT
    elif _memory_context(shown, words) and tool and tool.asks and _EDIT.search(words):
        return CORRECT
    elif _memory_context(shown, words) and (
        name == "delete_file"
        or (tool and (tool.destroys or (tool.asks and _DELETE.search(words))))
    ):
        return SELECT
    return None


def tool(path: Path) -> Tool:
    from assistant.knowledge_view import Knowledge
    from assistant.memory import store

    knowledge = Knowledge(path)

    def selected(memory_id: str) -> store.MemoryRecord:
        if not re.fullmatch(r"memory-[1-9][0-9]*", memory_id) or _selected(
            snapshot.seen()
        ) != Ref("memory", memory_id):
            raise Failure(SELECT)
        row = next(
            (
                r
                for r in store.list_memories(path=path)
                if f"memory-{r.id}" == memory_id
            ),
            None,
        )
        if row is None:
            raise Failure(CHANGED)
        approval_guard.bind(NAME, None, row.model_dump(mode="json"))
        return row

    def card(args: dict) -> Card:
        selected(args["memory_id"])
        return Card(
            kind="memory",
            title="Forget this memory?",
            action="Forget memory",
            rows=(Row("Memory", "Selected in Knowledge"),),
            note="The original chat stays. This can’t be undone.",
            done="Memory forgotten",
            not_done="Memory kept",
            failed="Memory wasn’t removed",
            refs=(Ref("memory", args["memory_id"]),),
        )

    def run(memory_id: str) -> ToolResult:
        if not approval_guard.approved():
            raise Failure(CHANGED)
        row = selected(memory_id)
        try:
            refs = knowledge.erase_confirmed(row)
        except (Conflict, NotFound) as exc:
            raise Failure(CHANGED) from exc
        return ToolResult(
            REMOVED,
            data={
                "changed": [ref.page() for ref in refs],
                "answer": REMOVED,
                "reply": REMOVED,
            },
        )

    return Tool(
        name=NAME,
        source=SOURCE,
        description="Forget the selected saved memory after confirmation.",
        parameters={
            "type": "object",
            "properties": {"memory_id": {"type": "string"}},
            "required": ["memory_id"],
        },
        card=card,
        run=run,
        destroys=True,
    )
