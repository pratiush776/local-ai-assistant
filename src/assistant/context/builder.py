"""The context builder: from the thread record to the exact request for the model.

One function, `build`, decides what the model reads. It takes the entries of a thread
(`assistant.conversations.record`) plus the instructions, the tool menu, the profile
and the settings, and returns the request the gateway will send. It is a pure function:
no clock, no database, no environment, no randomness; the pictures a message carries
are read through the function it is handed for them (`build`'s `pictures`). The same
inputs give the same request, byte for byte.

The request is laid out from what changes least to what changes most, because the model
server can skip re-reading only what is identical to the previous request from the very
first character:

1. the instructions;
2. the tool menu, passed through untouched as the `tools` field;
3. the profile;
4. the latest summary, if the record has one;
5. the entries after that summary, in the order they happened (a ``wrap_up`` note is
   the one note shown as a message of its own, `WRAP_UP_MESSAGE`);
6. the current turn, last.

The instructions, the profile and the summary travel together in one system message,
in that order (`_system_parts` says why). Where the menu is printed relative to that
message is the chat template's choice, not ours; this model's template prints the menu
first, so nothing here ever sits in front of it.

Four rules, each tested without a model (tests/test_context_builder.py):

**Rule 1: each request extends the previous one.** How an entry is shown depends on the
entry and on the ``summary`` and ``cleared`` notes recorded so far, and on nothing
else. So until the next such note, a request is the previous request plus messages for
the entries added since. The builder never shortens or summarises anything on its own
initiative; only a recorded note does. (The exceptions: `Request.waiting_on`; the
text passed in `snapshots`, what was on the screen and shown, whose full form becomes
one line when its turn's ``cleared`` note is recorded, see `build`; and a result passed
in `result_lines`, shown as its line, which follows the work it started until that work
has ended; and `day_hints`, supplied by the caller when the local date changes.)

**Rule 2: old results in short form, by note.** A tool result covered by a ``cleared``
note is shown as a stub: tool, arguments, size, and for a trusted result its first
characters (a stranger's text keeps none, see `_stub`); a change made after a yes in a
turn whose reply after it was shown is followed by its fact line (`FACT_LINE`). The full
result stays in the record. A result no note covers is shown as it is (up to the cap of
rule 4), so the results of a turn stay in full for as long as the turn runs: the note
that covers them is written when the turn is over, and a note can not reach past what
exists when it is written. The builder itself has no notion of "the current turn"
here: the record does not say when a turn has ended, and a rule tied to "the newest
turn" would re-show old results differently the moment the next message arrives.

**Rule 3: requests and results come in pairs.** Every tool request shown is followed by
its result, in the order the requests were made. A request with no result is followed
by a short stand-in that says so. A result whose request is not shown is not shown.

**Rule 4: the budget holds, and nothing is dropped to make it hold.** `build` returns
either a `Request` whose size is at most the window minus the answer reserve, or a
`DoesNotFit` that names what is needed. It never returns something too large and never
leaves an entry out to make room.

`plan_summary` says which leading turns a summary should cover once the conversation
has grown past its threshold. Writing the summary is a model call and not done here.
"""

import json
from bisect import bisect_right
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from math import ceil
from typing import TYPE_CHECKING, ClassVar

if TYPE_CHECKING:
    from ..conversations.record import Entry

# ---------- fixed wording ----------

PROFILE_HEADING = "What you know about the user:"
SUMMARY_HEADING = (
    "Summary of the earlier part of this conversation "
    "(those turns are no longer shown):"
)

# How a user message is shown may depend on where it came from. The hint is added to
# that one message and derived from the entry alone, so it never changes afterwards.
SURFACE_HINTS: Mapping[str, str] = {
    "voice": (
        "[Spoken aloud: answer in one or two short sentences, "
        "without lists or formatting.]"
    ),
}

