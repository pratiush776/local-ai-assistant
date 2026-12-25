"""What the model can ask for: thirteen entries, named and worded as a person would ask,
the same in every chat whatever is connected or allowed, so what the model server read
of them stays good.

What the app does is an operation (`tools.registry`). Each entry has one function that
turns a request into an operation and its arguments (`Ask.into`), once, when the request
is received (`registry.settle`): which event is meant (`tools.which`), whose address a
name stands for, whether a person is new. From there on the operation is checked, asked
about, run and recorded as if the model had named it. A request that can not become one
raises `Failure`: the reason in plain words, for the model to act on; nothing ran.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta

from assistant import apps, clock, knowledge_view, mail_view, volatile
from assistant.agent import snapshot
from assistant.app_view import Unreachable, plain, short
from assistant.people import store as people
from assistant.tools import edits, pictures, screen, spaces, store, when, which
from assistant.tools.tool import Failure, Needless

# ---------- what is not there now ----------

MAIL_CLOSED = screen.NOT_CONNECTED
PRIVATE_NOTES = (
    "Not done: this is a private chat, so their notes and people are closed here."
)
PRIVATE_PEOPLE = (
    "Not done: this is a private chat, so nobody is saved or changed in People from it."
)
PRIVATE_SCREEN = (
    "Not done: this is a private chat, so no app opens on the screen from it."
)
PRIVATE_PICTURES = "Not done: pictures can not be made in this private chat."
NO_PICTURES = "Not done: pictures can not be made on this Mac."
NOT_THERE = "Not done: that is not available here."
_CLOSED = {
    "search_knowledge": PRIVATE_NOTES,
    "deep_search": PRIVATE_NOTES,
    "find_people": PRIVATE_NOTES,
    "open_space": PRIVATE_NOTES,
    "add_person": PRIVATE_PEOPLE,
    "update_person": PRIVATE_PEOPLE,
    "delete_person": PRIVATE_PEOPLE,
    "screen": PRIVATE_SCREEN,
    "make_picture": PRIVATE_PICTURES,
    "edit_picture": PRIVATE_PICTURES,
}
_MAIL = frozenset({"find_emails", "read_email", "mark_emails"})


def _there(name: str) -> str:
    """The operation `name`, when it is there now; else a `Failure` that says in one
    sentence what is closed or missing, before anything is looked up for it."""
    from assistant.tools import registry  # it holds every tool: not at import

    if registry.get(name) is not None:
        return name
    if name in _MAIL:
        raise Failure(MAIL_CLOSED)
    if volatile.current.get() is not None:
        raise Failure(_CLOSED.get(name, NOT_THERE))
    raise Failure(NO_PICTURES if name == pictures.NAME else NOT_THERE)


# ---------- reading a request ----------


def _text(args: dict, key: str) -> str | None:
    """The text given under `key`, its ends cut; None when it is not given or empty."""
    value = args.get(key)
    if value is None or not str(value).strip():
        return None
    return str(value).strip()


def _taken(args: dict, **names: str) -> dict:
    """The arguments given of `names` (the entry's name: the operation's), an empty text
    left out."""
    return {
        name: args[key]
        for key, name in names.items()
        if args.get(key) is not None and str(args[key]).strip()
    }


def _days(args: dict, **names: str) -> dict:
    """`_taken`, for days: each as the operations take one, 'YYYY-MM-DD'. `Failure` for
    a date that is not the weekday given with it."""
    return {
        name: when.day(given).isoformat()
        for name, given in _taken(args, **names).items()
    }


# An hour that may be the morning's or the evening's: '9:30', but not '12:30' or '21:30'.
_EITHER_HALF = re.compile(r"(0?[1-9]|1[01])(:\d\d)?")
AM_OR_PM = "Nothing done: {given!r} may be morning or evening. Say it like '10 PM'."


def _time(args: dict) -> dict:
    """`_taken`, for the time of day: as the operations take one, 'HH:MM'. The model
    writes it as people say it: on the 24-hour clock it mixed up the hour said and the
    hour written, "ten" as 22:10. `Failure` for one it left open."""
    said = _taken(args, time="time")
    if not said:
        return {}
    given = str(said["time"]).strip()
    if _EITHER_HALF.fullmatch(given):
        raise Failure(AM_OR_PM.format(given=given))
    return {"time": when.time_of_day(given)}


# ---------- into an operation, by entry ----------


def _day(args: dict, waiting: dict | None) -> tuple[str, dict]:
    return _there("day"), _days(args, date="date", until="until")


WHAT = "what is one of events, reminders, emails, drafts, people or notes."
# Other words for the same, which the model may use.
_SAME = {
    **dict.fromkeys(("event", "calendar", "appointments"), "events"),
    **dict.fromkeys(("reminder", "tasks"), "reminders"),
    **dict.fromkeys(("email", "mail"), "emails"),
    "draft": "drafts",
    **dict.fromkeys(("person", "contacts"), "people"),
    **dict.fromkeys(("note", "files", "file", "documents", "memories"), "notes"),
}
ONLY_MAIL = ("unread", "starred", "promotions")
NO_WORDS = "Nothing looked for: give one or two words to look for in their notes."


def _find(args: dict, waiting: dict | None) -> tuple[str, dict]:
    what, words = str(args.get("what")).strip().lower(), _text(args, "words")
    what = _SAME.get(what, what)
    if what == "events":
        words = words or _text(args, "who")
        if words is not None:
            return _there("find_event"), {"title": words}
        last = clock.local_now().date() + timedelta(days=6)
        return _there("day"), {"date": clock.today(), "until": last.isoformat()}
    if what == "reminders":
        done = {"done": True} if args.get("only") == "done" else {}
        return _there("list_reminders"), {**done, **_taken(args, words="words")}
    if what == "emails":
        found = _taken(args, words="words", who="sender", days="newer_than_days")
        only = {"which": args["only"]} if args.get("only") in ONLY_MAIL else {}
        return _there("find_emails"), {**found, **only}
    if what == "drafts":
        return _there("list_drafts"), {}
    if what == "people":
        query = words or _text(args, "who")
        return _there("find_people"), {} if query is None else {"query": query}
    if what == "notes":
        name = _there("deep_search" if args.get("deep") is True else "search_knowledge")
        # Asked to look and not for what: for what they just said.
        words = words or snapshot.said_last()
        if words is None:
            raise Failure(NO_WORDS)
        return name, {"query": words}
    raise Failure(f"Nothing looked for: {WHAT}")


NOTHING_CALLED = (
    'Nothing opened: there is no app, tab or Space called "{said}" here, and no event or '
    "reminder ahead. The apps: {apps}. An item of a list opens by its kind and number, "
    "like 'email 2', an event or a reminder also by its kind and words, like 'event "
    "dentist'."
)
# What an item is called before its number, by its kind: "email 2".
_ITEMS = {
    "email": mail_view.KIND,
    "mail": mail_view.KIND,
    "draft": which.DRAFT,
    **dict.fromkeys(("event", "calendar", "appointment"), which.EVENT),
    "reminder": which.REMINDER,
    "space": knowledge_view.SPACE,
}


def _item(said: str) -> tuple[int | None, str | None]:
    """The number of an item `said` is, and the kind it names: "2", "email 2"."""
    kind = next((_ITEMS[word] for word in said.split() if word in _ITEMS), None)
    rest = " ".join(word for word in said.split() if word not in _ITEMS)
    return which.numbered(rest), kind


def _open(args: dict, waiting: dict | None) -> tuple[str, dict]:
    """An item by its number, of the list the model has in view
    (`snapshot.numbered_list`), else an event or a reminder by the number a search gave
    it (`which.shown_id`); an app before a tab of the app that is open, that before a
    Space, and that before an event or a reminder by its words (`which.to_open`)."""
    _there("screen")
    said = " ".join(str(args.get("what")).split())
    move = said.lower()
    if move in ("back", "close"):
        return "screen", {"action": move}
    n, kind = _item(move)
    if n is not None:
        listed = snapshot.numbered_list(kind)
        row = snapshot.resolve(listed, n, kind)
        if row is None and kind in which.DATED and which.shown_id(n, kind):
            return "screen", {"action": "open", "kind": kind, "id": str(n)}
        words = apps.APPS[listed.app].of(listed.what) if listed is not None else None
        if kind == mail_view.KIND or (words and words.open_tool == mail_view.OPEN_TOOL):
            return _there("read_email"), {"number": n, **_taken(args, words="find")}
        of = {} if kind is None else {"kind": kind}
        return "screen", {"action": "open", "number": n, **of}
    seen = snapshot.seen()
    app = seen.app if seen is not None else None
    if screen.app_named(said) is not None:
        return "screen", {"action": "open", "app": said}
    if app is not None and screen.tab_named(app, said):
        return "screen", {"action": "tab", "tab": said}
    try:
        if spaces.names_one(said):
            return _there("open_space"), {"name": said}
    except Unreachable:
        raise Failure(spaces.NOT_READ) from None
    if (meant := which.to_open(said, kind)) is not None:
        return "screen", {"action": "open", "kind": meant[0], "id": meant[1]}
    raise Failure(NOTHING_CALLED.format(said=plain(said), apps=screen.app_titles()))


_AND = re.compile(r"\s*(?:,|;|\band\b|&)\s*")


def _closed_people() -> bool:
    """Whether nobody may be looked up: a private chat without their Knowledge."""
    privacy = volatile.current.get()
    return privacy is not None and not privacy.knowledge


def _addresses(said: str) -> str:
    """The people of an invitation as addresses, each name looked up."""
    names = [each for each in _AND.split(said) if each]
    return ", ".join(which.address(each, closed=_closed_people()) for each in names)


def _add_event(args: dict, waiting: dict | None) -> tuple[str, dict]:
    event = _taken(args, title="title", minutes="duration_min")
    event |= _time(args) | _days(args, date="date")
    invite = args.get("invite")
    if isinstance(invite, list):
        invite = ", ".join(map(str, invite))
    if invite is None or not str(invite).strip():
        return _there("add_event"), event
    _there("create_calendar_event")
    return "create_calendar_event", {**event, "participants": _addresses(str(invite))}


NEVER_ADDED = "Nothing changed: that {kind} was only asked about, it was not added."


# A change of a row by its number asks for what the thing that stands there has no place
# for. Not sampled.
NO_LENGTH = (
    "Nothing changed: number {n} is a reminder, and a reminder has no length, so ask "
    "again without minutes."
)
NOT_FOR_EVENT = (
    "Nothing changed: number {n} is an event, and an event {why}, so ask again with only "
    "a new title, day or time, or to cancel it."
)


def _not_for_event(args: dict) -> str | None:
    """Why the change of a reminder that `args` asks for can not be made to an event."""
    if args.get("done") is True:
        return "is not ticked off"
    if args.get("time") is not None and _text(args, "time") is None:
        return "always has a time"
    return None


def _change_event(args: dict, waiting: dict | None) -> tuple[str, dict]:
    """The number of a row that is a reminder changes that reminder."""
    reminder = which.of_other_kind(args["event"], which.EVENT)
    if reminder is not None:
        if args.get("cancel") is True:
            return _there("delete_reminder"), reminder
        if _text(args, "minutes") is not None:
            n = which.numbered(args["event"], which.EVENT)
            raise Failure(NO_LENGTH.format(n=n))
        new = _taken(args, title="text") | _time(args) | _days(args, date="date")
        return _there("update_reminder"), {**reminder, **new}
    named = which.named(args["event"], which.EVENT, waiting)
    if args.get("cancel") is True:
        if not named:
            raise Failure(NEVER_ADDED.format(kind="event"))
        return _there("delete_event"), named
    new = _taken(args, title="title", minutes="duration_min")
    new |= _time(args) | _days(args, date="date")
    return _there("update_event"), {**named, **new}


def _next(time: str | None) -> str:
    """Today, 'YYYY-MM-DD', or tomorrow when `time` has already passed today. A time
    that can not be read is today's, for the operation's own check to refuse."""
    now = clock.local_now()
    try:
        passed = time is not None and when.time_of_day(time) <= f"{now:%H:%M}"
    except Failure:
        passed = False
    return (now.date() + timedelta(days=passed)).isoformat()


def _add_reminder(args: dict, waiting: dict | None) -> tuple[str, dict]:
    """Without a day, today, or tomorrow for a time that has passed today."""
    said = _taken(args, text="text", note="note")
    if args.get("in_minutes") is not None:
        _there("add_reminder_from_now")
        return "add_reminder_from_now", {**said, "minutes": args["in_minutes"]}
    said |= _time(args) | _days(args, date="date")
    if "date" not in said:
        said["date"] = _next(said.get("time"))
    return _there("add_reminder"), said


def _change_reminder(args: dict, waiting: dict | None) -> tuple[str, dict]:
    """The number of a row that is an event changes that event."""
    event = which.of_other_kind(args["reminder"], which.REMINDER)
    if event is not None:
        if args.get("delete") is True:
            return _there("delete_event"), event
        if (why := _not_for_event(args)) is not None:
            n = which.numbered(args["reminder"], which.REMINDER)
            raise Failure(NOT_FOR_EVENT.format(n=n, why=why))
        new = _taken(args, text="title") | _time(args) | _days(args, date="date")
        return _there("update_event"), {**event, **new}
    named = which.named(args["reminder"], which.REMINDER, waiting)
    if args.get("delete") is True:
        if not named:
            raise Failure(NEVER_ADDED.format(kind="reminder"))
        return _there("delete_reminder"), named
    new = _taken(args, text="text") | _days(args, date="date")
    if args.get("time") is not None:
        new |= _time(args) or {"time": ""}  # an empty one removes it
    if args.get("done") is not None:
        new["done"] = args["done"]
    return _there("update_reminder"), {**named, **new}


NO_TEXT = "Nothing written: the text is missing."
NO_SUBJECT = "Nothing written: the subject is missing."
NO_RECIPIENT = "Nothing written: say who it is to, by name or address."
WHICH_DRAFT = "Nothing changed: say which draft, by its number."
NO_SUCH_EMAIL = "Nothing written: that email is no longer there."
MARKED_MOST = 10  # emails changed at once, at most (`mcp.shapers.gmail`)


def _open_ref(kind: str) -> str | None:
    """The id of the item of `kind` open on the screen, or None."""
    seen = snapshot.seen()
    opened = seen.open if seen is not None else None
    return opened.id if opened is not None and opened.kind == kind else None


def _answered(said: str) -> mail_view.Answered:
    """The email a reply answers: the one of that number in the list of emails in view,
    else the one open on the screen; its conversation, who sent it and its subject."""
    _there("read_email")
    n, _ = _item(said.lower())
    listed = None if n is None else snapshot.numbered_list(mail_view.KIND)
    ref = None if n is None else snapshot.resolve(listed, n, mail_view.KIND)
    id = ref.id if ref is not None else _open_ref(mail_view.KIND)
    if id is None:
        if n is None:
            raise Failure("Nothing written: say which email, by its number.")
        id = snapshot.number(n, mail_view.KIND).id
    found = mail_view.answered(id)
    if found is None:
        raise Failure(NO_SUCH_EMAIL)
    return found


def _write_email(args: dict, waiting: dict | None) -> tuple[str, dict]:
    """A new draft, a reply, or a change of a draft: of the one on its question while it
    waits, when neither a draft, a recipient nor an email to answer is named."""
    draft, to, answers = (_text(args, key) for key in ("draft", "to", "reply_to"))
    mail = _taken(args, subject="subject", body="body")
    corrects = which.DRAFT_CHANGE.waits(waiting)
    if args.get("discard") is True:
        if draft is None and (opened := _open_ref(which.DRAFT)) is None:
            raise Failure(NEVER_ADDED.format(kind="draft") if corrects else WHICH_DRAFT)
        named = (
            which.named(draft, which.DRAFT, None)
            if draft is not None
            else {"draft_id": opened.rpartition("-")[2]}
        )
        return _there("delete_draft"), named
    if to is not None:
        to = which.address(to, closed=_closed_people())
    recipient = {"to": to} if to is not None else {}
    if draft is not None:
        named = which.named(draft, which.DRAFT, waiting)
        return _there("update_draft"), {**named, **recipient, **mail}
    if corrects and to is None and answers is None and mail:
        return _there("update_draft"), mail
    if "body" not in mail:
        raise Failure(NO_TEXT)
    if answers is not None:
        email = _answered(answers)
        to = to or email.sender
        mail.setdefault("subject", email.subject)
        mail["reply_to"] = email.id
    if to is None:
        raise Failure(NO_RECIPIENT)
    if "subject" not in mail:
        raise Failure(NO_SUBJECT)
    return _there("draft_email"), {"to": to, **mail}


def _mark_emails(args: dict, waiting: dict | None) -> tuple[str, dict]:
    """Those described are the newest one, or with `all` as many as a card shows. With
    nothing said about them, all are those of the inbox, and of the stars all starred."""
    _there("mark_emails")
    said = _taken(
        args,
        numbers="numbers",
        who="sender",
        words="words",
        days="newer_than_days",
        only="which",
    )
    if args.get("all") is True and "numbers" not in said:
        if not said:
            said["which"] = "starred" if args["action"] == "unstar" else "all"
        said["count"] = MARKED_MOST
    return "mark_emails", _taken(args, action="action", label="label") | said


# ---------- a person, and one thing saved about them ----------

EVERYTHING = "everything"
NOBODY = 'Nothing changed: nobody called "{name}" is saved.'
WRITTEN_DOWN = (
    "Nothing to do here: that is the person you are talking with. What they tell you "
    "about themselves the app writes down, and what they want forgotten it takes out, "
    "both right after your answer. Just say in a few words that you will."
)
PEOPLE = (
    'Nothing changed: {n} people fit "{name}": {found}. Ask again with the whole name '
    "if their words say which one. Otherwise ask them."
)
NOTHING_SAVED = "Nothing changed: there is nothing saved about {name} but the name."
NOT_SAVED = 'Nothing changed: nothing saved about {name} fits "{said}". Saved: {found}'
SEVERAL_SAVED = (
    'Nothing changed: {n} things saved about {name} fit "{said}". {found} If their '
    "words already say which one, ask again with more of its words. Otherwise ask them."
)
MOST = 12  # how much of what is saved about somebody a refusal lists
_KIND = frozenset(["note", "number", "phone", "email", "address", "link", "relation"])


def _person(name: str) -> dict | None:
    """The one saved person called `name`, by name, label or address; None for nobody.
    Several are a `Failure`. A part of a longer word is nobody's name here."""
    store.ensure_ready()  # read before the checks that make the tables
    found = people.cards(name)
    if not people.looks_like_handle(name):
        found = which.closest(name, found)
    if len(found) <= 1:
        return found[0] if found else None
    called = []
    for card in found[: which.MOST]:
        labels = [each["text"] for each in card["names"] if each["kind"] == "label"]
        who = f" ({', '.join(labels)})" if labels else ""
        called.append(f"{card['display_name']}{who}")
    raise Failure(PEOPLE.format(n=len(found), name=name, found="; ".join(called)))


