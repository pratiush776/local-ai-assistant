"""What the screen says of a tool's work, written by code from the tool's name and the
arguments of its request, never by the model: the sentence while the model still writes
those arguments (`naming`), the one while the tool runs (`label`), the line it leaves
once it ended (`line`), and a turn's steps read back from the record (`steps`), in the
same lines.

The arguments are the model's text, shown as plain text only (`_shown`): one line, its
control and format characters taken out, its whitespace squeezed, cut to `CUT`
characters with "…". A web address shows its host alone (`_host`); a day is written in
words from a real 'YYYY-MM-DD' (`_day`); an email's number is a whole number. A tool
whose arguments give nothing to name keeps its plain words (`WORDS`), and a tool not in
the table the words of any work (`UNKNOWN`). A failure is said in the tool's own words,
never in the words of the error.
"""

import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

from assistant import mail_view
from assistant.agent import between_turns, changes
from assistant.conversations import record
from assistant.tools import menu, when
from assistant.tools.tool import Failure

CUT = 60  # the most characters of one argument shown
MORE = "…"


@dataclass(frozen=True)
class Words:
    """What the screen says of one request: while it runs (`doing`, ending in "…"),
    and once it ended, done (`done`) or not (`failed`)."""

    doing: str
    done: str
    failed: str


WORKING = "Working…"
UNKNOWN = Words(WORKING, "Finished a step", "A step did not work")

_CALENDAR = Words(
    "Checking your calendar…", "Checked your calendar", "Could not check your calendar"
)
_REMINDERS = Words(
    "Checking your reminders…",
    "Checked your reminders",
    "Could not check your reminders",
)
_ADD_REMINDER = Words(
    "Adding the reminder…", "Added the reminder", "Could not add the reminder"
)
_FILES = Words(
    "Searching your files…", "Searched your files", "Could not search your files"
)
_PEOPLE = Words(
    "Looking through your people…",
    "Looked through your people",
    "Could not look through your people",
)
_WORK_OUT = Words("Working it out…", "Worked it out", "Could not work it out")

# Each tool's plain words, by its name: what the app does (`tools.registry`), then what
# the model asks for by another name (`tools.menu`).
WORDS = {
    "day": Words("Checking your day…", "Checked your day", "Could not check your day"),
    "list_events": _CALENDAR,
    "find_event": _CALENDAR,
    "add_event": Words(
        "Adding the event…", "Added the event", "Could not add the event"
    ),
    "update_event": Words(
        "Changing the event…", "Changed the event", "Could not change the event"
    ),
    "delete_event": Words(
        "Deleting the event…", "Deleted the event", "Could not delete the event"
    ),
    "create_calendar_event": Words(
        "Adding the event and sending the invitations…",
        "Added the event and sent the invitations",
        "Could not add the event",
    ),
    "list_reminders": _REMINDERS,
    "add_reminder": _ADD_REMINDER,
    "add_reminder_from_now": _ADD_REMINDER,
    "update_reminder": Words(
        "Changing the reminder…",
        "Changed the reminder",
        "Could not change the reminder",
    ),
    "delete_reminder": Words(
        "Deleting the reminder…",
        "Deleted the reminder",
        "Could not delete the reminder",
    ),
    "find_emails": Words(
        "Searching your email…", "Searched your email", "Could not search your email"
    ),
    "read_email": Words(
        "Reading an email…", "Read an email", "Could not open the email"
    ),
    "mark_emails": Words(
        "Changing your emails…", "Changed your emails", "Could not change your emails"
    ),
    "screen": Words(
        "Moving around the app…",
        "Moved around the app",
        "Could not move around the app",
    ),
    "open_space": Words(
        "Opening your spaces…", "Opened your spaces", "Could not open your spaces"
    ),
    "list_drafts": Words(
        "Checking your drafts…", "Checked your drafts", "Could not check your drafts"
    ),
    "draft_email": Words(
        "Writing a draft…", "Wrote a draft", "Could not write the draft"
    ),
    "update_draft": Words(
        "Changing the draft…", "Changed the draft", "Could not change the draft"
    ),
    "delete_draft": Words(
        "Deleting the draft…", "Deleted the draft", "Could not delete the draft"
    ),
    "search_knowledge": _FILES,
    "deep_search": _FILES,
    "erase_memory": Words(
        "Removing the memory…", "Removed the memory", "Could not remove the memory"
    ),
    "find_people": _PEOPLE,
    "recent_people_notes": _PEOPLE,
    "add_person": Words(
        "Adding them to People…",
        "Added them to People",
        "Could not add them to People",
    ),
    "update_person": Words(
        "Changing People…", "Changed People", "Could not change People"
    ),
    "delete_person": Words(
        "Removing them from People…",
        "Removed them from People",
        "Could not remove them from People",
    ),
    "web_search": Words(
        "Searching the web…", "Searched the web", "Could not search the web"
    ),
    "web_fetch": Words(
        "Reading the page…", "Read the page", "The page could not be read"
    ),
    "calculate": _WORK_OUT,
    "shift_date": _WORK_OUT,
    "days_between": _WORK_OUT,
    # each starts a job that makes it in the background
    "edit_picture": Words(
        "Starting your edit…", "Started your edit", "Could not start your edit"
    ),
    "make_picture": Words(
        "Starting your picture…", "Started your picture", "Could not start your picture"
    ),
    "animate_picture": Words(
        "Animating your picture…", "Started your video", "Could not start your video"
    ),
    "make_and_animate_picture": Words(
        "Queuing your picture and video…",
        "Queued your picture and video",
        "Could not queue both steps",
    ),
    "make_video": Words(
        "Starting your video…", "Started your video", "Could not start your video"
    ),
    "find": Words("Looking for it…", "Looked for it", "Could not look for it"),
    "open": Words("Opening it…", "Opened it", "Could not open it"),
    "change_event": Words(
        "Changing the event…", "Changed the event", "Could not change the event"
    ),
    "change_reminder": Words(
        "Changing the reminder…",
        "Changed the reminder",
        "Could not change the reminder",
    ),
    "write_email": Words(
        "Writing a draft…", "Wrote a draft", "Could not write the draft"
    ),
    "save_person": Words(
        "Changing People…", "Changed People", "Could not change People"
    ),
    "web": Words("Looking on the web…", "Looked on the web", "Could not use the web"),
    "work_out": _WORK_OUT,
    "picture": Words(
        "Starting your picture…", "Started your picture", "Could not start your picture"
    ),
}
# What `find` looks through, by its `what`.
_LOOKS_THROUGH = {
    "events": _CALENDAR,
    "reminders": _REMINDERS,
    "emails": WORDS["find_emails"],
    "drafts": WORDS["list_drafts"],
    "people": _PEOPLE,
    "notes": _FILES,
}
# The changes whose request takes the model a while to write: a whole email, a picture's
# description. What it writes is a draft or a description; the question comes after it.
_WRITES_LONG = {
    "write_email": "Writing a draft…",
    "picture": "Describing your picture…",
}