# A message's pictures (its ``image`` attachments) reach a model that sees them as the
# message's ``images``: the base64 of each, in order, which `build` is handed a way to
# read (`Pictures`, by attachment id). A model that does not see them gets none, and
# the message's text is followed by this one line instead (the second when it carries
# several): an ``images`` key is never sent to it.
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

# Mail's lines around a list and an open email as the model reads them: sampled
# wording, except `ROWS_TAIL`, which is not sampled. `assistant.mail_view` reads them,
# and the snapshot of what is on the screen (`agent.snapshot.render`) is read between
# them.
ROWS_HEAD = (
    "Mail is open on the screen. The user is looking at this list "
    "({count}, newest first):"
)
ROWS_TAIL = (
    "The user can see this list: do not read it out. You have only "
    "these lines, not the emails' text: to read an email, open it by its number."
)
OPEN_EMAIL_HEAD = (
    "Email {n} is open on the screen. The user is reading it. Its full text:"
)
OPEN_EMAIL_TAIL = (
    "The user can see this email. Answer questions about it from this text."
)
# A list the person asked something about (`agent.engine.show_or_question`): the
# ``list_question`` note names its request and holds the line above it (``head``).
# While its result is shown in full, the result (the list with details, inside its
# fence when it has one) comes after that line and before `LIST_ANSWER_TAIL`.
# Provisional: to be sampled.
LIST_QUESTION = "list_question"
LIST_ANSWER_TAIL = (
    "The user can see this list on the screen. Answer their question in one or two "
    "sentences. Do not read the list out."
)


# The one note that is shown to the model. The turn engine records it when a turn has
# used up its steps or its working room, and the model then reads this message at that
# place in the conversation, on that call and on every later one (it is record, like
# everything else shown). It goes in as a user message because every chat template
# renders a user message where it stands; a system message further down is dropped by
# some templates and moved to the top by others (see `_system_parts`). The bracketed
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
    chosen for a 16,384-token window.
    """

    window: int
    answer_reserve: int = 1_024  # kept free for the reply
    working_room: int = 6_000  # kept free for the current turn's requests and results
    result_cap: int = 1_500  # the most of one tool result the model is shown
    summarise_above: int = 8_000  # plan a summary when the part before the current turn
    summarise_down_to: int = 4_000  # passes the first, to bring it under the second
    summary_allowance: int = 400  # size assumed for a summary that is not written yet
    stub_chars: int = 200  # how much of a cleared result's beginning its stub keeps
    chars_per_token: float = 3.5  # the estimate, where the server has not counted
    margin: float = 0.10  # added on top of every estimated (not counted) size
    surface_hints: Mapping[str, str] = field(
        default_factory=lambda: dict(SURFACE_HINTS)
    )

    def __post_init__(self) -> None:
        if min(self.window, self.answer_reserve, self.working_room) <= 0:
            raise ValueError("window, answer_reserve and working_room must be positive")
        if self.answer_reserve + self.working_room >= self.window:
            raise ValueError(
                "the window must be larger than the answer reserve plus the working "
                "room: nothing would be left for the conversation"
            )
        if not 0 < self.summarise_down_to < self.summarise_above:
            raise ValueError("summarise_down_to must be below summarise_above")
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
      few tokens per message and per tool request. If the server needed more tokens for
      the counted part than its characters / `chars_per_token` (dense text: another
      script, long numbers, markup), the rest is estimated at that denser rate. The
      rate is only ever tightened this way (at most threefold), never relaxed.
    * `margin` is `Settings.margin` of the estimated tokens, on top.

    A count describes the request it was taken from. It is used on the understanding
    that the instructions, the menu and the profile are the ones that request had. A
    count below half the plain estimate of the same text can not be that, and is
    ignored; a smaller mismatch goes unnoticed until the next call is counted.
    """

    instructions: int
    tools: int
    profile: int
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
        return (
            self.instructions
            + self.tools
            + self.profile
            + self.summary
            + self.earlier_turns
        )

    @property
    def room_left(self) -> int:
        """How much more the request could hold. Negative when it does not fit."""
        return self.limit - self.total


