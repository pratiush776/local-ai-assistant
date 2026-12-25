"""`screen`: what the person's own clicks do in the island, done when they ask, on
whichever app is open: back from the open item to its list, close the app, or the list
of one of its tabs, or the item a number names on its list; and, open or not, any app
by its name, on its first tab. It reads
what is on the screen from the snapshot the reply asking for it was written from
(`snapshot.seen`), keeps nothing, and says what it shows in its result
(``data["shown"]``; a close is `snapshot.CLOSED`), as a list tool does; the turn
engine records it and sends the page its ``show``. Done, the result also carries one
line for the person (``data["answer"]``), which ends the turn when the person's own
words opened a tab of Knowledge (`memory_actions.plan`); after a move the model asked
for, the model answers.

With nothing on the screen it opens an app, and to anything else says so
(`NOTHING_ON_SCREEN`). An item of an app that opens none is read whole instead. A tab or an app is named as a person names
it (`_named`).
"""

import logging

from assistant import apps, calendar_view, reminders_view
from assistant.agent import snapshot
from assistant.app_view import (
    KINDS,
    App,
    BadRequest,
    NotConnected,
    NotFound,
    Provider,
    Ref,
    Unreachable,
    What,
)
from assistant.tools.tool import Failure, Tool, ToolResult

log = logging.getLogger(__name__)