# ---------- an argument as it is shown ----------


def _cut(text: str) -> str:
    """`text` cut to `CUT` characters, with "…" when it was longer."""
    if len(text) <= CUT:
        return text
    return text[:CUT].rstrip() + MORE


def _plain(value: object) -> str | None:
    """`value` as plain text on one line: every control, format and separator
    character a space, the spaces squeezed; None for anything but text, or text with
    nothing to show."""
    if not isinstance(value, str):
        return None
    spaced = "".join(
        " " if unicodedata.category(char)[0] in "CZ" else char for char in value
    )
    return " ".join(spaced.split()) or None


def _shown(value: object) -> str | None:
    """`value` as it is shown in a line (`_plain`, cut to `CUT`)."""
    plain = _plain(value)
    return _cut(plain) if plain is not None else None


def _quoted(value: object) -> str | None:
    """An item's own text, as it is shown in quotes."""
    shown = _shown(value)
    return f'"{shown}"' if shown is not None else None


def _host(value: object) -> str | None:
    """The host of a web address that `web_fetch` would read (http or https), and
    nothing else of it: no path, no query, no user or password, no port."""
    plain = _plain(value)
    if plain is None:
        return None
    try:
        parts = urlsplit(plain)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not host:
        return None
    host = host.rstrip(".")
    if "." not in host or not all(char.isalnum() or char in ".-_" for char in host):
        return None
    return _cut(host)


def _day(value: object) -> str | None:
    """A day given as 'YYYY-MM-DD', in words ('Thursday, May 16'); None for anything
    else."""
    if not isinstance(value, str):
        return None
    try:
        return when.in_words(when.day(value))
    except Failure:
        return None


