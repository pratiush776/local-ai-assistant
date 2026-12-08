"""What is on the screen of a chat, as the turn engine (`assistant.agent.engine`) and
the web calls hold it: the chat's app view (`assistant.app_view`) read from its record
and recorded there, held for the tools of a turn's requests (`held`); the person's
clicks on it and their report of the rows on their screen (`screen_click`,
`screen_window`), each made by code with no model call; the lists fetched ahead and
listed again behind a list shown, on a thread of their own; and the small call that
reads whether a list just shown answers the person's message or they asked something
about it (`show_or_question`).

The engine calls `latest_view`, `view_of`, `held`, `listed`, `keep_seen`, `keep_view`,
`keep_closed`, `no_question_on_screen`, `fetch_ahead_behind`, `relist`,
`question_lines` and `asks_about_the_list`; the web calls call `screen_click` and
`screen_window`. What both this module and the engine need of a chat (its lock,
whether a question waits, settling what an earlier turn left open) is
`assistant.agent.between_turns`. Imports nothing of the engine.
"""

import logging
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from pathlib import Path

import httpx

from assistant import app_view, apps
from assistant.agent import between_turns
from assistant.context import builder
from assistant.conversations import attachments as files
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.events import Event
from assistant.models import gateway
from assistant.storage import APP_DB_PATH
from assistant.tools import registry

log = logging.getLogger(__name__)

# The tool that goes back to the list or closes the app on the chat's view: once it
# has, code writes the turn's answer (the engine's `_coded_answer`).
SCREEN_TOOL = "screen"
# The note that marks a turn code made for a list the user asked for on the screen: its
# request of the app's list tool is the screen's, not the model's (`_screen_call`).
SCREEN_CALL = "screen_call"

# Before a lone list tool's new list ends the turn with its one line (the engine's
# `_coded_answer`), one small call reads the person's newest message: whether seeing the
# list answers it ("show") or it asks something about it ("question": the model answers
# from the list with details, `builder.LIST_QUESTION`). Sampled: keep byte for byte.
SHOW_OR_QUESTION = (
    "The user said something to their assistant. The assistant looked up a list "
    "(emails, calendar events or reminders) and that whole list is now on the user's "
    "screen. Decide whether the list on the screen is already the full answer.\n"
    "show = yes: they asked what there is, or to see, open, list or check it. Seeing "
    'the list answers them. Examples: "show me my emails", "what\'s on my calendar '
    'tomorrow?", "what are my reminders today?", "any unread mail?", "what do I have '
    'this week?".\n'
    "question = no: they asked about one particular thing and need a sentence back: "
    "yes or no, who, when, what time, how many, what does it say, is there one about "
    'something. Examples: "am I free at 3pm tomorrow?", "who is in the 2pm meeting?", '
    '"did Lily email me?", "how many unread emails do I have?".\n'
    "Answer with exactly one word: show or question."
)
SHOW_OR_QUESTION_TOKENS = 8  # num_predict of that call
SHOW_OR_QUESTION_SECONDS = 60  # the whole call, gate included: past it, "question"


# ---------- the chat's view, read from the record and recorded there ----------


def _latest(entries: Sequence[record.Entry], what: str) -> record.Entry | None:
    """The latest note named `what` among the thread's `entries`, or None."""
    return next(
        (
            e
            for e in reversed(entries)
            if e.kind == "note" and e.payload["what"] == what
        ),
        None,
    )


def latest_view(entries: Sequence[record.Entry]) -> app_view.View | None:
    """The chat's app view: what its latest ``app_view`` note among the thread's
    `entries` keeps (`apps.kept`), with the rows on the person's screen the latest
    `app_view.WINDOW` note reports (`app_view.windowed`), or None."""
    note = _latest(entries, app_view.NOTE)
    if note is None:
        return None
    window = _latest(entries, app_view.WINDOW)
    return app_view.windowed(
        apps.kept(note.payload["data"]),
        None if window is None else window.payload["data"],
    )


