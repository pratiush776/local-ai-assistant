"""The context builder: from the thread record to the exact request for the model.

One function, `build`, decides what the model reads. It takes the entries of a thread
(`assistant.conversations.record`) plus the instructions, the tool menu and the
settings, and returns the request the gateway will send. It is a pure function: no
clock, no database, no environment, no randomness; when each message was written comes
in as its local time (`build`'s `times`), and the pictures a message carries are read
through the function it is handed for them (`build`'s `pictures`). The same inputs give
the same request, byte for byte.

The request is laid out from what changes least to what changes most, because the model
server can skip re-reading only what is identical to the previous request from the very
first character:

1. the instructions, a system message for each of their texts: what is the same in every
   chat, then what holds for this person and this chat;
2. the tool menu, passed through untouched as the `tools` field;
3. the latest summary, if the record has one, in front of the first message shown;
4. the entries after that summary, in the order they happened (a ``wrap_up`` note is
   the one note shown as a message of its own, `WRAP_UP_MESSAGE`);
5. the current turn, last.

Where the menu is printed relative to the system messages is the chat template's choice,
not ours. Nothing that belongs to one message is in either, so the server reads both once
for every chat, and a new summary changes only what follows them.

Four rules, each tested without a model (tests/test_context_builder.py):

**Rule 1: each request extends the previous one.** How an entry is shown depends on the
entry and on the ``summary`` and ``shortened`` notes recorded so far, and on nothing
else. So until the next such note, a request is the previous request plus messages for
the entries added since: what was read stays in view, across turns. The builder never
shortens or summarises anything on its own initiative; only a recorded note does. (The
exceptions: `Request.waiting_on`; the texts passed in `snapshots`, which are the
caller's to keep the same; and a result passed in `result_lines`, shown as its line,
which follows the work it started until that work has ended.)

**Rule 2: old results in short form, by note.** A tool result covered by a ``shortened``
note is shown as a stub: tool, arguments, size, and for a trusted result its first
characters (a stranger's text keeps none, see `_stub`); a change made after a yes in a
turn whose reply after it was shown is followed by its fact line (`FACT_LINE`). What was
on the screen up to there reads as one line (`Beside.short`). The full result stays in
the record. A result no note covers is shown as it is (up to the cap of rule 4). The
note is written when the room is needed, all at once, for turns that are over
(`plan_room`): the end of a turn shortens nothing.

**Rule 3: requests and results come in pairs.** Every tool request shown is followed by
its result, in the order the requests were made. A request with no result is followed
by a short stand-in that says so. A result whose request is not shown is not shown.

**Rule 4: the budget holds, and nothing is dropped to make it hold.** `build` returns
either a `Request` whose size is at most the window minus the answer reserve, or a
`DoesNotFit` that names what is needed. It never returns something too large and never
leaves an entry out to make room.

`plan_room` says the next thing to do once the conversation has grown past its
threshold, or a request does not fit: shorten up to an entry, or summarise the oldest
turns. Recording the note, and the model call a summary is, are not done here.
"""

import json
from bisect import bisect_right
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from math import ceil
from typing import TYPE_CHECKING, ClassVar

if TYPE_CHECKING:
    from datetime import datetime

    from ..conversations.record import Entry

# ---------- fixed wording ----------

SUMMARY_HEADING = (
    "Summary of the earlier part of this conversation "
    "(those turns are no longer shown):"
)

# The line in front of every message of the person: whether it was spoken, and the day it
# was written, on the first message shown and on each one of another day than the message
# shown before it. Without the hour: what stands in this line the model talks about. Told
# it, also only once in a chat, it brought up how late it was in four answers of ten in a
# talk before midnight. For the time it looks at the day (`tools.day`). Made from the
# entry alone (and its local time), so it never changes afterwards. Always in this one
# form, whatever the Mac's clock shows: the instructions describe it.
SPOKEN, TYPED = "spoken", "typed"
VOICE = "voice"  # the surface whose messages are all spoken

# A message's pictures (its ``image`` attachments) reach a model that sees them as the
# message's ``images``: the base64 of each, in order, which `build` is handed a way to
# read (`Pictures`, by attachment id). They are read before its text. A model that does
# not see them gets none, and the message's text is followed by this one line instead
# (the second when it carries several): an ``images`` key is never sent to it.
CANNOT_SEE = "[The user attached a picture here. You cannot see pictures.]"
CANNOT_SEE_SEVERAL = (
    "[The user attached {count} pictures here. You cannot see pictures.]"
)
# A picture whose file can not be read (`Pictures` raised LookupError) is left out of
# ``images``, and the message's text is followed by this line, once for each such
# picture: the chat goes on without it.
PICTURE_GONE = "[A picture the user attached here is no longer available.]"
Pictures = Callable[[str], str]

# Shown in place of a result that the record does not have. The wording is true both
# while the request can still be answered and after the conversation has moved on, so
# a stand-in does not have to be reworded when the next message arrives.
NOT_RUN_NEEDS_APPROVAL = (
    "[Not run: this request needs the user's approval, which has not been given.]"
)
NO_RESULT_RECORDED = (
    "[No result was recorded for this request: the turn stopped before it finished. "
    "It may not have run.]"
)

STUB_OPENING = "[Short form of an earlier result. "
# A change made after a yes in a turn that went on after it (`agent.engine._advance`):
# the ``fact_line`` note names its request and holds its fact line (``line``), written
# by code. Once its result is in short form, that line follows it on a line of its own.
FACT_LINE = "fact_line"
# What Splash's notepad says: how to take a turn of the first conversation
# (`assistant.meeting`), or what is still open that it brings up (`assistant.still_open`).
# The note of the turn holds it (``text``), and it ends the line in front of the turn's
# message.
NOTEPAD = "notepad"