def _number(value: object) -> int | None:
    """A whole number from 1 (a position in a list); None for anything else."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


def _doing(text: str) -> str:
    """`text` as a sentence of work under way: ending in "…", once."""
    return text if text.endswith(MORE) else text + MORE


def _named(verb: str, past: str, what: str, failed: str) -> Words:
    """The words of a request that names `what`: "<verb> <what>…", "<past> <what>",
    "<failed> <what>"."""
    return Words(_doing(f"{verb} {what}"), f"{past} {what}", f"{failed} {what}")


# ---------- each tool's words from its arguments ----------


def _web_search(args: dict) -> Words | None:
    query = _shown(args.get("query"))
    if query is None:
        return None
    return _named(
        "Searching the web:", "Searched the web:", query, "Could not search the web:"
    )


def _web_fetch(args: dict) -> Words | None:
    host = _host(args.get("url"))
    if host is None:
        return None
    return Words(
        _doing(f"Reading {host}"), f"Read {host}", f"{host}: could not be read"
    )


def _span(args: dict) -> str | None:
    """'for Thursday, May 16', or 'from Thursday, May 16 to Friday, May 17' with a
    last day after the first."""
    first = _day(args.get("date"))
    if first is None:
        return None
    last = _day(args.get("until"))
    if last is None or last == first:
        return f"for {first}"
    return f"from {first} to {last}"


def _day_of(args: dict) -> Words | None:
    span = _span(args)
    if span is None:
        return None
    return _named(
        "Checking your day", "Checked your day", span, "Could not check your day"
    )


def _find(args: dict) -> Words | None:
    what = _plain(args.get("what"))
    return _LOOKS_THROUGH.get(what.lower()) if what is not None else None


def _list_events(args: dict) -> Words | None:
    span = _span(args)
    if span is None:
        return None
    return _named(
        "Checking your calendar",
        "Checked your calendar",
        span,
        "Could not check your calendar",
    )


def _find_event(args: dict) -> Words | None:
    title = _shown(args.get("title"))
    if title is None:
        return None
    return Words(
        f"Looking for {title} in your calendar…",
        f"Looked for {title} in your calendar",
        f"Could not look for {title} in your calendar",
    )


def _add_event(args: dict) -> Words | None:
    title = _quoted(args.get("title"))
    if title is None:
        return None
    return Words(
        f"Adding {title} to your calendar…",
        f"Added {title} to your calendar",
        f"Could not add {title} to your calendar",
    )


def _create_calendar_event(args: dict) -> Words | None:
    title = _quoted(args.get("title"))
    if title is None:
        return None
    return Words(
        f"Adding {title} and sending the invitations…",
        f"Added {title} and sent the invitations",
        f"Could not add {title}",
    )


def _list_reminders(args: dict) -> Words | None:
    span = _span(args)
    if span is None:
        return None
    return _named(
        "Checking your reminders",
        "Checked your reminders",
        span,
        "Could not check your reminders",
    )


def _add_reminder(args: dict) -> Words | None:
    text = _quoted(args.get("text"))
    if text is None:
        return None
    return _named(
        "Adding the reminder", "Added the reminder", text, "Could not add the reminder"
    )


def _find_emails(args: dict) -> Words | None:
    """By the search it makes: its words and its sender ("Searching your email: invoice
    from Northwind…"); else the user's label, or the tab its `which` is ("Showing
    Starred…")."""
    words = _plain(args.get("words"))
    sender = _plain(args.get("sender"))
    if words is not None or sender is not None:
        query = _cut(" ".join(filter(None, [words, sender and f"from {sender}"])))
        return _named(
            "Searching your email:",
            "Searched your email:",
            query,
            "Could not search your email:",
        )
    label = _shown(args.get("label"))
    which = label.lower() if label is not None else args.get("which")
    if which in mail_view.TABS and which != "all":
        label = mail_view.TABS[which][0]  # its tab's own name: "Starred"
    if label is None:
        return None
    return _named("Showing", "Showed", label, "Could not show")


def _read_email(args: dict) -> Words | None:
    number = _number(args.get("number"))
    if number is None:
        return None
    return _named("Opening email", "Opened email", str(number), "Could not open email")


def _screen(args: dict) -> Words | None:
    """By its action: back, close, a tab by the name it was given, an app by its
    name. The app a back or a close acts on is the one on the screen, which the
    request does not name."""
    action = args.get("action")
    action = action.strip().lower() if isinstance(action, str) else None
    if action == "back":
        return Words("Going back…", "Went back to the list", "Could not go back")
    if action == "close":
        return Words("Closing the app…", "Closed the app", "Could not close the app")
    if action == "tab":
        tab = _shown(args.get("tab"))
        if tab is not None:
            return _named("Switching to", "Switched to", tab, "Could not switch to")
    if action == "open":
        app = _shown(args.get("app"))
        if app is not None:
            return _named("Opening", "Opened", app, "Could not open")
    return None


def _open_space(args: dict) -> Words | None:
    """By the name it was given; the list of the spaces with none."""
    name = _shown(args.get("name"))
    if name is None:
        return None
    return _named("Opening", "Opened", name, "Could not open")


def _draft_email(args: dict) -> Words | None:
    subject = _quoted(args.get("subject"))
    if subject is None:
        return None
    return _named(
        "Writing the draft", "Wrote the draft", subject, "Could not write the draft"
    )


def _search_files(args: dict) -> Words | None:
    query = _shown(args.get("query"))
    if query is None:
        return None
    return _named(
        "Searching your files:",
        "Searched your files:",
        query,
        "Could not search your files:",
    )


def _find_people(args: dict) -> Words | None:
    query = _shown(args.get("query"))
    if query is None:
        return None
    return Words(
        f"Looking for {query} in People…",
        f"Looked for {query} in People",
        f"Could not look for {query} in People",
    )


def _add_person(args: dict) -> Words | None:
    name = _shown(args.get("name"))
    if name is None:
        return None
    return Words(
        f"Adding {name} to People…",
        f"Added {name} to People",
        f"Could not add {name} to People",
    )


def _make_picture(args: dict) -> Words | None:
    """A picture is started from its description. A request with none is the stand-in
    while pictures are switched off (its request is recorded with no arguments): it
    starts nothing, and is said as any work."""
    return None if _plain(args.get("description")) is not None else UNKNOWN


# The tools whose arguments can name what they work on, or tell a stand-in apart; the
# others keep `WORDS`.
_FROM_ARGUMENTS: dict[str, Callable[[dict], Words | None]] = {
    "web_search": _web_search,
    "web_fetch": _web_fetch,
    "day": _day_of,
    "find": _find,
    "list_events": _list_events,
    "find_event": _find_event,
    "add_event": _add_event,
    "create_calendar_event": _create_calendar_event,
    "list_reminders": _list_reminders,
    "add_reminder": _add_reminder,
    "add_reminder_from_now": _add_reminder,
    "find_emails": _find_emails,
    "read_email": _read_email,
    "screen": _screen,
    "open_space": _open_space,
    "draft_email": _draft_email,
    "search_knowledge": _search_files,
    "deep_search": _search_files,
    "find_people": _find_people,
    "add_person": _add_person,
    "make_picture": _make_picture,
}


def words(name: str, args: object) -> Words:
    """What the screen says of a request for the tool `name` with `args`: named from
    its arguments where they name something, else the tool's plain words."""
    shaped = _FROM_ARGUMENTS.get(name)
    named = shaped(args) if shaped is not None and isinstance(args, dict) else None
    return named or WORDS.get(name, UNKNOWN)


def label(name: str, args: object) -> str:
    """The sentence while the request runs: "Searching the web: tide times…"."""
    return words(name, args).doing


def naming(name: str, what: str | None) -> str | None:
    """The sentence while the model writes a request for the tool `name` of its menu,
    of whose arguments only `what` is known, if the tool has one: "Checking your
    calendar…". None for a change, which may ask first; for one with a long text to
    write, that it is being written (`_WRITES_LONG`)."""
    if name in menu.CHANGES:
        return _WRITES_LONG.get(name)
    return label(name, {"what": what})


def line(name: str, args: object, ok: bool) -> str:
    """The line the request leaves once it ended, done (`ok`) or not: "Searched the
    web: tide times", "Could not search the web: tide times"."""
    said = words(name, args)
    return said.done if ok else said.failed


def step(name: str, args: object, ok: bool) -> dict:
    """One step of a turn as the screen keeps it: ``{"name", "line", "ok"}``."""
    return {"name": name, "line": line(name, args, ok), "ok": ok}


def steps(entries: Sequence[record.Entry]) -> dict[str, list[dict]]:
    """The steps of each turn of a chat whose record is `entries`, by turn id, in the
    order their results were recorded: each request with a result, as its stream's
    ``tool_result`` said it (`step`, `ok` when the result is no error). A request asked
    about first is the question's (its receipt says what became of it), a change made
    without a question has a receipt too unless it failed, and one the app does by itself
    (``needless``), a web request that came back unsent (``unsent``) and one whose result
    was written for it after the chat moved on were never shown as a step: none of them
    is one."""
    asked = {
        request["id"]: request
        for entry in entries
        if entry.kind == "assistant"
        for request in entry.payload["requests"]
    }
    questions, at_once = (
        {
            entry.payload["data"]["request_id"]
            for entry in entries
            if entry.kind == "note" and entry.payload["what"] == what
        }
        for what in ("approval_requested", changes.AT_ONCE)
    )
    found: dict[str, list[dict]] = {}
    for entry in entries:
        if entry.kind != "tool" or entry.turn_id is None:
            continue
        result = entry.payload
        failed = result["is_error"] and result["result"] != between_turns.UNCERTAIN
        if (
            result["request_id"] in questions
            or (result["request_id"] in at_once and not failed)
            or result["result"] == between_turns.NOT_RUN_MOVED_ON
        ):
            continue
        request = asked.get(result["request_id"], {})
        if request.get("needless") or request.get("unsent"):
            continue
        found.setdefault(entry.turn_id, []).append(
            step(result["tool_name"], request.get("arguments"), not result["is_error"])
        )
    return found