def view_of(thread_id: str, db_path: Path) -> app_view.View | None:
    """The chat's app view, read from the record (None once its app is closed), with
    the rows on the person's screen (`app_view.windowed`)."""
    note = record.latest_note(thread_id, app_view.NOTE, db_path=db_path)
    if note is None:
        return None
    window = record.latest_note(thread_id, app_view.WINDOW, db_path=db_path)
    return app_view.windowed(
        apps.kept(note.payload["data"]),
        None if window is None else window.payload["data"],
    )


def listed(own: list[record.Entry]) -> frozenset[str]:
    """The tools that make a list (`apps.LISTS`) among the requests of the turn whose
    entries are `own`: of every step so far, the one running included."""
    return frozenset(
        request["name"]
        for e in own
        if e.kind == "assistant"
        for request in e.payload["requests"]
        if request["name"] in apps.LISTS
    )


@contextmanager
def held(
    thread_id: str,
    db_path: Path,
    request_id: str | None = None,
    lists: frozenset[str] = frozenset(),
    growing: bool = False,
    ahead: bool = False,
    again: bool = False,
    entries: Sequence[record.Entry] | None = None,
) -> Iterator[app_view.Screen]:
    """The chat's app view, held for the tool calls inside the block
    (`app_view.current`), with the version of its latest view, shown or closed;
    `request_id` is the request they run, whose numbers name the rows of the view its
    reply was written from (`_seen`), and `lists` the list tools its turn asked for
    (`listed`). With no request (a click), a number names a row of the view held.
    `growing`: the user asked for more of the list held (`app_view.Screen.growing`);
    `ahead` and `again`: code fetches ahead, or lists the list held again, behind a
    list shown (`_fetch_ahead`).

    For a request, all of it is read from one reading of the thread's entries: the
    caller's (`entries`) when it has just read them and recorded nothing since, else
    read here. With no request, the view's notes are read from the record."""
    if request_id is not None and entries is None:
        entries = record.entries(thread_id, db_path=db_path)
    if entries is None:
        note = record.latest_note(thread_id, app_view.NOTE, db_path=db_path)
        view = view_of(thread_id, db_path)
    else:
        note = _latest(entries, app_view.NOTE)
        view = latest_view(entries)
    data = {} if note is None else note.payload["data"]
    seen = None if request_id is None else _seen(entries, request_id)
    screen = app_view.Screen(
        view,
        request_id,
        data.get("version", 0),
        lists,
        seen=seen,
        growing=growing,
        ahead=ahead,
        again=again,
    )
    with app_view.held(screen):
        yield screen


def keep_seen(
    thread_id: str, turn_id: str | None, requests: list[dict], db_path: Path
) -> None:
    """Record, before any of `requests` (one reply's, as recorded) is checked, the
    chat's app view as the reply was written from it (`app_view.SEEN`): the rows their
    numbers name, with each item's id and what it is called, from then on, whatever
    the view becomes while they run or wait for the user. What is open on it, and the
    fences, are left out: a number names a row. Nothing is recorded when the chat has
    no view: their numbers name nothing (`_seen`)."""
    view = view_of(thread_id, db_path)
    if view is None:
        return
    view = replace(view, fence=None, open=None, open_text=None, open_fence=None)
    record.append_note(
        thread_id,
        turn_id,
        app_view.SEEN,
        {"requests": [request["id"] for request in requests], "view": view.data()},
        db_path=db_path,
    )


def _seen(entries: Sequence[record.Entry], request_id: str) -> app_view.View | None:
    """The app view the reply of the request `request_id` was written from, as its
    `app_view.SEEN` note among the thread's `entries` keeps it (`keep_seen`); None when
    no note names the request: the chat had no view then."""
    for entry in reversed(entries):
        if (
            entry.kind == "note"
            and entry.payload["what"] == app_view.SEEN
            and request_id in entry.payload["data"]["requests"]
        ):
            return apps.kept(entry.payload["data"]["view"])
    return None


def _view_event(view: app_view.View | None) -> Event:
    """The ``view`` event: the view as the page receives it, None once its app is
    closed."""
    return Event("view", data={"view": None if view is None else view.page()})