# Mail's lines around a list and an open email as the model reads them: sampled
# wording, except `ROWS_TAIL`, which is not sampled. `assistant.mail_view` reads them,
# and the snapshot of what is on the screen (`agent.snapshot.render`) is read between
# them.
ROWS_HEAD = (
    "Mail is open on the screen. The user is looking at this list "
    "({count}, newest first):"
)
ROWS_TAIL = (
    "The user can see this list: if they asked you to read it out, say all of it from "
    "here; else do not. You have only "
    "these lines, not the emails' text: to read an email, open it by its number."
)
OPEN_EMAIL_HEAD = (
    "Email {n} is open on the screen. The user is reading it. Its full text:"
)
OPEN_EMAIL_TAIL = (
    "The user can see this email. Answer questions about it from this text."
)

# The note that puts results and screens in short form (``{"through": id}``): those up to
# that entry, from the next request on. The notes that end the turns of older chats
# (``cleared``) hold a ``through`` too, which changes nothing that is shown.
SHORTENED = "shortened"

# The one note that is shown to the model. The turn engine records it when a turn has
# used up its steps or its working room, and the model then reads this message at that
# place in the conversation, on that call and on every later one (it is record, like
# everything else shown). It goes in as a user message because every chat template
# renders a user message where it stands; a system message further down is dropped by
# some templates and moved to the top by others. The bracketed
# opening says it is not the user speaking.
WRAP_UP = "wrap_up"
WRAP_UP_ROLE = "user"
WRAP_UP_MESSAGE = (
    "[Note from the system, not from the user: this turn has no steps left. Answer "
    "now with what you already have, and say plainly what you could not find or do. "
    "Do not ask for any more tools.]"
)

# Why an entry that no note covers has no message of its own.
EMPTY_REPLY = "a reply with no text and no tool request"
RESULT_WITHOUT_REQUEST = "a result that no shown request is waiting for"

# What the estimate adds to the characters it counts, in tokens. Assumptions, not
# measurements: they apply only to the part of a request the model server has not
# counted yet (see `Sizes`), and the last one only before its first count.
MESSAGE_OVERHEAD = 8  # what a chat template spends around one message
REQUEST_OVERHEAD = 12  # ...and around one tool request
# A picture: the copy the model gets has at most 1,024 squares, a token each
# (`conversations.attachments.SQUARES`), and a few tokens stand around it.
PICTURE_TOKENS = 1_030
TEMPLATE_OVERHEAD = 200  # ...and once per request: its own preamble and tool-use text
DENSEST = 3  # a count may tighten the estimate's characters-per-token this many times
LEAST_BELIEVED = 0.5  # a count below this share of the plain estimate is not believed

STUB_ARGUMENT_CHARS = 160  # how much of a request's arguments a stub repeats
MIN_RESULT_CAP_CHARS = 1_000  # below this a fenced result would have no room left


@dataclass(frozen=True)
class Settings:
    """The budget and the estimate's assumptions. Sizes are in tokens.

    `window` is what the model server allocates for a conversation (`gateway.WINDOW`);
    it has no default so that it is never guessed. The other defaults are the ones
    chosen for a 20,480-token window.
    """

    window: int
    answer_reserve: int = 1_024  # kept free for the reply
    working_room: int = 6_000  # kept free for the current turn's requests and results
    result_cap: int = 1_500  # the most of one tool result the model is shown
    # room is made when the part before the next message is above the first and nobody
    # talks (`must_make_room_above` says when it can not wait); a summary brings it down
    # to the second
    make_room_above: int = 9_000
    make_room_down_to: int = 6_500
    whole_turns: int = 2  # the last turns, kept whole while the next has working room
    summary_allowance: int = 400  # size assumed for a summary that is not written yet
    stub_chars: int = 200  # how much of a shortened result's beginning its stub keeps
    chars_per_token: float = 3.5  # the estimate, where the server has not counted
    margin: float = 0.10  # added on top of every estimated (not counted) size

    def __post_init__(self) -> None:
        if min(self.window, self.answer_reserve, self.working_room) <= 0:
            raise ValueError("window, answer_reserve and working_room must be positive")
        if self.answer_reserve + self.working_room >= self.window:
            raise ValueError(
                "the window must be larger than the answer reserve plus the working "
                "room: nothing would be left for the conversation"
            )
        if not 0 < self.make_room_down_to < self.make_room_above:
            raise ValueError("make_room_down_to must be below make_room_above")
        if self.whole_turns < 1:
            raise ValueError("whole_turns must be at least 1")
        if self.chars_per_token <= 0:
            raise ValueError("chars_per_token must be positive")
        if min(self.margin, self.stub_chars, self.summary_allowance) < 0:
            raise ValueError(
                "margin, stub_chars and summary_allowance can not be negative"
            )
        if self.result_cap_chars < MIN_RESULT_CAP_CHARS:
            raise ValueError(
                f"result_cap is too small: it allows {self.result_cap_chars} "
                f"characters, and a shown result needs {MIN_RESULT_CAP_CHARS}"
            )

    @property
    def limit(self) -> int:
        """The most a request may take: the window minus the answer reserve."""
        return self.window - self.answer_reserve

    @property
    def must_make_room_above(self) -> int:
        """Above this the next turn would not have its working room."""
        return max(self.limit - self.working_room, self.make_room_above)

    @property
    def result_cap_chars(self) -> int:
        """The cap on one shown result, in characters. A fixed number, so a result is
        cut at the same place on every build."""
        return int(self.result_cap * self.chars_per_token)


