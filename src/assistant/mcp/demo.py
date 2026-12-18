"""The demo mailbox, the one place that knows it: until the user's own Gmail is
connected, mail is read from the Gmail double (`python -m gmail_double`) over the
persona's mailbox file, through the door, as from Google's server.

The double gets everything it needs through its arguments and `PYTHONPATH`: a child
process of the door sees only a few variables of ours, so the day and the mailbox are
fixed here, when the server is made.
"""

import dataclasses
import os
import sys
from pathlib import Path

import assistant
from assistant import clock
from assistant.mcp import settings
from assistant.mcp.settings import Server

MAILBOX = Path("data/assets/persona/inbox.json")

# The folder the running `assistant` package was imported from, which holds the
# double too: the double runs from the same code tree as the assistant that starts it.
SOURCE = Path(assistant.__file__).resolve().parent.parent


def gmail(
    mailbox: Path | None = None,
    *,
    today: str | None = None,
    send_asks: str | None = None,
) -> Server:
    """The server `gmail`, with the `gmail` definition, as the double over `mailbox`
    (`MAILBOX` against the working folder of now, when None). Its dates slide from the
    persona's anchor to `today`; with `today` None, to the assistant's day when it is
    pinned now (`ASSISTANT_TODAY`), else to the wall clock's day at each call. With
    `send_asks` None its send asks no confirmation of its own, and its entry is not
    marked as one that does (`Entry.confirms`): the app asks its own question first.
    Else the double's send asks as `send_asks` says (`gmail_double --send-asks`), and
    the entry is marked as Google's is."""
    path = (MAILBOX if mailbox is None else mailbox).resolve()
    if today is None and os.environ.get("ASSISTANT_TODAY"):
        today = clock.today()
    # The demo's mail is all readable: no approval question is asked for it.
    args = ["-m", "gmail_double", "--mailbox", str(path), "--approval", "allowed"]
    # The packaged interpreter must leave the signed bundle unchanged.
    if Path(sys.executable).is_relative_to(SOURCE.parent / "runtime"):
        args.insert(0, "-B")
    args += ["--anchor", clock.PERSONA_ANCHOR]
    if today is not None:
        args += ["--today", today]
    definition = settings.definition("gmail")
    if send_asks is None:
        entries = tuple(
            dataclasses.replace(entry, confirms=False) for entry in definition.entries
        )
        definition = dataclasses.replace(definition, entries=entries)
    else:
        args += ["--send-asks", send_asks]
    return Server(
        name="gmail",
        definition=definition,
        command=sys.executable,
        args=tuple(args),
        env={"PYTHONPATH": str(SOURCE)},
    )