@dataclass(frozen=True)
class Request:
    """A request that fits. `messages` and `tools` are what goes to the gateway.

    `entry_ids` runs parallel to `messages`: the id of the entry each message shows
    (None for the system message and for a stand-in).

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

    The messages share the argument objects of the entries; treat them as read-only.
    """

    messages: list[dict]
    tools: list[dict] | None
    sizes: Sizes
    entry_ids: tuple[int | None, ...]
    waiting_on: tuple[str, ...] = ()
    not_shown: tuple[tuple[int, str], ...] = ()
    fits: ClassVar[bool] = True


# What a `DoesNotFit` can ask for.
NEEDS_SUMMARY = "summary"  # the oldest turns have to be summarised (see plan_summary)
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
class DayHints:
    """Calendar keys for past user messages, by entry id. Only counts from
    today's turns can include all these keys, starting at `first_today`."""

    lines: Mapping[int, str]
    first_today: int | None


@dataclass(frozen=True)
class SummaryPlan:
    """Which entries a new summary should cover.

    `through` is the id for the ``summary`` note: everything up to and including it is
    covered. It is always the last entry before a turn begins. `entries` are the
    entries the new summary takes in that no earlier summary covers, and
    `previous_summary` is the text of that earlier summary ("" if none): the new text
    has to carry both. `before` and `after` are the size of the part before the current
    turn now and as expected afterwards; `reaches_target` is False when even covering
    every earlier turn does not bring it under `summarise_down_to`.
    """

    through: int
    entries: tuple["Entry", ...]
    previous_summary: str
    before: int
    after: int
    reaches_target: bool


# ---------- how one entry is shown ----------


def _system_parts(instructions: str, profile: str, summary: str) -> list[str]:
    """The three parts of the one system message; a part that is absent is "".

    The profile and the summary ride inside the single leading system message, after
    the instructions and each under a fixed heading. Every chat template renders a
    leading system message; a second one further down is dropped by some templates and
    moved to the top by others, and a block in the user's voice would be merged into
    the user's first message. Order inside the message is by how rarely a part changes.
    """
    return [
        instructions.strip(),
        f"{PROFILE_HEADING}\n{profile.strip()}" if profile.strip() else "",
        f"{SUMMARY_HEADING}\n{summary.strip()}" if summary.strip() else "",
    ]


def _pictures_of(payload: dict) -> list[dict]:
    """The pictures a message carries (its ``image`` attachments), in order."""
    return [a for a in payload.get("attachments", ()) if a["kind"] == "image"]


def _user_content(
    payload: dict, hints: Mapping[str, str], *, sees: bool, gone: int = 0
) -> str:
    """A user message's text, then, for a model that does not see its pictures, the
    line that says so (`CANNOT_SEE`), or, for one that does, a `PICTURE_GONE` line for
    each of the `gone` pictures that could not be read; then its surface's hint."""
    text = payload["text"]
    count = len(_pictures_of(payload))
    lines = [PICTURE_GONE] * gone
    if count and not sees:
        lines = [CANNOT_SEE if count == 1 else CANNOT_SEE_SEVERAL.format(count=count)]
    if lines:
        text = "\n".join([text, *lines] if text else lines)
    hint = hints.get(payload["surface"])
    return f"{text}\n\n{hint}" if hint else text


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


def _full_result(payload: dict, settings: Settings) -> str:
    """A result as the model reads it while no note covers it: inside its fence if it
    has one, and cut at the cap with a plain note of how much is missing. The cap
    counts everything shown, fence and note included."""
    text = payload["result"]
    opening, closing = payload["fence"] or ("", "")
    cap = settings.result_cap_chars
    if len(opening) + len(text) + len(closing) <= cap:
        return f"{opening}{text}{closing}"
    longest_note = len(_cut_note(len(text), len(text)))
    keep = max(0, cap - len(opening) - len(closing) - longest_note)
    return f"{opening}{text[:keep]}{closing}{_cut_note(len(text) - keep, len(text))}"