@dataclass(frozen=True)
class Sizes:
    """How large the request is, by part, in tokens. The parts add up to `total`.

    Sizes are counted where they can be and estimated only where they must be:

    * An assistant entry records how many tokens the model server read for the request
      that produced it. While that request is still the beginning of this one (no note
      has changed anything in it since), its size is known: `measured`. Inside it, the
      split between the parts follows the estimate's proportions.
    * What comes after is new and is estimated: characters / `chars_per_token`, plus a
      few tokens per message and per tool request, and `PICTURE_TOKENS` per picture. If
      the server needed more tokens for the counted part than its characters /
      `chars_per_token` (dense text: another script, long numbers, markup), the rest is
      estimated at that denser rate. The rate is only ever tightened this way (at most
      threefold), never relaxed.
    * `margin` is `Settings.margin` of the estimated tokens, on top.

    A count describes the request it was taken from. It is used on the understanding
    that the instructions and the menu are the ones that request had. A count below half
    the plain estimate of the same text (its pictures left out: a small one is far below
    its estimate) can not be that, and is ignored; a smaller mismatch goes unnoticed
    until the next call is counted.
    """

    instructions: int
    tools: int
    summary: int
    earlier_turns: int
    current_turn: int
    margin: int
    limit: int  # what a request may be at most
    measured: int  # tokens of the total that the model server counted (0: none yet)

    @property
    def total(self) -> int:
        return self.before_current_turn + self.current_turn + self.margin

    @property
    def before_current_turn(self) -> int:
        return self.instructions + self.tools + self.summary + self.earlier_turns

    def before_next_message(self, *, running: bool) -> int:
        """The part before the next message: with a turn `running`, everything before
        that turn; between turns, the whole conversation."""
        return self.before_current_turn + (0 if running else self.current_turn)

    @property
    def room_left(self) -> int:
        """How much more the request could hold. Negative when it does not fit."""
        return self.limit - self.total


@dataclass(frozen=True)
class Beside:
    """What is put beside a message or a result (`build`'s `snapshots`): the `text` it
    reads as, the text it has in short form (`short`; the same once a ``shortened`` note
    covers it), and the tools whose text written by others `text` holds
    (`outside_text`, by the names their results have in the record)."""

    text: str
    short: str
    outside_text: tuple[str, ...] = ()


@dataclass(frozen=True)
class Request:
    """A request that fits. `messages` and `tools` are what goes to the gateway.

    `entry_ids` runs parallel to `messages`: the id of the entry each message shows
    (None for a system message, for a stand-in and for a summary with no message of
    the person's to stand in front of).

    `not_shown` lists, with the reason, every entry that no note covers and that still
    has no message: a reply with nothing in it, or a result whose request a summary
    covers. Notes themselves are not messages, except a ``wrap_up`` note (see
    `WRAP_UP_MESSAGE`), which is shown where it was recorded.

    `waiting_on` lists the requests of the newest reply that have no result yet. They
    are shown with a stand-in. A request that waits is not a settled base: when its
    result arrives, it replaces the stand-in, so the next request rewrites those last
    messages. Send a request to the model only when `waiting_on` is empty, and Rule 1
    holds from every request sent. (Once the conversation moves on, the record accepts
    no late result, so a stand-in further back never changes.)

    `outside_text` names the tools whose text written by others the request shows in
    full, whatever turn read it: results that are not trusted, and what stands beside a
    message or a result (`Beside`).

    The messages share the argument objects of the entries; treat them as read-only.
    """

    messages: list[dict]
    tools: list[dict] | None
    sizes: Sizes
    entry_ids: tuple[int | None, ...]
    waiting_on: tuple[str, ...] = ()
    not_shown: tuple[tuple[int, str], ...] = ()
    outside_text: tuple[str, ...] = ()
    fits: ClassVar[bool] = True


# What a `DoesNotFit` can ask for.
NEEDS_ROOM = "room"  # the turns before the current one have to make room (`plan_room`)
NEEDS_WORKING_ROOM = "working_room"  # the current turn has used up its working room
NEEDS_WINDOW = "window"  # the fixed parts alone are too large for this window


@dataclass(frozen=True)
class DoesNotFit:
    """The request would be larger than the window allows. Nothing was left out to
    make it fit; `needs` names the way out and `reason` says it in a sentence."""

    needs: str
    reason: str
    sizes: Sizes
    fits: ClassVar[bool] = False


@dataclass(frozen=True)
class Shorten:
    """Record a ``shortened`` note through the entry `through`."""

    through: int


@dataclass(frozen=True)
class SummaryPlan:
    """Which entries a new summary should cover.

    `through` is the id for the ``summary`` note: everything up to and including it is
    covered. It is always the last entry before a turn begins. `entries` are the
    entries the new summary takes in that no earlier summary covers, and
    `previous_summary` is the text of that earlier summary ("" if none): the new text
    has to carry both. `before` and `after` are the size of the part before the next
    message now and as expected afterwards; `reaches_target` is False when that does not
    bring it under `make_room_down_to`.
    """

    through: int
    entries: tuple["Entry", ...]
    previous_summary: str
    before: int
    after: int
    reaches_target: bool


# ---------- how one entry is shown ----------


def _written(
    payload: dict,
    at: "datetime | None",
    before: "datetime | None",
    notepad: str | None = None,
) -> str:
    """The line in front of a message of the person, written at the local time `at`, when
    the message shown before it was written `before` (None: it is the first)::

        [Monday, December 21, 2026, spoken]

    A message of the same day as the one before gives no day, nor does one whose time the
    record can not tell. What Splash's `notepad` says (`NOTEPAD`) follows as a sentence
    of its own."""
    spoken = payload.get("voice_input") is True or payload["surface"] == VOICE
    parts = [SPOKEN if spoken else TYPED]
    if at is not None and (before is None or before.date() != at.date()):
        parts.insert(0, f"{at:%A, %B} {at.day}, {at.year}")
    return f"[{', '.join(parts)}{f'. {notepad}' if notepad else ''}]"


def _pictures_of(payload: dict) -> list[dict]:
    """The pictures a message carries (its ``image`` attachments), in order."""
    return [a for a in payload.get("attachments", ()) if a["kind"] == "image"]