def _fenced(view: app_view.View) -> app_view.View:
    """`view` with the untrusted-data fences it lacks (`record.fence_for`), each made
    once, here, when its app's rows are outside text: around its rows, and around the
    text of the item open on it."""
    app = view.app
    if not app.outside_text:
        return view
    if view.rows and view.fence is None:
        view = replace(view, fence=record.fence_for(app.list_tool))
    if view.open_text is not None and view.open_fence is None and app.open_tool:
        view = replace(view, open_fence=record.fence_for(app.open_tool))
    return view


def keep_view(
    thread_id: str, turn_id: str | None, view: app_view.View, db_path: Path
) -> Event:
    """Record `view` as the chat's app view, its fences made (`_fenced`); the
    ``view`` event saying so."""
    view = _fenced(view)
    record.append_note(thread_id, turn_id, app_view.NOTE, view.data(), db_path=db_path)
    return _view_event(view)


def keep_closed(
    thread_id: str,
    turn_id: str | None,
    version: int,
    app: app_view.App,
    db_path: Path,
) -> Event:
    """Record that `app` was closed (`app_view.closed`, the view of `version` closed):
    the chat has no view from now on; the ``view`` event saying so."""
    record.append_note(
        thread_id,
        turn_id,
        app_view.NOTE,
        app_view.closed(version, app),
        db_path=db_path,
    )
    return _view_event(None)


def no_question_on_screen(
    thread_id: str, turn_id: str | None, db_path: Path
) -> Event | None:
    """When the chat's app view marks a row as asked about (`asking`) and no question
    waits any more (it was answered, or a new message was sent instead): the view
    without it, recorded, as its ``view`` event. None when nothing was marked."""
    view = view_of(thread_id, db_path)
    if view is None or view.asking is None:
        return None
    return keep_view(thread_id, turn_id, replace(view, asking=None), db_path)


# ---------- the person's clicks, and the lists made behind them ----------


