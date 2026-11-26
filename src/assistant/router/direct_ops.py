"""Direct operations: explicit, unambiguous requests that map to one record read and
are answered WITHOUT the model (the C4 "direct-op" tier).

Why this exists: a record read like "do I have any reminders?" is not a world-changing
*action*, and sending it to file search (the *fact* path) finds nothing — the mislabel
the routing comparison exposed. A deterministic operation renders the rows directly:
no classifier, no model, no chance of moving a date. The A/B/C/D comparison showed this
is the piece that lifts record-read accuracy and latency.

Deliberately narrow, per the architecture review: the fast path stays limited to
explicit operations and ONE measured family (reading reminders). A UI control or a
scheduled job already names the operation and would call `run` directly, skipping
`match` entirely. Grow the matcher only with evidence; a sprawling phrase dictionary
would just become another brittle router.
"""

import re

# An explicit reminders READ ("do I have any reminders", "list my reminders", "what are
# my reminders") — NOT a write ("remind me to…", which must go to the approval-gated
# loop). The verb/intent words up front keep writes out.
_REMINDER_READ = re.compile(
    r"\b(do i have|what(?:'s| are| is)|list|show|any|check)\b.{0,24}\breminder",
    re.IGNORECASE,
)


def match(request: str) -> str | None:
    """The direct-op tool name for an explicit record read, or None to route normally."""
    if _REMINDER_READ.search(request):
        return "list_reminders"
    return None


def run(op: str) -> str:
    """Execute the matched direct operation and return its rendered rows."""
    from assistant.agent import tools  # lazy: avoids a router<->agent import cycle

    return tools.run_tool(op, {})
