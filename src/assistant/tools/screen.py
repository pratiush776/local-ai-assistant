"""`screen`: what the person's own clicks do in the island, done when they ask, on
whichever app is open: back from the open item to its list, close the app, or the list
of one of its tabs; and, open or not, any app by its name, on its first tab. It reads
what is on the screen from the snapshot the reply asking for it was written from
(`snapshot.seen`), keeps nothing, and says what it shows in its result
(``data["shown"]``; a close is `snapshot.CLOSED`), as a list tool does; the turn
engine records it and sends the page its ``show``. Done, the result also carries the
turn's one-line answer (``data["answer"]``), which code writes when it was the reply's
only request and the model's next reply asks for no tool.

It is on every menu, also while nothing is open, so the menu the model server read at
the start of a chat stays the same: with nothing on the screen it opens an app, and to
anything else says so (`NOTHING_ON_SCREEN`). A tab or an app is named as a person names
it (`_named`).
"""

import logging

from assistant import apps
from assistant.agent import snapshot
from assistant.app_view import BadRequest, NotConnected, Ref, Unreachable, What
from assistant.tools.tool import Failure, Tool, ToolResult

log = logging.getLogger(__name__)

NAME = "screen"
ACTIONS = ("back", "close", "tab", "open")
DESCRIPTION = (
    "Move around the app that is open on the screen, when the user asks: back = leave "
    "the open item and go back to its list; close = close the app; tab = show one of "
    "its tabs, such as Unread; open = open the app named in app. It only changes what "
    "is shown. To show emails use find_emails; to open one use read_email."
)
PARAMETERS = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": list(ACTIONS),
            "description": "back = from the open item to the list; close = close the "
            "app; tab = to the tab named in tab; open = open the app named in app.",
        },
        "tab": {
            "type": "string",
            "description": "For tab: the tab's name, as the app shows it (such as "
            "Unread).",
        },
        "app": {
            "type": "string",
            "description": "For open: the app's name (Mail, Reminders, Calendar or "
            "Clock).",
        },
    },
    "required": ["action"],
}

# What `screen` tells the model, and the turn's answer code writes after it (the
# result's ``answer``), by action; `{title}` is the app's. After a tab, or an app
# opened, the model is told what a list tool tells it (`App.shown`), and code writes
# `SWITCHED` (`{tab}`: the tab's name) or `OPENED`.
MOVED = {
    "back": ("The list is showing again.", "Back to the list."),
    "close": ("{title} is closed.", "Closed {title}."),
}
SWITCHED = "Switched to {tab}."
OPENED = "Opened {title}."
NOTHING_OPEN = "No {noun} is open. The list is already showing."
NOTHING_ON_SCREEN = "Nothing is open on the screen."
NO_TAB = "Say which tab in tab: {tabs}."
UNKNOWN_TAB = '{title} has no tab called "{tab}". Its tabs: {tabs}.'
TWO_TABS = '"{tab}" names more than one tab of {title}. Its tabs: {tabs}.'
NO_TABS = "{title} has no tabs."
NO_APP = "Say which app in app: {apps}."
UNKNOWN_APP = 'There is no app called "{app}". The apps: {apps}.'
NOT_READ = "{title} could not be read now."
NOT_CONNECTED = "{title} is not connected."

# The words a person puts around the name of a tab or an app: "the" anywhere, "my"
# first, and last the kind of thing named ("the unread tab", "unread emails", "my
# reminders app").
LEADING = frozenset({"my"})
TRAILING = frozenset({"tab", "tabs", "emails", "ones", "list", "app"})


def _plain(said: str) -> str:
    """`said` as names are compared: in lower case, its spaces squeezed, without the
    words a person puts around a name (`LEADING`, `TRAILING`), as long as one word is
    left."""
    words = [word for word in said.lower().split() if word != "the"]
    while len(words) > 1 and words[0] in LEADING:
        words.pop(0)
    while len(words) > 1 and words[-1] in TRAILING:
        words.pop()
    return " ".join(words)


def _named(said: str, names: dict[str, tuple[str, ...]]) -> set[str]:
    """The keys of `names` (each key's names) that `said` names, both sides read as
    `_plain` reads them: a tab by its id, its name or its list's words, an app by its
    id or its title."""
    wanted = _plain(said)
    return {
        key
        for key, words in names.items()
        if any(_plain(name) == wanted for name in words)
    }