def _saved(card: dict) -> list[tuple[str, which.Thing]]:
    """What is saved about a person that can be taken out one at a time: the argument
    that takes it out, and the thing by its id."""
    found = []
    for each in reversed(card["notes"]):
        thing = which.Thing(
            f"note-{each['id']}", f"note {each['text']}", shown=short(each["text"])
        )
        found.append(("remove_note_id", thing))
    for each in card["handles"]:
        digits = re.sub(r"\D", "", each["original"])
        kind = "email address" if "@" in each["original"] else "phone number"
        thing = which.Thing(
            f"handle-{each['id']}",
            f"{kind} {each['original']}",
            digits,
            shown=each["original"],
        )
        found.append(("remove_handle_id", thing))
    for each in card["relations"]:
        said = f"{each['to_name']} is {each['from_name']}'s {each['label']}"
        thing = which.Thing(f"relation-{each['id']}", f"link {said}", shown=said)
        found.append(("remove_relation_id", thing))
    return found


def _forget(card: dict, said: str) -> dict:
    """The argument that takes out the one thing saved about the person that `said`
    means, chosen as `which` chooses; several or none is a `Failure`."""
    name, saved = card["display_name"], _saved(card)
    if not saved:
        raise Failure(NOTHING_SAVED.format(name=name))
    # a number is compared by its digits, written out or only described ("the number
    # ending in 12")
    digits = re.sub(r"\D", "", said)
    a_number = people.looks_like_handle(said) or re.search(r"\b(number|phone)\b", said)
    things = [thing for _, thing in saved]
    if len(digits) > 1 and a_number and "@" not in said:
        found = [t for t in things if t.id.startswith("handle") and digits in t.more]
    else:
        found, _ = which.fitting(said, things, _KIND)
    if len(found) == 1:
        [(argument, thing)] = [each for each in saved if each[1] == found[0]]
        return {argument: int(thing.id.rpartition("-")[2])}
    listed = which.listed(found[: which.MOST] or things[:MOST])
    if found:
        raise Failure(
            SEVERAL_SAVED.format(n=len(found), name=name, said=said, found=listed)
        )
    raise Failure(NOT_SAVED.format(name=name, said=said, found=listed))