def _user_content(payload: dict, written: str, *, sees: bool, gone: int = 0) -> str:
    """A user message as the model reads it: the line that says when and how it was
    `written` (`_written`), its text, then, for a model that does not see its pictures,
    the line that says so (`CANNOT_SEE`), or, for one that does, a `PICTURE_GONE` line
    for each of the `gone` pictures that could not be read."""
    count = len(_pictures_of(payload))
    lines = [PICTURE_GONE] * gone
    if count and not sees:
        lines = [CANNOT_SEE if count == 1 else CANNOT_SEE_SEVERAL.format(count=count)]
    return "\n".join(part for part in (written, payload["text"], *lines) if part)


def _delivered(payload: dict) -> str:
    """The text of a reply that reached the user: all of it, or the part before it
    was interrupted. The model is shown what the user got."""
    stopped_at = payload["interrupted_after"]
    return payload["text"] if stopped_at is None else payload["text"][:stopped_at]


def _cut_note(left_out: int, total: int) -> str:
    return (
        f"\n[Cut to fit: the last {left_out:,} of this result's {total:,} characters "
        "are not shown.]"
    )


def shown_whole(payload: dict, settings: Settings) -> bool:
    """Whether a result no note covers is shown to its end (its fence counted), and not
    cut at the cap."""
    fence = "".join(payload["fence"] or ())
    return len(fence) + len(payload["result"]) <= settings.result_cap_chars


def _full_result(payload: dict, settings: Settings) -> str:
    """A result as the model reads it while no note covers it: inside its fence if it
    has one, and cut at the cap with a plain note of how much is missing. The cap
    counts everything shown, fence and note included."""
    text = payload["result"]
    opening, closing = payload["fence"] or ("", "")
    cap = settings.result_cap_chars
    if shown_whole(payload, settings):
        return f"{opening}{text}{closing}"
    longest_note = len(_cut_note(len(text), len(text)))
    keep = max(0, cap - len(opening) - len(closing) - longest_note)
    return f"{opening}{text[:keep]}{closing}{_cut_note(len(text) - keep, len(text))}"


def as_said(request: dict) -> tuple[str, dict]:
    """The name and arguments of a recorded request as the model wrote them: its
    ``said``, else the request's own."""
    said = request.get("said", request)
    return said["name"], said["arguments"]


def _stub(payload: dict, request: dict, settings: Settings) -> str:
    """The short form of a result a ``shortened`` note covers: which tool, with what
    arguments, how large the result was, and, for a trusted result, how it began.

    A result that is not trusted (text written by somebody other than the user: a web
    page, an email, a document) keeps no excerpt and so needs no fence, and nothing of
    it is named here: a subject or a sender is their words too."""
    text = payload["result"]
    name, asked = as_said(request)
    arguments = json.dumps(asked, ensure_ascii=False)
    if len(arguments) > STUB_ARGUMENT_CHARS:
        arguments = arguments[:STUB_ARGUMENT_CHARS] + "…"
    called = f"{name}({arguments}) returned {len(text):,} characters"
    if settings.stub_chars == 0 or not payload["trusted"]:
        return f"{STUB_OPENING}{called}, no longer shown.]"
    # A trusted result has no fence (the record gives one only to untrusted results).
    return f"{STUB_OPENING}{called}. It began:]\n{text[: settings.stub_chars]}"


def _short_result(
    payload: dict,
    request: dict,
    full: str,
    settings: Settings,
    facts: Mapping[str, str],
) -> tuple[str, bool]:
    """The result shown as `full` as the model reads it once a ``shortened`` note covers
    it, a change with a fact line (`facts`, by request id, `FACT_LINE`) followed by it;
    and whether it still holds all of `full`: a stub that would be no shorter than the
    result is pointless, so "Saved." and "The user declined to run 'write_email'." stay
    exactly as they are."""
    stub = _stub(payload, request, settings)
    whole = len(stub) >= len(full)
    shown = full if whole else stub
    line = facts.get(request["id"])
    return (shown if line is None else f"{shown}\n{line}"), whole


def _others_text(payload: dict, request: dict) -> bool:
    """Whether a result holds text written by others: it is not trusted, and its tool
    ran, or it is a refusal that quotes such text. Any other result of a tool that did
    not run is a sentence of code's."""
    return not payload["trusted"] and (
        payload["ms"] is not None or bool(request.get("outside_text"))
    )


def shortened_through(entries: Sequence["Entry"]) -> int:
    """The id up to which results and screens read in short form (0: none does)."""
    return max(
        (
            e.payload["data"]["through"]
            for e in entries
            if e.kind == "note" and e.payload["what"] == SHORTENED
        ),
        default=0,
    )


# ---------- laying the thread out as messages ----------


@dataclass
class _Layout:
    """The thread as messages, with what the size report and the planner need."""

    messages: list[dict] = field(default_factory=list)
    entry_ids: list[int | None] = field(default_factory=list)
    chars: list[int] = field(default_factory=list)  # characters of each message
    extras: list[int] = field(default_factory=list)  # ...and its fixed token overhead
    picture_tokens: list[int] = field(default_factory=list)  # ...of it for its pictures
    head_chars: list[int] = field(default_factory=list)  # instructions, summary
    head_extra: int = TEMPLATE_OVERHEAD  # overhead counted with the instructions
    first_spoken: int = 0  # index of the first message that is not a system message
    turn_starts: list[int] = field(default_factory=list)  # message index, per turn
    turn_entry_starts: list[int] = field(default_factory=list)  # index in the entries
    counted: list[tuple["Entry", int, int]] = field(default_factory=list)
    # ^ (entry, message index, tokens_read) of every reply the server counted
    result_ids: list[int] = field(default_factory=list)  # ids of the results shown
    # ids of the messages shown with what was on the screen beside them (`snapshots`)
    beside_ids: list[int] = field(default_factory=list)
    shortened: list[tuple[int, int]] = field(default_factory=list)  # (note, through)
    # the same of the ``cleared`` notes of older chats, and the turns they ended: a
    # reply of one of those turns was written from a request with the results up to the
    # note before it in short form (`_counted_prefix`)
    once_short: list[tuple[int, int]] = field(default_factory=list)
    once_short_turns: set[str | None] = field(default_factory=set)
    # ids of the messages that would be shorter in short form, and are not in it
    shrinks: list[int] = field(default_factory=list)
    outside_text: list[str] = field(default_factory=list)  # as `Request` has it
    summary: "Entry | None" = None
    covered: int = 0  # the summary's reach: entries up to this id are not shown
    waiting_on: list[str] = field(default_factory=list)
    not_shown: list[tuple[int, str]] = field(default_factory=list)