def screen_click(
    thread_id: str,
    action: str,
    value: int | str | None,
    version: int | None,
    *,
    db_path: Path = APP_DB_PATH,
) -> app_view.View | None | str:
    """A click on the chat's app view, made by code with no model call. `action` is
    one of the open app's row actions on the row numbered `value` (Mail's "open",
    Reminders' "done" and "undone": `App.act`), "back" (to the list), "close" (the app
    closed: the chat has no view from then on), "tab" (the list of the open app's tab
    whose id is `value`), "search" (the open app searched for the user's words
    `value`, for an app that has a search), "more" (the next rows of the list held
    added at its end, as the next version of the same list: `App.more`; with no more
    to load, the view is given back as it is and nothing is recorded) or "start" (the
    app named `value`, the
    default one when None, opened on its first tab, or on none when it has none, in a
    chat that has no view of it: none yet, its app was closed, or another app's view
    is open, which it replaces;
    `version` is None). A list is made through the same door as the app's list tool
    (that tool, run under the chat's view) and recorded as a request of it
    (`_screen_call`), so the model reads its rows where it reads any list's; a row
    action that lists the list again is recorded the same way (`relist`); "more"
    records no request (its rows are read where the list's are). The new view and the
    click (a ``screen_event`` note, for the model to be told with the user's next
    message) are recorded as notes of no turn.

    Returns the view after the click (None after "close"), or why nothing was done:
    "busy" (a turn holds the thread, or a question waits in it), "missing" (the chat
    has no view), "stale" (`version` is not the view's, or the chat has a view of that
    app already for "start"), "app" (no app has that name), "action" (the open app
    does not do that), "tab" (the open app has no such tab), "row" (no such row on the
    list), "failed" (the row action could not be done or the list could not be made:
    logged, and nothing is recorded).

    Behind a list of an app that fetches ahead (`App.ahead`: Mail), made or grown by
    the click, code fetches ahead once the chat is free again (`_fetch_ahead`): the
    list again when it was shown from a kept page too old, then the next page."""
    lock = between_turns.thread_lock(thread_id)
    if not lock.acquire(blocking=False):
        return "busy"
    behind: Callable[[], None] | None = None
    try:
        if between_turns.question_waits(thread_id, db_path):
            return "busy"
        view = view_of(thread_id, db_path)
        if action == "start":
            app = apps.named(apps.DEFAULT if value is None else str(value))
            if app is None:
                return "app"
            if view is not None and view.app is app:
                return "stale"
        else:
            if view is None:
                return "missing"
            if version != view.version:
                return "stale"
            app = view.app
            if action == "tab" and value not in app.tabs:
                return "tab"
            if action == "search" and app.search_arguments is None:
                return "action"
            if action not in (
                "back",
                "close",
                "tab",
                "search",
                "more",
                *app.row_actions,
            ):
                return "action"
        refreshed = False  # a row action listed the list again (`relist`)
        if view is None or action in ("start", "tab", "search"):
            listed = _asked_list(thread_id, app, action, value, db_path)
            if listed is None:
                return "failed"
            after, event, stale = listed
            if app.ahead:
                shown = after.version if stale else None
                behind = partial(_fetch_ahead, thread_id, app, db_path, shown)
        elif action == "back":
            after = replace(view, open=None, open_text=None, open_fence=None)
            event = {"event": "back"}
        elif action == "close":
            keep_closed(thread_id, None, view.version, app, db_path)
            record.append_note(
                thread_id,
                None,
                builder.SCREEN_EVENT,
                {"event": "closed"},
                db_path=db_path,
            )
            return None
        elif action == "more":
            if not view.more or app.more is None:
                return view
            with held(thread_id, db_path, growing=True) as screen:
                grown = app.more()
            if not grown or not screen.changed or screen.view is None:
                log.warning("more rows of a %s view could not be listed", app.name)
                return "failed"
            after = screen.view
            event = {"event": "more", "loaded": len(after.rows)}
            if app.ahead:
                behind = partial(_fetch_ahead, thread_id, app, db_path)
        else:
            if not isinstance(value, int) or view.row(value) is None:
                return "row"
            with held(thread_id, db_path) as screen:
                done = app.act(action, value)
            if done is None or not screen.changed or screen.view is None:
                log.warning(
                    "%s on row %s of a %s view could not be done",
                    action,
                    value,
                    app.name,
                )
                return "failed"
            after, event = screen.view, done
            refreshed = screen.refreshed
        after = _fenced(after)
        relisted = relist(thread_id, after, db_path) if refreshed else None
        if relisted is not None:
            after = relisted
        else:
            record.append_note(
                thread_id, None, app_view.NOTE, after.data(), db_path=db_path
            )
        record.append_note(
            thread_id, None, builder.SCREEN_EVENT, event, db_path=db_path
        )
        return after
    finally:
        lock.release()
        if behind is not None:
            _behind(behind)


def screen_window(
    thread_id: str,
    first: int,
    last: int,
    version: int,
    *,
    db_path: Path = APP_DB_PATH,
) -> app_view.View | str:
    """The page's report that rows `first` to `last` of the chat's list are on the
    person's screen (cut to `app_view.WINDOW_MOST` rows from `first`), recorded as an
    `app_view.WINDOW` note of no turn: from the model's next request on it is shown
    those rows. It is no click: the version stays, no request, turn or screen event is
    recorded, and it is taken while a turn runs or a question waits, since it changes
    nothing a turn has read and the view's own note is left as it is (`view_of` lays
    the window over it).

    Returns the view with that window, or why nothing was done: "missing" (the chat
    has no view), "stale" (`version` is not the view's), "window" (they are not rows
    of the list, or `first` comes after `last`)."""
    view = view_of(thread_id, db_path)
    if view is None:
        return "missing"
    if version != view.version:
        return "stale"
    window = app_view.reported(view, first, last)
    if window is None:
        return "window"
    record.append_note(thread_id, None, app_view.WINDOW, window, db_path=db_path)
    return app_view.windowed(view, window)