def _not_them(name: str) -> None:
    """Raises `Needless` when the request is about the person themselves, in a chat of a
    personal app. The app takes the notes there, and a card that would save them among
    the people they know is never right."""
    from assistant import meeting  # it reads chats with what holds this menu

    chat = snapshot.current_chat()
    if chat is not None and meeting.is_them(name, chat[0], db_path=chat[1]):
        raise Needless(WRITTEN_DOWN)


def _save_person(args: dict, waiting: dict | None) -> tuple[str, dict]:
    _there("update_person")
    name = _text(args, "person")
    if name is None:
        raise Failure("Nothing saved: a person needs a name.")
    card, forget = _person(name), _text(args, "forget")
    if card is None:
        _not_them(name)
    details = _taken(args, relation="label", note="note")
    if card is None:
        if forget is not None or _text(args, "new_name") is not None:
            raise Failure(NOBODY.format(name=name))
        return "add_person", {
            "name": name,
            **details,
            **_taken(args, address="address"),
        }
    if forget is not None and forget.lower().strip(" .'\"") == EVERYTHING:
        return "delete_person", {"person_id": card["id"]}
    details |= _taken(args, address="handle", new_name="new_name")
    if forget is not None:
        details |= _forget(card, forget)
    return "update_person", {"person_id": card["id"], **details}