def _stub(payload: dict, request: dict, settings: Settings) -> str:
    """The short form of a result a ``cleared`` note covers: which tool, with what
    arguments, how large the result was, and, for a trusted result, how it began.

    A result that is not trusted (text written by somebody other than the user: a web
    page, an email, a document) keeps no excerpt and so needs no fence: once its turn
    is over, no stranger's text stays in the request. It saves the fence's own words on
    every earlier result."""
    text = payload["result"]
    arguments = json.dumps(request["arguments"], ensure_ascii=False)
    if len(arguments) > STUB_ARGUMENT_CHARS:
        arguments = arguments[:STUB_ARGUMENT_CHARS] + "…"
    called = f"{request['name']}({arguments}) returned {len(text):,} characters"
    if settings.stub_chars == 0 or not payload["trusted"]:
        return f"{STUB_OPENING}{called}, no longer shown.]"
    # A trusted result has no fence (the record gives one only to untrusted results).
    return f"{STUB_OPENING}{called}. It began:]\n{text[: settings.stub_chars]}"


def _shown_result(
    payload: dict,
    request: dict,
    short: bool,
    settings: Settings,
    asked: Mapping[str, tuple[str, str]],
    facts: Mapping[str, str],
) -> str:
    """A result as the model reads it: in full, or in short form once a ``cleared``
    note covers it. In full, a list the person asked something about (`asked`: its
    lines above and below, by request id) is read between them. In short form, a
    change with a fact line (`facts`, by request id, `FACT_LINE`) is followed by it."""
    full = _full_result(payload, settings)
    if not short:
        if request["id"] in asked and not payload["is_error"]:
            head, tail = asked[request["id"]]
            return f"{head}\n{full}\n{tail}"
        return full
    # A stub that would be no shorter than the result is pointless: "Saved." and
    # "The user declined to run 'delete_draft'." stay exactly as they are.
    stub = _stub(payload, request, settings)
    shown = stub if len(stub) < len(full) else full
    line = facts.get(request["id"])
    return shown if line is None else f"{shown}\n{line}"


# ---------- laying the thread out as messages ----------


@dataclass
class _Layout:
    """The thread as messages, with what the size report and the planner need."""

    messages: list[dict] = field(default_factory=list)
    entry_ids: list[int | None] = field(default_factory=list)
    chars: list[int] = field(default_factory=list)  # characters of each message
    extras: list[int] = field(default_factory=list)  # ...and its fixed token overhead
    head_chars: list[int] = field(
        default_factory=list
    )  # instructions, profile, summary
    head_extra: int = TEMPLATE_OVERHEAD  # overhead counted with the instructions
    first_spoken: int = 0  # index of the first message that is not the system message
    turn_starts: list[int] = field(default_factory=list)  # message index, per turn
    turn_entry_starts: list[int] = field(default_factory=list)  # index in the entries
    counted: list[tuple[int, int, int]] = field(default_factory=list)
    # ^ (entry id, message index, tokens_read) of every reply the server counted
    result_ids: list[int] = field(default_factory=list)  # ids of the results shown
    # ids of the messages shown with what was on the screen beside them (`snapshots`)
    beside_ids: list[int] = field(default_factory=list)
    cleared: list[tuple[int, int]] = field(default_factory=list)  # (note id, through)
    summary: "Entry | None" = None
    covered: int = 0  # the summary's reach: entries up to this id are not shown
    waiting_on: list[str] = field(default_factory=list)
    not_shown: list[tuple[int, str]] = field(default_factory=list)