def _lay_out(
    entries: Sequence["Entry"],
    instructions: Sequence[str],
    settings: Settings,
    snapshots: Mapping[int, Beside],
    times: "Mapping[int, datetime]",
    pictures: Pictures | None,
    result_lines: Mapping[int, str],
    uploaded: Sequence[str] = (),
) -> _Layout:
    out = _Layout()

    def add(message: dict, entry_id: int | None, chars: int, extra: int = 0) -> None:
        in_pictures = PICTURE_TOKENS * len(message.get("images", ()))
        out.messages.append(message)
        out.entry_ids.append(entry_id)
        out.chars.append(chars)
        out.extras.append(MESSAGE_OVERHEAD + extra + in_pictures)
        out.picture_tokens.append(in_pictures)

    def seen(ids: Sequence[str]) -> list[str]:
        """The pictures `ids`, without those whose file is gone: the chat goes on
        without them."""
        found = []
        for picture_id in ids if pictures is not None else ():
            try:
                found.append(pictures(picture_id))
            except LookupError:
                continue
        return found

    def read(names: Sequence[str]) -> None:
        out.outside_text.extend(n for n in names if n not in out.outside_text)

    # The notes that change how earlier entries are shown. Nothing else does.
    short_through = shortened_through(entries)
    facts: dict[str, str] = {}
    notepads: dict[str | None, str] = {}  # by the turn's id
    for entry in entries:
        if entry.kind == "note":
            what = entry.payload["what"]
            if what == "summary":
                out.summary = entry  # the latest one wins
            elif what == SHORTENED:
                out.shortened.append((entry.id, entry.payload["data"]["through"]))
            elif what == "cleared" and "through" in entry.payload["data"]:
                out.once_short.append((entry.id, entry.payload["data"]["through"]))
                out.once_short_turns.add(entry.turn_id)
            elif what == FACT_LINE:
                data = entry.payload["data"]
                facts[data["request_id"]] = data["line"]
            elif what == NOTEPAD:
                notepads[entry.turn_id] = entry.payload["data"]["text"]
    summary = ""  # what goes in front of the first message shown
    if out.summary is not None:
        out.covered = out.summary.payload["data"]["through"]
        if text := out.summary.payload["data"]["text"].strip():
            summary = f"{SUMMARY_HEADING}\n{text}"

    # Both are counted as the head, part by part, and not with a message.
    texts = [text for each in instructions if (text := each.strip())]
    out.head_chars = [
        sum(len(text) + 2 for text in texts),
        len(summary) + 2 if summary else 0,
    ]
    for text in texts:
        out.messages.append({"role": "system", "content": text})
        out.entry_ids.append(None)
        out.chars.append(0)
        out.extras.append(0)
        out.picture_tokens.append(0)
        out.head_extra += MESSAGE_OVERHEAD
        out.first_spoken += 1

    def summary_alone() -> None:
        """The summary as a message of its own, when what would follow it first is not
        a message of the person's."""
        if summary and len(out.messages) == out.first_spoken:
            add({"role": "user", "content": summary}, None, 0)

    def wrap_up(note: "Entry") -> None:
        message = {"role": WRAP_UP_ROLE, "content": WRAP_UP_MESSAGE}
        add(message, note.id, len(WRAP_UP_MESSAGE))

    turn_id: str | None = None
    before: datetime | None = None  # when the message shown before was written
    index, count = 0, len(entries)
    while index < count:
        entry = entries[index]
        index += 1
        if entry.id <= out.covered:
            continue
        if entry.kind == "note":
            if entry.payload["what"] == WRAP_UP:
                summary_alone()
                wrap_up(entry)
            continue
        payload = entry.payload

        if entry.kind == "tool":
            # Its request is not in view (a summary covers it), so neither is this.
            out.not_shown.append((entry.id, RESULT_WITHOUT_REQUEST))
            continue

        if entry.kind != "user":
            summary_alone()
        if entry.kind == "user" or entry.turn_id != turn_id:
            out.turn_starts.append(len(out.messages))
            out.turn_entry_starts.append(index - 1)
        turn_id = entry.turn_id

        if entry.kind == "user":
            carried = [picture["id"] for picture in _pictures_of(payload)]
            images = seen(carried)
            at = times.get(entry.id)
            content = _user_content(
                payload,
                _written(payload, at, before, notepads.get(entry.turn_id)),
                sees=pictures is not None,
                gone=len(carried) - len(images),
            )
            before = at or before
            beside = snapshots.get(entry.id)
            if beside is not None:
                if beside.text:
                    content = f"{beside.text}\n\n{content}"
                read(beside.outside_text)
                # it shrinks once a note covers it, as a result does
                out.beside_ids.append(entry.id)
                if len(beside.short) < len(beside.text):
                    out.shrinks.append(entry.id)
            chars = len(content)
            if len(out.messages) == out.first_spoken and summary:
                content = f"{summary}\n\n{content}"
            user: dict = {"role": "user", "content": content}
            if images:
                user["images"] = images
            add(user, entry.id, chars)
            continue

        # A reply, and with it the whole step: the results and notes that follow it,
        # up to the next thing anybody says.
        results: dict[str, Entry] = {}
        asked_approval: set[str] = set()
        granted: set[str] = set()
        wrap_ups: list[Entry] = []  # shown after the step's results, in order
        while index < count and entries[index].kind in ("tool", "note"):
            follower = entries[index]
            index += 1
            if follower.kind == "tool":
                if follower.payload["request_id"] in results:
                    out.not_shown.append((follower.id, RESULT_WITHOUT_REQUEST))
                else:
                    results[follower.payload["request_id"]] = follower
            elif follower.payload["what"] == "approval_requested":
                asked_approval.add(follower.payload["data"]["request_id"])
            elif follower.payload["what"] == "approval_granted":
                granted.add(follower.payload["data"]["request_id"])
            elif follower.payload["what"] == WRAP_UP:
                wrap_ups.append(follower)
        step_is_open = index >= count

        content = _delivered(payload)
        requests = payload["requests"]
        if payload["tokens_read"]:
            # The server counted everything before this reply: all messages so far.
            out.counted.append((entry, len(out.messages), payload["tokens_read"]))
        if not content and not requests:
            # Nothing to show, and an empty assistant message would only teach the
            # model that answering with nothing is something it does.
            out.not_shown.append((entry.id, EMPTY_REPLY))
        else:
            message: dict = {"role": "assistant", "content": content}
            chars = len(content)
            if requests:
                # The model reads its requests in its own words.
                said = [as_said(r) for r in requests]
                message["tool_calls"] = [
                    {"function": {"name": name, "arguments": arguments}}
                    for name, arguments in said
                ]
                chars += sum(
                    len(name) + len(json.dumps(arguments)) for name, arguments in said
                )
            add(message, entry.id, chars, REQUEST_OVERHEAD * len(requests))

        for request in requests:
            result = results.pop(request["id"], None)
            if result is not None:
                short = result.id <= short_through
                beside = snapshots.get(result.id) or Beside("", "")
                if line := result_lines.get(result.id):
                    content = brief = line
                else:
                    content = _full_result(result.payload, settings)
                    brief, whole = _short_result(
                        result.payload, request, content, settings, facts
                    )
                    if (whole or not short) and _others_text(result.payload, request):
                        read([result.payload["tool_name"]])
                read(beside.outside_text)
                if short:
                    content = brief
                elif len(brief) + len(beside.short) < len(content) + len(beside.text):
                    out.shrinks.append(result.id)
                if beside.text:
                    content = f"{content}\n\n{beside.text}"
                out.result_ids.append(result.id)
                shown_id: int | None = result.id
            else:
                waits = request["id"] in asked_approval - granted
                content = NOT_RUN_NEEDS_APPROVAL if waits else NO_RESULT_RECORDED
                shown_id = None
                if step_is_open:
                    out.waiting_on.append(request["id"])
            name, _ = as_said(request)
            add(
                {"role": "tool", "tool_name": name, "content": content},
                shown_id,
                len(content) + len(name),
            )
        # A result that answers none of this reply's requests has no place to go.
        out.not_shown.extend(
            (result.id, RESULT_WITHOUT_REQUEST) for result in results.values()
        )
        for note in wrap_ups:
            wrap_up(note)

    if images := seen(uploaded):
        # The next message as far as it is known: a summary would stand in its text.
        out.turn_starts.append(len(out.messages))
        out.turn_entry_starts.append(count)
        add({"role": "user", "content": "", "images": images}, None, 0)
    summary_alone()  # it covers everything: nothing else is shown
    out.result_ids.sort()
    out.not_shown.sort()
    return out