# ---------- the web, sums and pictures ----------


# A page named the way people say it, "example.com/jobs": the name of a site, and
# whatever follows it.
_SITE = re.compile(r"(?:[\w-]+\.)+[a-z]{2,}(?=[:/?#]|$)", re.IGNORECASE)


def _web(args: dict, waiting: dict | None) -> tuple[str, dict]:
    page, search = _text(args, "page"), _text(args, "search")
    if page is not None:
        about = {"query": search} if search is not None else {}
        url = f"https://{page}" if _SITE.match(page) else page
        return _there("web_fetch"), {"url": url, **about}
    if search is None:
        raise Failure("Nothing looked up: say what to search for, or which page.")
    return _there("web_search"), {"query": search}


def _work_out(args: dict, waiting: dict | None) -> tuple[str, dict]:
    if (sum_ := _text(args, "sum")) is not None:
        return _there("calculate"), {"expression": sum_}
    given = _days(args, start="start", end="end")
    days = {"start": clock.today(), **given}
    if "end" in days:
        return _there("days_between"), days
    if given or args.get("days") is not None:  # a day alone: which weekday it is
        return _there("shift_date"), {**days, "days": args.get("days") or 0}
    raise Failure("Nothing worked out: give a sum, or the days to count.")


def _picture(args: dict, waiting: dict | None) -> tuple[str, dict]:
    from assistant.tools import registry  # it holds every tool: not at import

    drawing = registry.get(pictures.NAME)
    if args.get("change") is True:
        if registry.get(edits.NAME) is not None:
            return edits.NAME, {"instruction": args["description"]}
        if drawing is not None and drawing.asks:  # they are on, without an editor
            raise Failure(edits.UNAVAILABLE)
    # switched off, its stand-in answers with the way to switch them on
    return _there(pictures.NAME), {"description": args["description"]}