def _asked_list(
    thread_id: str,
    app: app_view.App,
    action: str,
    value: int | str | None,
    db_path: Path,
) -> tuple[app_view.View, dict, bool] | None:
    """The list of `app` a click asks for ("tab", "search" or "start", see
    `screen_click`), made through the same door as its list tool under the chat's view
    and recorded as a request of it (`_screen_call`), the click's ``screen_event``
    data, and whether it was shown from a kept page too old (the tool's
    ``data["stale"]``: it is to be listed again, `_fetch_ahead`). None when the list
    could not be made (the tool's name is logged, and nothing is recorded)."""
    if action == "search" and app.search_arguments is not None:
        words = str(value)
        arguments = app.search_arguments(words)
        event: dict = {"event": "search", "query": words}
    else:
        tab = next(iter(app.tabs), None) if action == "start" else str(value)
        arguments = app.tab_arguments(tab)
        event = (
            {"event": "start"}
            if action == "start"
            else {"event": "tab", "tab": tab, "label": app.tabs[tab]}
        )
    started = time.perf_counter()
    with held(thread_id, db_path) as screen:
        found = registry.run(app.list_tool, arguments)
    ms = round((time.perf_counter() - started) * 1000)
    if (
        found.failed
        or not screen.changed
        or screen.view is None
        or screen.view.app is not app
    ):
        # the tool's name, never its result: that is the chat's, and a log outlives it
        log.warning(
            "a %s list asked for on the screen could not be made: %s %s",
            app.name,
            app.list_tool,
            "failed" if found.failed else "made no list of it",
        )
        return None
    request_id = _screen_call(thread_id, app.list_tool, arguments, found, ms, db_path)
    listed = replace(screen.view, request_id=request_id)
    if action == "search":
        listed = replace(listed, search=words)
    return listed, event, bool((found.data or {}).get("stale"))


def _behind(work: Callable[[], None]) -> None:
    """Start `work` on a thread of its own, behind the call that asked for it
    (`_fetch_ahead`): nothing waits on it."""
    threading.Thread(target=work, name="fetch-ahead", daemon=True).start()


def fetch_ahead_behind(thread_id: str, app: app_view.App, db_path: Path) -> None:
    """Behind a new list of `app` (one that fetches ahead: `App.ahead`) a request of
    a turn made, fetch ahead its next page on a thread of its own (`_fetch_ahead`)."""
    _behind(partial(_fetch_ahead, thread_id, app, db_path))


def _fetch_ahead(
    thread_id: str, app: app_view.App, db_path: Path, shown: int | None = None
) -> None:
    """Behind a list of `app` (one that fetches ahead: `App.ahead`) made or grown in
    the chat, on a thread of its own (`_behind`): when the person was shown it from a
    kept page too old (`shown`: its version), list it again (`_list_again`); then fetch
    ahead what the list held would load next (`app_view.Screen.ahead`). Nothing waits
    on it: a failure is logged."""
    try:
        if shown is not None:
            _list_again(thread_id, app, shown, db_path)
        with held(thread_id, db_path, ahead=True):
            ahead = registry.run(app.list_tool, {})
        if ahead.failed:
            log.info(
                "a %s page was not fetched ahead: %s failed", app.name, app.list_tool
            )
    except Exception:
        log.exception("fetching ahead for a %s list failed", app.name)