NAME = "screen"
ACTIONS = ("back", "close", "tab", "open")
DESCRIPTION = (
    "Move around the app that is open on the screen, when the user asks: back = leave "
    "the open item and go back to its list; close = close the app; tab = show one of "
    "its tabs, such as Unread; open = open the app named in app, or the item numbered "
    "number. It only changes what is shown. To show emails use find_emails; to open one "
    "use read_email."
)
PARAMETERS = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": list(ACTIONS),
            "description": "back = from the open item to the list; close = close the "
            "app; tab = to the tab named in tab; open = open the app named in app, or "
            "the item numbered number.",
        },
        "tab": {
            "type": "string",
            "description": "For tab: the tab's name, as the app shows it (such as "
            "Unread).",
        },
        "app": {
            "type": "string",
            "description": "For open: the app's name (Mail, Reminders, Calendar, "
            "Clock or Knowledge).",
        },
        "number": {
            "type": "integer",
            "description": "For open: the item's number in its list.",
        },
        "kind": {
            "type": "string",
            "enum": sorted(KINDS),
            "description": "With number or id: the kind of item.",
        },
        "id": {
            "type": "string",
            "description": "For open, with kind: an event or a reminder on any list.",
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
# An app asked to open whose list the turn has just shown ("open my calendar for tomorrow").
STAYS_OPEN = "{title} is open on the screen, showing what you just looked up."
# After an item opened by its number: what the model is told (the item's text follows
# it, as the screen shows it, `snapshot.render`) and code's answer.
OPENED_ITEM = ("{Noun} {n} is open on the screen.", "Opened {noun} {n}.")
GONE = "{Noun} {n} is no longer there: it could not be opened."
# What a number names in an app that opens no item: the row with its whole note.
WHOLE_ITEM = "{Noun} {n}:\n{line}{more}"
# One opened by its words or by the number a search gave it, not by its row (`_by_id`).
NAMED_ITEM = "{Noun}: {line}{more}"
NOT_LISTED = "No list of {title} holds it, so the screen stays as it is."
NAMED_GONE = "That {noun} is no longer there: it could not be opened."
NOT_BY_ID = "Only an event or a reminder opens by its id: say its kind."
NOT_A_NUMBER = "number is a whole number from 1, such as 2."
NOTHING_OPEN = "No {noun} is open. The list is already showing."
NOTHING_ON_SCREEN = "Nothing is open on the screen."
NO_TAB = "Say which tab in tab: {tabs}."
UNKNOWN_TAB = '{title} has no tab called "{tab}". Its tabs: {tabs}.'
TWO_TABS = '"{tab}" names more than one tab of {title}. Its tabs: {tabs}.'
NO_TABS = "{title} has no tabs."
NO_APP = "Say which app in app: {apps}."
UNKNOWN_APP = 'There is no app called "{app}". The apps: {apps}.'
NOT_READ = "{title} could not be read now."
NOT_CONNECTED = (
    "Not done: their mail is not connected. They can connect Gmail in Settings, under "
    "Connections."
)  # mail is the one app that needs a sign-in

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
    """The tabs of `app` it moves to, by id, with their names."""
    return dict(apps.PROVIDERS[app].tabs)


def _tabs(app: str) -> str:
    return ", ".join(_moves(app).values())


def _told() -> list[str]:
    """The apps the model may open: those offered with words for the model, in the
    page's order."""
    return [app for app in apps.PROVIDERS if app in apps.APPS]


def app_titles() -> str:
    """The apps the model may open, by title."""
    return ", ".join(apps.APPS[app].title for app in _told())


def app_named(said: str) -> str | None:
    """The one app `said` names, among those the model may open."""
    names = {name: (name, apps.APPS[name].title) for name in _told()}
    chosen = _named(said, names)
    return next(iter(chosen)) if len(chosen) == 1 else None


def tab_named(app: str, said: str) -> set[str]:
    """The tabs of `app` that `said` names."""
    labels = apps.PROVIDERS[app].labels
    moves = _moves(app)
    return _named(said, {tab: (tab, name, labels[tab]) for tab, name in moves.items()})


def _first_batch(app: str, tab: str) -> tuple[tuple[Ref, int], ...]:
    """The rows of the first batch of the tab `tab` of `app`, with their positions."""
    listed = apps.PROVIDERS[app].list(tab, None, None)
    return tuple((item.ref, listed.first + n) for n, item in enumerate(listed.items))


def _back(seen: snapshot.Snapshot) -> ToolResult:
    """The list the open item was opened from, with nothing open. The page sends no rows
    while an item is open: a tab's are its first batch read now; any other list's are
    those the chat was last shown of it (`snapshot.listed_before`)."""
    words = apps.APPS[seen.app].of(seen.what)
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


def show_list(app: str, tab: str | None, answer: str) -> ToolResult:
    """The first batch of the list of the tab `tab` of `app` (None: the one list of an
    app with no tabs), nothing open, `answer` the line for the person (the memories and
    the Spaces have their own, which counts them); the model is told how many rows it
    shows, as by a list tool (`App.shown`), in the tab's own words (`App.of`: Mail's
    drafts)."""
    provider = apps.PROVIDERS[app]
    words = apps.APPS[app].of(What(tab, None, ""))
    try:
        listed = provider.list(tab, None, None)
    except NotConnected:
        return ToolResult(NOT_CONNECTED, failed=True)
    except (BadRequest, Unreachable) as exc:
        log.warning("the tab %s of %s could not be read: %r", tab, app, exc)
        return ToolResult(NOT_READ.format(title=words.title), failed=True)
    rows = [(item.ref, listed.first + n) for n, item in enumerate(listed.items)]
    label = provider.labels[tab] if tab is not None else listed.what
    shown = {"app": app, "what": What(tab, None, label), "rows": rows, "open": None}
    if app == "knowledge" and tab in ("memories", "spaces"):
        noun = "saved memories" if tab == "memories" else "Spaces"
        if not rows:
            answer = f"You don’t have any {noun} yet."
        elif listed.next is not None:
            answer = f"Here are the first {len(rows)} {noun}."
        elif len(rows) == 1:
            one = "saved memory" if tab == "memories" else "Space"
            answer = f"You have one {one}."
        else:
            answer = f"You have {len(rows)} {noun}."
    return ToolResult(
        words.shown([ref for ref, _ in rows], label),
        data={"shown": shown, "answer": answer},
    )


def _switch(seen: snapshot.Snapshot, tab: object) -> ToolResult:
    """The first batch of the list of the one tab `tab` names, nothing open."""
    words = apps.APPS[seen.app]
    moves = _moves(seen.app)
    if not moves:
        return ToolResult(NO_TABS.format(title=words.title), failed=True)
    said = " ".join(tab.split()) if isinstance(tab, str) else ""
    if not said:
        raise Failure(NO_TAB.format(tabs=_tabs(seen.app)))
    chosen = tab_named(seen.app, said)
    if len(chosen) != 1:
        refused = TWO_TABS if chosen else UNKNOWN_TAB
        return ToolResult(
            refused.format(title=words.title, tab=said, tabs=_tabs(seen.app)),
            failed=True,
        )
    [named] = chosen
    return show_list(seen.app, named, SWITCHED.format(tab=moves[named]))


def _open(app: object) -> ToolResult:
    """The one app `app` names, on its first tab (an app with no tabs: its one list),
    nothing open. One the turn itself has put on the screen stays as it is."""
    said = " ".join(app.split()) if isinstance(app, str) else ""
    if not said:
        raise Failure(NO_APP.format(apps=app_titles()))
    named = app_named(said)
    if named is None:
        return ToolResult(UNKNOWN_APP.format(app=said, apps=app_titles()), failed=True)
    title, seen = apps.APPS[named].title, snapshot.seen()
    if seen is not None and seen.app == named and seen.source == "tool":
        return ToolResult(STAYS_OPEN.format(title=title))
    first = next(iter(_moves(named)), None)
    return show_list(named, first, OPENED.format(title=title))


def _number(number: object) -> int | None:
    """`number` as a whole number from 1 (also when given as "2"); None for none. Any
    other is a `Failure`."""
    if number is None:
        return None
    if isinstance(number, bool) or not isinstance(number, (int, str)):
        raise Failure(NOT_A_NUMBER)
    try:
        n = int(str(number).strip())
    except ValueError:
        raise Failure(NOT_A_NUMBER) from None
    if n < 1:
        raise Failure(NOT_A_NUMBER)
    return n


def _whole(provider: Provider, ref: Ref, words: App, n: int) -> ToolResult:
    """The item at position `n` of an app that opens none, with its whole note. The
    screen stays as it is."""
    noun = words.called(ref.kind)[0]
    try:
        item = provider.whole(ref.id)
    except Unreachable as exc:
        log.warning("item %s of %s could not be read: %r", n, words.name, exc)
        return ToolResult(NOT_READ.format(title=words.title), failed=True)
    if item is None:
        return ToolResult(GONE.format(Noun=noun.capitalize(), n=n), failed=True)
    told = WHOLE_ITEM.format(
        Noun=noun.capitalize(), n=n, line=item.line, more=item.more
    )
    return ToolResult(told, outside_text=item.outside_text)


# The ref of an item by its stored id, for the kinds that open by it (`_by_id`).
_REFS = {
    calendar_view.KIND: calendar_view.event_ref,
    reminders_view.KIND: reminders_view.reminder_ref,
}


def _by_id(id: str, kind: object) -> ToolResult:
    """The event or the reminder (`kind`) stored as `id`: its app on the first tab that
    lists it, and the item with its whole note for the model. With no such tab (an event
    that is over) the screen stays as it is, and the model is told."""
    if not isinstance(kind, str) or kind not in _REFS:
        raise Failure(NOT_BY_ID)
    name, provider = next(
        (name, each) for name, each in apps.PROVIDERS.items() if kind in each.kinds
    )
    words = apps.APPS[name]
    noun = words.called(kind)[0]
    item = provider.whole(_REFS[kind](id).id)
    if item is None:
        return ToolResult(NAMED_GONE.format(noun=noun), failed=True)
    told = NAMED_ITEM.format(Noun=noun.capitalize(), line=item.line, more=item.more)
    for tab in provider.tabs:
        if any(row.ref == item.ref for row in provider.list(tab, None, None).items):
            shown = show_list(name, tab, OPENED.format(title=words.title))
            text = f"{told}\n{shown}"
            break
    else:
        shown, text = None, f"{told}\n{NOT_LISTED.format(title=words.title)}"
    return ToolResult(
        text,
        data=shown.data if shown is not None else None,
        outside_text=item.outside_text,
    )


def _numbered(n: int, kind: str | None) -> ToolResult:
    """The item at position `n` of the list in view (`snapshot.numbered_list`, of items
    of `kind` when it is given) opened, beside that list, as the person's click on its
    row opens it. A number that names no row is a `Failure` (`snapshot.number`)."""
    ref = snapshot.number(n, kind)
    listed = snapshot.numbered_list(kind)
    words = apps.APPS[listed.app].of(listed.what)
    provider = apps.PROVIDERS[listed.app]
    if not provider.opens:
        return _whole(provider, ref, words, n)
    try:
        opened = provider.open(ref.id)
    except NotFound:
        opened = None
    except NotConnected:
        return ToolResult(NOT_CONNECTED, failed=True)
    except Unreachable as exc:
        log.warning("item %s of %s could not be opened: %r", n, listed.app, exc)
        return ToolResult(NOT_READ.format(title=words.title), failed=True)
    if opened is None:
        gone = GONE.format(Noun=words.noun.capitalize(), n=n)
        return ToolResult(gone, failed=True)
    said, answer = OPENED_ITEM
    shown = {
        "app": listed.app,
        "what": listed.what,
        "rows": list(listed.rows),
        "open": ref,
    }
    return ToolResult(
        said.format(Noun=words.noun.capitalize(), n=n),
        data={"shown": shown, "answer": answer.format(noun=words.noun, n=n)},
    )


def move(
    action: object,
    tab: object = None,
    app: object = None,
    number: object = None,
    kind: object = None,
    id: object = None,
) -> ToolResult:
    """`screen`: back, close or tab on the app open on the screen the reply was
    written from (`snapshot.seen`), whichever it is; open, the app `app` names, open
    or not, or, with `number`, the item that number names in the list in view (of items
    of `kind`, when it is given), or the item `id` of `kind` (`_by_id`). Nothing is
    changed but what is shown."""
    chosen = action.strip().lower() if isinstance(action, str) else None
    if chosen not in ACTIONS:
        raise Failure(f"action is one of {', '.join(ACTIONS)}.")
    if chosen == "open" and id is not None:
        return _by_id(str(id), kind)
    if chosen == "open" and number is not None:
        return _numbered(_number(number), kind if isinstance(kind, str) else None)
    if chosen == "open" and app == "knowledge" and tab in ("memories", "spaces"):
        return show_list(app, tab, "")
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