# ---------- how large it is ----------


def _counted_prefix(layout: _Layout) -> tuple[int, int] | None:
    """The newest reply whose `tokens_read` still describes the beginning of this
    request: (its message index, the tokens the server read before it).

    The server counted the request that produced that reply: everything before the
    reply, as it was shown then. The count still holds if nothing before the reply is
    shown differently now, that is, if no later note has changed it: the reply is newer
    than the summary note, and what a ``shortened`` note put in short form before it (a
    result, or what stands beside a message) was in short form when it was written. In a
    chat from before those notes, the results up to a turn's end were short in every
    later request, and are shown in full now: the counts taken of them so do not hold.
    """
    changing = sorted(layout.result_ids + layout.beside_ids)
    summary_id = layout.summary.id if layout.summary is not None else 0

    def covered(notes: list[tuple[int, int]], reply: int) -> int:
        """How many of `changing` before the reply the `notes` cover."""
        through = max((through for _, through in notes), default=0)
        return bisect_right(changing, min(through, reply - 1))

    for entry, message_index, tokens_read in reversed(layout.counted):
        if entry.id < summary_id:
            return None  # this reply and every older one predate the summary
        notes = list(layout.shortened)
        if entry.turn_id in layout.once_short_turns:
            notes += layout.once_short
        then = [note for note in notes if note[0] < entry.id]
        if covered(then, entry.id) == covered(layout.shortened, entry.id):
            return message_index, tokens_read
    return None


def _whole(parts: list[float]) -> list[int]:
    """Round the parts to whole tokens so that they add up to the rounded-up total:
    each part rounded down, the remainder handed to the parts that lost most."""
    total = ceil(sum(parts))  # never report less than estimated
    whole = [int(part) for part in parts]
    by_loss = sorted(range(len(parts)), key=lambda i: whole[i] - parts[i])
    for i in by_loss[: total - sum(whole)]:
        whole[i] += 1
    return whole