def _lay_out(
    entries: Sequence["Entry"],
    instructions: str,
    profile: str,
    settings: Settings,
    snapshots: Mapping[int, str],
    pictures: Pictures | None,
    result_lines: Mapping[int, str],
    day_hints: DayHints | None,
    reply_hint: tuple[str, str] | None = None,
) -> _Layout:
    out = _Layout()

    def add(message: dict, entry_id: int | None, chars: int, extra: int = 0) -> None:
        out.messages.append(message)
        out.entry_ids.append(entry_id)
        out.chars.append(chars)
        out.extras.append(MESSAGE_OVERHEAD + extra)

    # The notes that change how earlier entries are shown. Nothing else does.
    cleared_through = 0
    asked: dict[str, tuple[str, str]] = {}
    facts: dict[str, str] = {}
    for entry in entries:
        if entry.kind == "note":
            what = entry.payload["what"]
            if what == "summary":
                out.summary = entry  # the latest one wins
            elif what == "cleared":
                through = entry.payload["data"]["through"]
                out.cleared.append((entry.id, through))
                cleared_through = max(cleared_through, through)
            elif what == LIST_QUESTION:
                data = entry.payload["data"]
                asked[data["request_id"]] = (data["head"], LIST_ANSWER_TAIL)
            elif what == FACT_LINE:
                data = entry.payload["data"]
                facts[data["request_id"]] = data["line"]
    summary_text = ""
    if out.summary is not None:
        out.covered = out.summary.payload["data"]["through"]
        summary_text = out.summary.payload["data"]["text"]

    parts = _system_parts(instructions, profile, summary_text)
    out.head_chars = [len(part) + 2 if part else 0 for part in parts]
    if any(parts):
        system = "\n\n".join(part for part in parts if part)
        out.messages.append({"role": "system", "content": system})
        out.entry_ids.append(None)
        out.chars.append(0)  # its size is counted as the head, part by part
        out.extras.append(0)
        out.head_extra += MESSAGE_OVERHEAD
        out.first_spoken = 1

    def wrap_up(note: "Entry") -> None:
        message = {"role": WRAP_UP_ROLE, "content": WRAP_UP_MESSAGE}
        add(message, note.id, len(WRAP_UP_MESSAGE))

    turn_id: str | None = None
    index, count = 0, len(entries)
    while index < count:
        entry = entries[index]
        index += 1
        if entry.id <= out.covered:
            continue
        if entry.kind == "note":
            if entry.payload["what"] == WRAP_UP:
                wrap_up(entry)
            continue
        payload = entry.payload

        if entry.kind == "tool":
            # Its request is not in view (a summary covers it), so neither is this.
            out.not_shown.append((entry.id, RESULT_WITHOUT_REQUEST))
            continue

        if entry.kind == "user" or entry.turn_id != turn_id:
            out.turn_starts.append(len(out.messages))
            out.turn_entry_starts.append(index - 1)
        turn_id = entry.turn_id

        if entry.kind == "user":
            images: list[str] = []
            gone = 0
            for picture in _pictures_of(payload) if pictures is not None else ():
                try:
                    images.append(pictures(picture["id"]))
                except LookupError:  # its file is gone: the chat goes on without it
                    gone += 1
            content = _user_content(
                payload, settings.surface_hints, sees=pictures is not None, gone=gone
            )
            if reply_hint and entry.turn_id == reply_hint[0]:
                content = f"{content}\n\n{reply_hint[1]}"
            if day_hints and entry.id in day_hints.lines:
                content = f"{day_hints.lines[entry.id]}\n{content}"
            if entry.id in snapshots:
                content = f"{snapshots[entry.id]}\n\n{content}"
                # its snapshot shrinks to one line once its turn is cleared, as a
                # result goes short
                out.beside_ids.append(entry.id)
            user: dict = {"role": "user", "content": content}
            if images:
                # Not counted in the size: the server's own count of the next reply
                # (`tokens_read`) is the first to include them.
                user["images"] = images
            add(user, entry.id, len(content))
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
        # An older count can predate a new calendar key, even when no
        # cleared note was recorded. Estimate again until the next count.
        if payload["tokens_read"] and (
            not day_hints
            or (day_hints.first_today is not None and entry.id > day_hints.first_today)
        ):
            # The server counted everything before this reply: all messages so far.
            out.counted.append((entry.id, len(out.messages), payload["tokens_read"]))
        if not content and not requests:
            # Nothing to show, and an empty assistant message would only teach the
            # model that answering with nothing is something it does.
            out.not_shown.append((entry.id, EMPTY_REPLY))
        else:
            message: dict = {"role": "assistant", "content": content}
            chars = len(content)
            if requests:
                message["tool_calls"] = [
                    {"function": {"name": r["name"], "arguments": r["arguments"]}}
                    for r in requests
                ]
                chars += sum(
                    len(r["name"]) + len(json.dumps(r["arguments"])) for r in requests
                )
            add(message, entry.id, chars, REQUEST_OVERHEAD * len(requests))

        for request in requests:
            result = results.pop(request["id"], None)
            if result is not None:
                short = result.id <= cleared_through
                content = result_lines.get(result.id) or _shown_result(
                    result.payload, request, short, settings, asked, facts
                )
                if result.id in snapshots:
                    content = f"{content}\n\n{snapshots[result.id]}"
                out.result_ids.append(result.id)
                shown_id: int | None = result.id
            else:
                waits = request["id"] in asked_approval - granted
                content = NOT_RUN_NEEDS_APPROVAL if waits else NO_RESULT_RECORDED
                shown_id = None
                if step_is_open:
                    out.waiting_on.append(request["id"])
            add(
                {"role": "tool", "tool_name": request["name"], "content": content},
                shown_id,
                len(content) + len(request["name"]),
            )
        # A result that answers none of this reply's requests has no place to go.
        out.not_shown.extend(
            (result.id, RESULT_WITHOUT_REQUEST) for result in results.values()
        )
        for note in wrap_ups:
            wrap_up(note)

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
    than the summary note, and no result before it has been turned into a stub, and no
    message's snapshot (`build`'s `snapshots`, read in full until its turn's
    ``cleared`` note) into its one line, by a ``cleared`` note recorded after it.
    """
    shrunk = sorted(layout.result_ids + layout.beside_ids)
    cleared_now = max((through for _, through in layout.cleared), default=0)
    note_ids = [note_id for note_id, _ in layout.cleared]
    reach_so_far: list[int] = []  # the furthest any cleared note reached, note by note
    for _, through in layout.cleared:
        reach_so_far.append(max(through, reach_so_far[-1] if reach_so_far else 0))
    summary_id = layout.summary.id if layout.summary is not None else 0

    for entry_id, message_index, tokens_read in reversed(layout.counted):
        if entry_id < summary_id:
            return None  # this reply and every older one predate the summary
        notes_before = bisect_right(note_ids, entry_id)
        cleared_then = reach_so_far[notes_before - 1] if notes_before else 0
        newly_stubbed = bisect_right(shrunk, min(cleared_now, entry_id - 1)) - (
            bisect_right(shrunk, cleared_then)
        )
        if newly_stubbed <= 0:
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
    if measured < LEAST_BELIEVED * plain:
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
        profile=parts[1],
        summary=parts[2],
        tools=parts[3],
        earlier_turns=parts[4],
        current_turn=parts[5],
        margin=parts[6],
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
            NEEDS_SUMMARY,
            f"{too_large} The part before the current turn takes "
            f"{sizes.before_current_turn:,}; {held_free}. The oldest turns need a "
            "summary.",
            sizes,
        )
    return DoesNotFit(
        NEEDS_WINDOW,
        f"{too_large} The instructions, tool menu, profile and summary alone take "
        f"{sizes.before_current_turn:,}; {held_free}. There is no earlier turn to "
        "summarise: the fixed parts are too large for this window.",
        sizes,
    )


# ---------- the two public functions ----------


def build(
    entries: Sequence["Entry"],
    *,
    instructions: str,
    tools: list[dict] | None,
    profile: str = "",
    settings: Settings,
    snapshots: Mapping[int, str] | None = None,
    pictures: Pictures | None = None,
    result_lines: Mapping[int, str] | None = None,
    day_hints: DayHints | None = None,
    reply_hint: tuple[str, str] | None = None,
) -> Request | DoesNotFit:
    """The request for the model's next call, or why there can not be one.

    `entries` are the thread's entries in order, as `record.entries` returns them: all
    of them, or everything after the latest summary's reach (the result is the same).
    `instructions` is the one instruction text, date included. `tools` is the menu,
    passed through untouched. `profile` is the block of durable facts about the user
    (may be empty). `snapshots` holds, by entry id, what was on the screen and shown as
    the model reads it (`agent.snapshot.texts`): before a user message's text, a blank
    line between; after a result, in full or in short form, a blank line between. It is
    never part of the stored entry.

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

    `day_hints` prefixes an earlier user message with its local date and a key
    for relative dates in its text. Give the same hints to `plan_summary`.
    `reply_hint` is a turn ID and a delivery instruction. It follows that
    message only and counts against the request budget without entering history.

    The instructions, the menu, the profile and whether the model sees pictures are
    arguments, not record: if a caller passes different ones on the next call, the
    request changes from that point on and the builder can not know. Keep them fixed
    for as long as a thread should be read without re-reading.

    Check `result.fits`: a `Request` goes to the gateway (`result.messages`,
    `result.tools`) once its `waiting_on` is empty; a `DoesNotFit` says what has to
    happen first (`result.needs`).
    """
    layout = _lay_out(
        entries,
        instructions,
        profile,
        settings,
        snapshots or {},
        pictures,
        result_lines or {},
        day_hints,
        reply_hint,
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


def plan_summary(
    entries: Sequence["Entry"],
    *,
    instructions: str,
    tools: list[dict] | None,
    profile: str = "",
    settings: Settings,
    snapshots: Mapping[int, str] | None = None,
    pictures: Pictures | None = None,
    result_lines: Mapping[int, str] | None = None,
    day_hints: DayHints | None = None,
) -> SummaryPlan | None:
    """Which leading turns a summary should cover, or None when none is due.

    A summary is due when the part before the current turn (instructions, menu,
    profile, earlier summary, earlier turns) is larger than `summarise_above`. The plan
    covers as few of the oldest turns as bring that part down to `summarise_down_to`,
    counting `summary_allowance` for the text still to be written; if no cut gets
    there, it covers every turn before the current one.

    The cut is always where a turn begins, so a request and its result are never on
    opposite sides of it, and the current turn is never covered. None is also the
    answer when there is no earlier turn to cover.

    This only chooses the range. Writing the text is a model call; recording it is
    `record.append_note(thread, turn, "summary", {"text": ..., "through": plan.through})`.
    """
    layout = _lay_out(
        entries,
        instructions,
        profile,
        settings,
        snapshots or {},
        pictures,
        result_lines or {},
        day_hints,
    )
    sizes, sized = _measure(layout, tools, settings)
    if sizes.before_current_turn <= settings.summarise_above:
        return None
    starts = layout.turn_starts
    fixed = (
        sizes.instructions + sizes.tools + sizes.profile + settings.summary_allowance
    )
    kept = sum(sized[starts[0] : starts[-1]]) if starts else 0.0
    for turn in range(1, len(starts)):  # cut where turn number `turn` begins
        kept -= sum(sized[starts[turn - 1] : starts[turn]])
        cut = layout.turn_entry_starts[turn]
        after = fixed + ceil(kept)
        reaches = after <= settings.summarise_down_to
        if (reaches or turn == len(starts) - 1) and not _splits_a_request(entries, cut):
            through = entries[cut - 1].id
            return SummaryPlan(
                through=through,
                entries=tuple(e for e in entries if layout.covered < e.id <= through),
                previous_summary=(
                    layout.summary.payload["data"]["text"] if layout.summary else ""
                ),
                before=sizes.before_current_turn,
                after=after,
                reaches_target=reaches,
            )
    return None