# ---------- the entries ----------

_DAY = "'YYYY-MM-DD (Weekday)'"
_TIME = "with AM or PM: '7:30 AM', '10 PM'"
_ONLY = "Only these. Promotions are adverts and newsletters."


@dataclass(frozen=True)
class Ask:
    """One entry of the menu: what the model reads of it, and `into`, which makes its
    arguments, and the question waiting in the chat that they may correct, an operation
    and its arguments, or raises `Failure`."""

    name: str
    description: str
    parameters: dict = field(repr=False)
    into: Callable[[dict, dict | None], tuple[str, dict]] = field(repr=False)

    def entry(self) -> dict:
        """The entry as the model reads it."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def _ask(
    name: str,
    description: str,
    into: Callable[[dict, dict | None], tuple[str, dict]],
    /,
    **fields: tuple,
) -> Ask:
    """An entry whose `fields` are each its kind ("string*": required), its words, and,
    when there is one, the values it may take or the kind of a list's items."""
    properties, required = {}, []
    for key, (kind, words, *more) in fields.items():
        if kind.endswith("*"):
            required.append(key)
        given = {"type": kind.rstrip("*"), "description": words}
        if more and given["type"] == "array":
            given["items"] = {"type": more[0]}
        elif more:
            given["enum"] = more[0]
        properties[key] = given
    schema = {"type": "object", "properties": properties, "required": required}
    return Ask(name, description, schema, into)