def _measure(
    layout: _Layout, tools: list[dict] | None, settings: Settings
) -> tuple[Sizes, list[float]]:
    """The size report, and the size of each message as the report counts it."""
    per_token = settings.chars_per_token
    chars, extras, first = layout.chars, layout.extras, layout.first_spoken
    tools_chars = len(json.dumps(tools)) if tools else 0
    # The plain estimate of every piece.
    sized = [c / per_token + extra for c, extra in zip(chars, extras, strict=True)]
    head = [c / per_token for c in layout.head_chars]
    head[0] += layout.head_extra
    tools_size = tools_chars / per_token

    until, measured = _counted_prefix(layout) or (first, 0)
    plain = sum(head) + tools_size + sum(sized[first:until])
    if measured < LEAST_BELIEVED * (plain - sum(layout.picture_tokens[first:until])):
        # No count yet, or one too small to be a count of this text (the instructions
        # or the menu have grown since it was taken, or the number is wrong).
        # Believing it would understate the request, so all of it is estimated.
        measured = 0
        estimated = sum(head) + tools_size + sum(sized)
    else:
        # The counted part: its size is known, the estimate only splits it into parts.
        share = measured / plain
        head = [part * share for part in head]
        tools_size *= share
        # The rest: at the estimate's rate, or at the rate the count shows if the text
        # of this conversation is denser than assumed. All counted tokens are taken as
        # text, which can only err towards too large; DENSEST bounds how far.
        counted_chars = sum(layout.head_chars) + tools_chars + sum(chars[first:until])
        rate = min(per_token, max(counted_chars / measured, per_token / DENSEST))
        sized = [
            size * share if i < until else chars[i] / rate + extras[i]
            for i, size in enumerate(sized)
        ]
        estimated = sum(sized[until:])

    current_from = layout.turn_starts[-1] if layout.turn_starts else len(sized)
    parts = _whole(
        [
            *head,
            tools_size,
            sum(sized[first:current_from]),
            sum(sized[current_from:]),
            settings.margin * estimated,
        ]
    )
    sizes = Sizes(
        instructions=parts[0],
        summary=parts[1],
        tools=parts[2],
        earlier_turns=parts[3],
        current_turn=parts[4],
        margin=parts[5],
        limit=settings.limit,
        measured=measured,
    )
    return sizes, sized


def _why_not(layout: _Layout, sizes: Sizes, settings: Settings) -> DoesNotFit:
    allowance = settings.limit - settings.working_room
    too_large = (
        f"The request would take {sizes.total:,} tokens and may take {sizes.limit:,}."
    )
    held_free = (
        f"a {settings.window:,}-token window, less {settings.answer_reserve:,} for "
        f"the answer and {settings.working_room:,} for the current turn, leaves "
        f"{allowance:,} for everything before the current turn"
    )
    if sizes.before_current_turn <= allowance:
        return DoesNotFit(
            NEEDS_WORKING_ROOM,
            f"{too_large} The current turn takes "
            f"{sizes.current_turn + sizes.margin:,}, more than its working room of "
            f"{settings.working_room:,}: the working room is used up.",
            sizes,
        )
    if len(layout.turn_starts) > 1:
        return DoesNotFit(
            NEEDS_ROOM,
            f"{too_large} The part before the current turn takes "
            f"{sizes.before_current_turn:,}; {held_free}. The earlier turns have to "
            "make room.",
            sizes,
        )
    return DoesNotFit(
        NEEDS_WINDOW,
        f"{too_large} The instructions, tool menu and summary alone take "
        f"{sizes.before_current_turn:,}; {held_free}. There is no earlier turn to "
        "summarise: the fixed parts are too large for this window.",
        sizes,
    )


# ---------- the request, and the room for it ----------


def build(
    entries: Sequence["Entry"],
    *,
    instructions: Sequence[str],
    tools: list[dict] | None,
    settings: Settings,
    snapshots: Mapping[int, Beside] | None = None,
    times: "Mapping[int, datetime] | None" = None,
    pictures: Pictures | None = None,
    result_lines: Mapping[int, str] | None = None,
    uploaded: Sequence[str] = (),
) -> Request | DoesNotFit:
    """The request for the model's next call, or why there can not be one.

    `entries` are the thread's entries in order, as `record.entries` returns them: all
    of them, or everything after the latest summary's reach (the result is the same).
    `instructions` are the instruction texts, a system message each. `tools` is the
    menu, passed through untouched. `snapshots` holds, by entry id, what was on the
    screen and shown as the model reads it (`Beside`, `agent.snapshot.texts`): before a
    user message, a blank line between; after a result, in full or in short form, a
    blank line between. It is never part of the stored entry.

    `times` holds, by entry id, the local time each user message was written
    (`context.history.local_times`), which the line in front of it says (`_written`).
    Give `plan_room` the same.

    `pictures` reads a picture a user message carries, as base64, by its attachment id,
    when the model the request is for sees pictures: each such message is sent with
    them (``images``). None when it does not: each such message says so in a line
    instead (`CANNOT_SEE`). It is the one thing `build` reads besides its arguments. A
    picture it can not read (it raises LookupError) is left out, and its message says
    so in a line (`PICTURE_GONE`); saying so in the log is the reader's to do.

    `result_lines` holds, by the id of a result's entry, the line it is shown as in
    place of what was recorded, in full or in short form: the caller's account of work
    the result started that goes on after it (how a picture is doing). The record is
    not changed; a result it does not name is shown as usual.

    `uploaded` are the pictures, by attachment id, of a message still being written: the
    request then ends with a message that has them and no text, to be read ahead of it.

    The instructions, the menu and whether the model sees pictures are arguments, not
    record: if a caller passes different ones on the next call, the request changes from
    that point on and the builder can not know. Keep them fixed for as long as a thread
    should be read without re-reading.

    Check `result.fits`: a `Request` goes to the gateway (`result.messages`,
    `result.tools`) once its `waiting_on` is empty; a `DoesNotFit` says what has to
    happen first (`result.needs`).
    """
    layout = _lay_out(
        entries,
        instructions,
        settings,
        snapshots or {},
        times or {},
        pictures,
        result_lines or {},
        uploaded,
    )
    sizes, _ = _measure(layout, tools, settings)
    if sizes.total > sizes.limit:
        return _why_not(layout, sizes, settings)
    return Request(
        messages=layout.messages,
        tools=tools,
        sizes=sizes,
        entry_ids=tuple(layout.entry_ids),
        waiting_on=tuple(layout.waiting_on),
        not_shown=tuple(layout.not_shown),
        outside_text=tuple(layout.outside_text),
    )