def _moves(app: str) -> dict[str, str]:
    """The tabs of `app` it moves to, by id, with their names: the app's tabs but one
    with words of its own (`App.lists`), a list the person keeps by hand, such as Mail's
    Drafts, which the model reads when the person shows it and does not move to."""
    own = apps.APPS[app].lists
    return {
        key: name for key, name in apps.PROVIDERS[app].tabs.items() if key not in own
    }


def _tabs(app: str) -> str:
    return ", ".join(_moves(app).values())


def _told() -> list[str]:
    """The apps the model may open: those offered with words for the model (an app
    with none, Knowledge, is not told to it), in the page's order."""
    return [app for app in apps.PROVIDERS if app in apps.APPS]


def _apps() -> str:
    return ", ".join(apps.APPS[app].title for app in _told())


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


def _shown(app: str, tab: str | None, answer: str) -> ToolResult:
    """The first batch of the list of the tab `tab` of `app` (None: the one list of an
    app with no tabs), nothing open, `answer` the turn's answer; the model is told how
    many rows it shows, as by a list tool (`App.shown`)."""
    words = apps.APPS[app]
    provider = apps.PROVIDERS[app]
    try:
        listed = provider.list(tab, None, None)
    except NotConnected:
        return ToolResult(NOT_CONNECTED.format(title=words.title), failed=True)
    except (BadRequest, Unreachable) as exc:
        log.warning("the tab %s of %s could not be read: %r", tab, app, exc)
        return ToolResult(NOT_READ.format(title=words.title), failed=True)
    rows = [(item.ref, listed.first + n) for n, item in enumerate(listed.items)]
    label = provider.labels[tab] if tab is not None else listed.what
    shown = {"app": app, "what": What(tab, None, label), "rows": rows, "open": None}
    return ToolResult(
        words.shown(len(rows), label), data={"shown": shown, "answer": answer}
    )


def _switch(seen: snapshot.Snapshot, tab: object) -> ToolResult:
    """The first batch of the list of the one tab `tab` names, nothing open."""
    words = apps.APPS[seen.app]
    provider = apps.PROVIDERS[seen.app]
    moves = _moves(seen.app)
    if not moves:
        return ToolResult(NO_TABS.format(title=words.title), failed=True)
    said = " ".join(tab.split()) if isinstance(tab, str) else ""
    if not said:
        raise Failure(NO_TAB.format(tabs=_tabs(seen.app)))
    names = {key: (key, name, provider.labels[key]) for key, name in moves.items()}
    chosen = _named(said, names)
    if len(chosen) != 1:
        refused = TWO_TABS if chosen else UNKNOWN_TAB
        return ToolResult(
            refused.format(title=words.title, tab=said, tabs=_tabs(seen.app)),
            failed=True,
        )
    [named] = chosen
    return _shown(seen.app, named, SWITCHED.format(tab=moves[named]))


def _open(app: object) -> ToolResult:
    """The one app `app` names, on its first tab (an app with no tabs: its one list),
    nothing open."""
    said = " ".join(app.split()) if isinstance(app, str) else ""
    if not said:
        raise Failure(NO_APP.format(apps=_apps()))
    names = {name: (name, apps.APPS[name].title) for name in _told()}
    chosen = _named(said, names)
    if len(chosen) != 1:
        return ToolResult(UNKNOWN_APP.format(app=said, apps=_apps()), failed=True)
    [named] = chosen
    first = next(iter(_moves(named)), None)
    return _shown(named, first, OPENED.format(title=apps.APPS[named].title))


def move(action: object, tab: object = None, app: object = None) -> ToolResult:
    """`screen`: back, close or tab on the app open on the screen the reply was
    written from (`snapshot.seen`), whichever it is; open, the app `app` names, open
    or not. Nothing is changed but what is shown."""
    chosen = action.strip().lower() if isinstance(action, str) else None
    if chosen not in ACTIONS:
        raise Failure(f"action is one of {', '.join(ACTIONS)}.")
    if chosen == "open":
        return _open(app)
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