def _list_again(thread_id: str, app: app_view.App, shown: int, db_path: Path) -> None:
    """The person was shown the list of `app` whose version is `shown` from a kept
    page too old: list it again from its source (`app_view.Screen.again`, the
    arguments of its first tab, which made it), and when its rows are not the ones
    shown, record it as a new list the screen asked for (`_screen_call`, then its view,
    with no screen event): the model reads the fresh rows from its next request on, and
    the page on its next read of the chat. Only while the chat still shows that very
    list as it was (the same version, nothing open), and, as for a click, while no
    turn holds the chat and no question waits in it; else nothing is recorded, and the
    fresh page stays kept.

    The chat can be deleted at any moment meanwhile (a delete takes no lock of the
    chat's). Every write that would add something of its own to the chat is made only
    while the chat is still there (`existing`), and the others need what the delete
    erased, so a chat deleted meanwhile keeps nothing of it: that is logged without the
    chat's id."""
    arguments = app.tab_arguments(next(iter(app.tabs), None))
    started = time.perf_counter()
    with held(thread_id, db_path, again=True) as screen:
        found = registry.run(app.list_tool, arguments)
    ms = round((time.perf_counter() - started) * 1000)
    if found.failed:
        log.info("a %s list was not listed again: %s failed", app.name, app.list_tool)
        return
    if not screen.changed or screen.view is None or screen.view.version != shown + 1:
        return  # the same rows, or the chat's view changed meanwhile
    lock = between_turns.thread_lock(thread_id)
    if not lock.acquire(blocking=False):
        return
    try:
        if between_turns.question_waits(thread_id, db_path):
            return
        view = view_of(thread_id, db_path)
        if view is None or view.version != shown or view.open is not None:
            return
        try:
            request_id = _screen_call(
                thread_id, app.list_tool, arguments, found, ms, db_path, existing=True
            )
            fresh = _fenced(replace(screen.view, request_id=request_id))
            record.append_note(
                thread_id,
                None,
                app_view.NOTE,
                fresh.data(),
                existing=True,
                db_path=db_path,
            )
        except record.RecordError:
            if _still_there(thread_id, db_path):
                raise
            log.info("a %s list listed again was not kept: its chat is gone", app.name)
    finally:
        lock.release()


def _still_there(thread_id: str, db_path: Path) -> bool:
    """Whether the chat is still in the index (`store.get_thread`): neither deleted nor
    left by an older version as ``deleted``."""
    thread = conversations.get_thread(thread_id, db_path=db_path)
    return thread is not None and thread.status != "deleted"


def _screen_call(
    thread_id: str,
    tool: str,
    arguments: dict,
    found: str,
    ms: int,
    db_path: Path,
    *,
    existing: bool = False,
) -> str:
    """Record a list the user asked for on the screen the way a list the model asked
    for is recorded: a reply with no text that asks the list tool `tool` with
    `arguments`, and its result `found` (fenced when that tool reads others' text, as
    every such result is), in a turn of its own with no user message. A
    ``screen_call`` note marks the request as the screen's, not the model's, and the
    turn's ``cleared`` note ends it at once, so from the model's next request on the
    list's rows are shown in place of that result, exactly as for a list the model
    made. Requests an earlier turn left open get their result first
    (`between_turns.settle_earlier`), as when a message comes. Returns the request's id.

    `existing`: the reply and the ``screen_call`` note are recorded only while the
    chat is still there (`record.append_note`'s `existing`); the result and the
    ``cleared`` note name entries a delete erases, so they are refused without it."""
    between_turns.settle_earlier(thread_id, db_path)
    turn_id = record.new_turn_id()
    reply = record.append_assistant(
        thread_id,
        turn_id,
        "",
        requests=[{"name": tool, "arguments": arguments}],
        stop_reason=None,
        existing=existing,
        db_path=db_path,
    )
    [request] = reply.payload["requests"]
    result = record.append_tool_result(
        thread_id,
        request["id"],
        found,
        trusted=between_turns.trusted(tool),
        ms=ms,
        db_path=db_path,
    )
    record.append_note(
        thread_id,
        turn_id,
        SCREEN_CALL,
        {"request_id": request["id"]},
        existing=existing,
        db_path=db_path,
    )
    record.append_note(
        thread_id, turn_id, "cleared", {"through": result.id}, db_path=db_path
    )
    return request["id"]