def _splits_a_request(entries: Sequence["Entry"], cut: int) -> bool:
    """True if some result at or after index `cut` answers a request made before it."""
    asked_before = {
        request["id"]
        for entry in entries[:cut]
        if entry.kind == "assistant"
        for request in entry.payload["requests"]
    }
    return any(
        entry.kind == "tool" and entry.payload["request_id"] in asked_before
        for entry in entries[cut:]
    )


def plan_room(
    entries: Sequence["Entry"],
    *,
    running: bool,
    quiet: bool = True,
    instructions: Sequence[str],
    tools: list[dict] | None,
    settings: Settings,
    snapshots: Mapping[int, Beside] | None = None,
    times: "Mapping[int, datetime] | None" = None,
    pictures: Pictures | None = None,
    result_lines: Mapping[int, str] | None = None,
) -> Shorten | SummaryPlan | None:
    """The next thing to do to make room, or None when there is nothing (left) to do.
    Record what it says (the ``shortened`` note, or the ``summary`` its text is written
    for), then ask again: each step is judged by the size after the one before it.

    The size meant is the part before the next message, instructions and menu included.
    The steps:

    1. shorten through the end of the turn before the last `whole_turns`, all of it at
       once;
    2. summarise the oldest turns, as few as bring the size to `make_room_down_to`,
       never one of the last `whole_turns`;
    3. shorten through the last turn but one, then through the last.

    Between turns (not `running`) nothing is done up to `make_room_above`, and step 3
    only while the next turn would not have its working room. Any step has the model read
    most of the chat again, and a summary takes half a minute: while the person may go on
    at any moment (not `quiet`) nothing is done up to `must_make_room_above`. With a turn
    `running` (the
    last one, which is never shortened or covered) something is done only when its
    request does not fit; then a summary is a model call somebody waits for, so step 3
    comes before step 2, and the last resort is a summary of every turn before it.

    A step that would make nothing shorter is passed over. A turn that still waits for a
    result (a question to the user) is not over, so step 3 leaves it whole; so does it,
    with a turn `running`, the results written for that turn at the end of the one before
    (`between_turns.settle_earlier`), which it has to read whole.

    A summary's cut is always where a turn begins, so a request and its result are never
    on opposite sides of it.
    """
    layout = _lay_out(
        entries,
        instructions,
        settings,
        snapshots or {},
        times or {},
        pictures,
        result_lines or {},
    )
    sizes, sized = _measure(layout, tools, settings)
    size = sizes.before_next_message(running=running)
    if running:
        if sizes.total <= sizes.limit:
            return None
    elif size <= (settings.make_room_above if quiet else settings.must_make_room_above):
        return None

    starts = layout.turn_entry_starts
    over = len(starts) - running  # how many turns are over, the first ones shown
    # A reply code adds to an older turn (`engine.add_said`) begins no turn of its own.
    asked = [t for t in range(over) if entries[starts[t]].kind == "user"]

    def shorten(cut: int) -> Shorten | None:
        """Shorten the entries before the index `cut`, if that shortens anything."""
        through = entries[cut - 1].id if cut else 0
        some = any(entry_id <= through for entry_id in layout.shrinks)
        return Shorten(through) if some else None

    keep = settings.whole_turns
    whole_from = asked[-keep] if len(asked) > keep else 0  # the first turn kept whole
    first = shorten(starts[whole_from]) if whole_from else None
    if first is not None:
        return first

    def summary(last: int, target: int) -> SummaryPlan | None:
        return _summary_plan(
            entries, layout, sizes, sized, settings, size, last, target
        )

    due = summary(whole_from, settings.make_room_down_to) if whole_from else None
    if not running and due is not None:
        return due
    if running or size > settings.limit - settings.working_room:
        end = starts[over] if running else len(entries)
        while running and end and _settled(entries[end - 1]):
            end -= 1
        cuts = [starts[asked[-1]]] if asked else []
        if not layout.waiting_on or running:
            cuts.append(end)
        for cut in cuts:
            if (more := shorten(cut)) is not None:
                return more
    if not running:
        return None
    return due or (summary(over, 0) if over else None)


def _settled(entry: "Entry") -> bool:
    """Whether `entry`, the last before a message, is a result written for the turn that
    message begins: of a request that did not run. A turn that ended has its ``cleared``
    note after its results."""
    return entry.kind == "tool" and entry.payload["ms"] is None


def _summary_plan(
    entries: Sequence["Entry"],
    layout: _Layout,
    sizes: Sizes,
    sized: list[float],
    settings: Settings,
    size: int,
    last: int,
    target: int,
) -> SummaryPlan | None:
    """A summary of as few of the oldest turns as bring `size`, the part before the next
    message, to `target`, counting `summary_allowance` for the text still to be written;
    else of every turn before turn number `last`. None when no turn can be cut there."""
    starts = layout.turn_starts
    kept = size - sizes.instructions - sizes.tools - sizes.summary
    fixed = sizes.instructions + sizes.tools + settings.summary_allowance
    for turn in range(1, last + 1):  # cut where turn number `turn` begins
        kept -= sum(sized[starts[turn - 1] : starts[turn]])
        cut = layout.turn_entry_starts[turn]
        after = fixed + ceil(max(kept, 0))
        reaches = after <= target
        if (reaches or turn == last) and not _splits_a_request(entries, cut):
            through = entries[cut - 1].id
            return SummaryPlan(
                through=through,
                entries=tuple(e for e in entries if layout.covered < e.id <= through),
                previous_summary=(
                    layout.summary.payload["data"]["text"] if layout.summary else ""
                ),
                before=size,
                after=after,
                reaches_target=after <= settings.make_room_down_to,
            )
    return None