ASKS: tuple[Ask, ...] = (
    _ask(
        "day",
        "See what is on their day, or on several days: events, reminders, the plan and the free time. For what they have, whether they are free, and what fits now. Also for what time it is.",
        _day,
        date=("string", f"The day, {_DAY}. Today when left out."),
        until=("string", "The last day, when they ask about several."),
    ),
    _ask(
        "find",
        "Find something of theirs: events, reminders, emails, drafts, people they know, or notes (their documents and what they told you in earlier talks).",
        _find,
        what=(
            "string*",
            "What to look through.",
            ["events", "reminders", "emails", "drafts", "people", "notes"],
        ),
        words=("string", "One or two words it is about. Leave out to list them all."),
        who=("string", "For emails: who sent them, a person or a company."),
        days=("integer", "For emails: only from the last N days."),
        only=("string", _ONLY, [*ONLY_MAIL, "done"]),
        deep=(
            "boolean",
            "For notes: true to read every file through. Slow, only when the first look found nothing and they want it.",
        ),
    ),
    _ask(
        "open",
        "Open something on their screen: an app, or an item of a list you can see, which you can then read. Or go back, or close it.",
        _open,
        what=(
            "string*",
            "One of: calendar, reminders, mail, clock, knowledge, back, close. Or an item of a list by its kind and number, like 'email 2' or 'reminder 1'.",
        ),
        words=("string", "For a long email: words to look for in it."),
    ),
    _ask(
        "add_event",
        "Put something in their calendar.",
        _add_event,
        title=("string*", "A short title."),
        date=("string*", _DAY),
        time=("string", f"Start, {_TIME}."),
        minutes=("integer", "How long. 60 when left out."),
        invite=(
            "string",
            "Names or addresses of people to invite, only if they ask for that.",
        ),
    ),
    _ask(
        "change_event",
        "Move, change or cancel an event. No need to look it up first: say which one, the app finds it.",
        _change_event,
        event=("string*", "Words of its title, or its number on the screen."),
        title=("string", "New title."),
        date=("string", f"New day, {_DAY}."),
        time=("string", f"New start, {_TIME}."),
        minutes=("integer", "New length."),
        cancel=("boolean", "true to cancel it."),
    ),
    _ask(
        "add_reminder",
        "Remind them of something, or check in on them, at a time.",
        _add_reminder,
        text=("string*", "What to be reminded of, without the time."),
        date=("string", _DAY),
        time=("string", f"The time, {_TIME}. Leave it out when they gave no time."),
        in_minutes=("integer", "Instead of date and time: this many minutes from now."),
        note=("string", "More details, if they gave any."),
    ),
    _ask(
        "change_reminder",
        "Move or change a reminder, tick it off, or delete it. No need to look it up first: say which one, the app finds it.",
        _change_reminder,
        reminder=("string*", "Words of its text, or its number on the screen."),
        text=("string", "New text."),
        date=("string", f"New day, {_DAY}."),
        time=("string", f"New time, {_TIME}."),
        done=("boolean", "true when they have done it."),
        delete=("boolean", "true to delete it."),
    ),
    _ask(
        "write_email",
        "Write an email, a reply, or a new version of a draft. It is saved as a draft: they read it and send it themselves. A name is enough: the app finds the address.",
        _write_email,
        to=("string", "The person's name or address."),
        subject=("string", "Subject line."),
        body=("string", "The whole text."),
        reply_to=("string", "For a reply: the email's number on the screen."),
        draft=("string", "To change a draft: its number."),
        discard=("boolean", "true to throw that draft away."),
    ),
    _ask(
        "mark_emails",
        "Archive, star, label or mark emails as read. No need to look them up first: say which ones, the app finds them.",
        _mark_emails,
        action=(
            "string*",
            "What to do with them.",
            [
                "read",
                "unread",
                "star",
                "unstar",
                "archive",
                "inbox",
                "label",
                "unlabel",
            ],
        ),
        all=(
            "boolean*",
            "true for every email that fits, false for only the newest one.",
        ),
        numbers=(
            "array",
            "Their numbers on the screen. Or say which ones with the next fields.",
            "integer",
        ),
        who=("string", "Who sent them."),
        words=("string", "Words they contain."),
        days=("integer", "Only from the last N days."),
        only=("string", _ONLY, [*ONLY_MAIL]),
        label=("string", "The label's name."),
    ),
    _ask(
        "save_person",
        "Save a person they know, or change what is saved about them.",
        _save_person,
        person=("string*", "Their name, or what they call them."),
        note=("string", "Something to remember about them."),
        relation=(
            "string",
            "What this person is to the user, like sister, dentist or running buddy. Only if the user said it.",
        ),
        address=("string", "An email address or phone number."),
        new_name=("string", "A corrected name."),
        forget=(
            "string",
            "What to take out: words of one note, or a number. 'everything' removes the person.",
        ),
    ),
    _ask(
        "web",
        "Look something up on the web: news, prices, opening hours, how things work. Or read one page.",
        _web,
        search=("string", "What to search for."),
        page=("string", "Or the address of a page to read."),
    ),
    _ask(
        "work_out",
        "Do a calculation, or count days, exactly.",
        _work_out,
        sum=("string", "Like '40 / 0.8'."),
        start=("string", f"A day to count from, {_DAY}."),
        end=("string", "The day to count to."),
        days=("integer", "Or how many days to add (negative: before)."),
    ),
    _ask(
        "picture",
        "Draw a new picture, or change one from this chat.",
        _picture,
        description=(
            "string*",
            "What it shows, in a few full sentences; for a change, only what to change.",
        ),
        change=("boolean", "true to change the last picture."),
    ),
)
BY_NAME: dict[str, Ask] = {ask.name: ask for ask in ASKS}
# The entries that ask for something to be added or changed (`honesty.claims_a_write`
# reads them for a request that was refused).
CHANGES = frozenset(
    [
        "add_event",
        "change_event",
        "add_reminder",
        "change_reminder",
        "write_email",
        "mark_emails",
        "save_person",
        "picture",
    ]
)