def relist(thread_id: str, view: app_view.View, db_path: Path) -> app_view.View | None:
    """Record `view`, its app's list listed again after a change to its items
    (`Screen.refresh`), as a list the screen asked for at this point of the
    conversation (`_screen_call`: its app's list tool, with the arguments of the
    request that made the list, and the sentence a list of these rows gets: its app's
    `empty` one when there are none). From the model's next request on, the rows as
    they are now are shown in that newest result, directly before what comes next,
    and the list's earlier result is retired. Then `view`, made by that request, is
    the chat's view: same version, as nothing changed on the screen. Returns it.

    The arguments are read from the record; when the request that made the list is not
    there, nothing is recorded (logged) and None is returned: the caller keeps `view`
    as it is."""
    arguments = next(
        (
            request["arguments"]
            for entry in reversed(record.entries(thread_id, db_path=db_path))
            if entry.kind == "assistant"
            for request in entry.payload["requests"]
            if request["id"] == view.request_id
        ),
        None,
    )
    if arguments is None:
        log.warning("the request of a %s list is not in the record", view.app.name)
        return None
    app = view.app
    if not view.rows and app.empty is not None:
        found = app.empty.format(what=view.what)
    else:
        found = app.shown(len(view.rows), view.what, view.total)
    request_id = _screen_call(thread_id, app.list_tool, arguments, found, 0, db_path)
    relisted = replace(view, request_id=request_id)
    record.append_note(thread_id, None, app_view.NOTE, relisted.data(), db_path=db_path)
    return relisted


# ---------- a list shown: only to see, or asked about ----------


def question_lines(view: app_view.View) -> dict:
    """The lines around the details of the list `view` the person asked something
    about (a ``list_question`` note's ``head``, and its ``tail`` when it has one): how
    many it shows (`app_view.DETAILS_HEAD`), or, when it holds more rows than are on
    the person's screen (the details are of those only), which rows of how many are on
    the screen (`App.window_head`) and that the others can be named too
    (`App.window_tail`)."""
    app, shown = view.app, view.in_window()
    if len(shown) == len(view.rows):
        head = app_view.DETAILS_HEAD.format(
            title=app.title,
            count=app.counted(len(view.rows), view.total),
            what=view.what,
        )
        return {"head": head}
    loaded = len(view.rows)
    return {
        "head": app.window_head.format(
            loaded=loaded, first=shown[0].n, last=shown[-1].n
        ),
        "tail": app.window_tail.format(loaded=loaded),
    }


def asks_about_the_list(
    own: list[record.Entry], *, model: str, turn_id: str | None
) -> bool:
    """Whether the person's newest message of the turn whose entries are `own` asks
    something about the list just shown rather than only to see it
    (`show_or_question`, made with the turn's `model` and `turn_id`); False when the
    turn has no message from them."""
    said = next((e for e in reversed(own) if e.kind == "user"), None)
    if said is None or not said.payload["text"].strip():
        return False
    # its pictures as markers: the call reads text only
    message = files.plain(said.payload["text"], said.payload.get("attachments", []))
    kind = show_or_question(message, model=model, turn_id=turn_id)
    return kind == "question"


def show_or_question(message: str, *, model: str, turn_id: str | None) -> str:
    """ "question" when the person's `message` asks something about the list on the
    screen, else "show": one call with no tools, thinking off, at temperature 0, at most
    `SHOW_OR_QUESTION_TOKENS` out (`SHOW_OR_QUESTION`, with `message` as it was
    written). Its reply is read trimmed, lower-cased and without a closing full stop;
    any other reply is "show". A call that failed or ran over `SHOW_OR_QUESTION_SECONDS`
    is "question" (logged): an answer said over a list costs a sentence, a question
    left unanswered costs the answer (measured 2026-12-06: with the model server
    shared, 14 calls timed out at 20 s and every one hid an answer)."""
    try:
        reply = gateway.chat(
            [
                {"role": "system", "content": SHOW_OR_QUESTION},
                {"role": "user", "content": message},
            ],
            purpose="show_or_question",
            model=model,
            lane="foreground",
            turn_id=turn_id,
            think=False,
            options={"temperature": 0, "num_predict": SHOW_OR_QUESTION_TOKENS},
            timeout=SHOW_OR_QUESTION_SECONDS,
        )
    except (gateway.ContextOverflow, httpx.HTTPError) as exc:
        log.warning("whether a list answers the message could not be asked: %s", exc)
        return "question"
    said = reply.content.strip().lower().removesuffix(".")
    return "question" if said == "question" else "show"
