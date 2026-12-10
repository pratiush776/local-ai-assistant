"""`screen`: what the person's own clicks do in the island, done when they ask, on
whichever app is open: back from the open item to its list, close the app, or the list
of one of its tabs. It reads what is on the screen from the snapshot the reply asking
for it was written from (`snapshot.seen`), keeps nothing, and says what it shows in its
result (``data["shown"]``; a close is `snapshot.CLOSED`), as a list tool does; the turn
engine records it and sends the page its ``show``. Done, the result also carries the
turn's one-line answer (``data["answer"]``), which code writes when it was the reply's
only request.

It is on every menu, also while nothing is open, so the menu the model server read at
the start of a chat stays the same: with nothing on the screen it says so
(`NOTHING_ON_SCREEN`).
"""

import logging

from assistant import apps
from assistant.agent import snapshot
from assistant.app_view import BadRequest, NotConnected, Ref, Unreachable, What
from assistant.tools.tool import Failure, Tool, ToolResult

log = logging.getLogger(__name__)

NAME = "screen"
ACTIONS = ("back", "close", "tab")
DESCRIPTION = (
    "Move around the app that is open on the screen, when the user asks: back = leave "
    "the open item and go back to its list; close = close the app; tab = show one of "
    "its tabs, such as Unread. It only changes what is shown. To show emails use "
    "find_emails; to open one use read_email."
)
PARAMETERS = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": list(ACTIONS),
            "description": "back = from the open item to the list; close = close the "
            "app; tab = to the tab named in tab.",
        },
        "tab": {
            "type": "string",
            "description": "For tab: the tab's name, as the app shows it (such as "
            "Unread).",
        },
    },
    "required": ["action"],
}

# What `screen` tells the model, and the turn's answer code writes after it (the
# result's ``answer``), by action; `{title}` is the app's. After a tab the model is
# told what a list tool tells it (`App.shown`), and code writes `SWITCHED` (`{tab}`:
# the tab's name).
MOVED = {
    "back": ("The list is showing again.", "Back to the list."),
    "close": ("{title} is closed.", "Closed {title}."),
}
SWITCHED = "Switched to {tab}."
NOTHING_OPEN = "No {noun} is open. The list is already showing."
NOTHING_ON_SCREEN = "Nothing is open on the screen."
NO_TAB = "Say which tab in tab: {tabs}."
UNKNOWN_TAB = '{title} has no tab called "{tab}". Its tabs: {tabs}.'
NO_TABS = "{title} has no tabs."
NOT_READ = "{title} could not be read now."
NOT_CONNECTED = "{title} is not connected."


def _tabs(app: str) -> str:
    return ", ".join(apps.PROVIDERS[app].tabs.values())


def _tab(app: str, said: str) -> str | None:
    """The id of the tab of `app` that `said` names (its id, its name, or its list's
    words, in any case), or None."""
    provider = apps.PROVIDERS[app]
    wanted = " ".join(said.split()).lower()
    for tab, name in provider.tabs.items():
        if wanted in (tab.lower(), name.lower(), provider.labels[tab].lower()):
            return tab
    return None


def _first_batch(app: str, tab: str) -> tuple[tuple[Ref, int], ...]:
    """The rows of the first batch of the tab `tab` of `app`, with their positions."""
    listed = apps.PROVIDERS[app].list(tab, None, None)
    return tuple((item.ref, listed.first + n) for n, item in enumerate(listed.items))


def _back(seen: snapshot.Snapshot) -> ToolResult:
    """The list the open item was opened from, with nothing open. The page sends no rows
    while an item is open: a tab's are its first batch read now; any other list's are
    those the chat was last shown of it (`snapshot.listed_before`)."""
    words = apps.APPS[seen.app]
    if seen.open is None:
        return ToolResult(NOTHING_OPEN.format(noun=words.noun), failed=True)
    rows = seen.rows
    if not rows and seen.what is not None:
        if seen.what.tab is not None:
            try:
                rows = _first_batch(seen.app, seen.what.tab)
            except (BadRequest, Unreachable, NotConnected) as exc:
                # the page keeps the rows it holds: only the model reads them as not known
                log.warning("the list to go back to could not be read: %r", exc)
        else:
            before = snapshot.listed_before(seen.app, seen.what)
            rows = before.rows if before is not None else ()
    said, answer = MOVED["back"]
    shown = {"app": seen.app, "what": seen.what, "rows": list(rows), "open": None}
    return ToolResult(said, data={"shown": shown, "answer": answer})


def _switch(seen: snapshot.Snapshot, tab: object) -> ToolResult:
    """The first batch of the list of the tab `tab` names, nothing open."""
    words = apps.APPS[seen.app]
    provider = apps.PROVIDERS[seen.app]
    if not provider.tabs:
        return ToolResult(NO_TABS.format(title=words.title), failed=True)
    said = " ".join(tab.split()) if isinstance(tab, str) else ""
    if not said:
        raise Failure(NO_TAB.format(tabs=_tabs(seen.app)))
    chosen = _tab(seen.app, said)
    if chosen is None:
        return ToolResult(
            UNKNOWN_TAB.format(title=words.title, tab=said, tabs=_tabs(seen.app)),
            failed=True,
        )
    try:
        rows = _first_batch(seen.app, chosen)
    except NotConnected:
        return ToolResult(NOT_CONNECTED.format(title=words.title), failed=True)
    except (BadRequest, Unreachable) as exc:
        log.warning("the tab %s of %s could not be read: %r", chosen, seen.app, exc)
        return ToolResult(NOT_READ.format(title=words.title), failed=True)
    label = provider.labels[chosen]
    shown = {
        "app": seen.app,
        "what": What(chosen, None, label),
        "rows": list(rows),
        "open": None,
    }
    answer = SWITCHED.format(tab=provider.tabs[chosen])
    return ToolResult(
        words.shown(len(rows), label), data={"shown": shown, "answer": answer}
    )


def move(action: object, tab: object = None) -> ToolResult:
    """`screen`: back, close or tab on the app open on the screen the reply was
    written from (`snapshot.seen`), whichever it is. Nothing is changed but what is
    shown."""
    chosen = action.strip().lower() if isinstance(action, str) else None
    if chosen not in ACTIONS:
        raise Failure(f"action is one of {', '.join(ACTIONS)}.")
    seen = snapshot.seen()
    if seen is None or seen.app is None:
        return ToolResult(NOTHING_ON_SCREEN, failed=True)
    if chosen == "back":
        return _back(seen)
    if chosen == "tab":
        return _switch(seen, tab)
    said, answer = MOVED["close"]
    title = apps.APPS[seen.app].title
    return ToolResult(
        said.format(title=title),
        data={"shown": dict(snapshot.CLOSED), "answer": answer.format(title=title)},
    )


screen = Tool(
    name=NAME,
    description=DESCRIPTION,
    parameters=PARAMETERS,
    run=move,
    asks=False,  # it changes only what is shown
)
