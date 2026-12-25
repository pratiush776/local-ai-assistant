"""Mail as an app the island holds (`assistant.app_view`): its words for the model
(`APP`) and what it offers the page (`PROVIDER`, `assistant.apps.PROVIDERS["mail"]`).

Its items are emails (whole conversations, each by its Gmail thread id), its tabs the
newest, the unread and the starred emails (`TABS`), and the person can search it. Its
last tab holds the person's drafts (`DRAFTS`), kept on this Mac (`tools.mail`), not in
Gmail: read without the mailbox, newest change first, each the person's own text,
opened, edited or deleted by hand (`Provider.act`) with the draft tools' checks, and
sent by the person's own hand through Gmail (`_send`; no tool of the model sends). Its
lists are read from the copy of the mailbox kept on this Mac (`assistant.mail_copy`):
a tab's list from the copy while it holds that list, `BATCH` emails at a time; past the
copy's end, and any search, from Gmail, whose emails are then added to the copy. An
email is read the same way, and opened with its text. Its rows and its open email are
text written by others. With neither the person's Gmail nor the demo mailbox to read,
it refuses (`app_view.NotConnected`); Gmail not reached, `app_view.Unreachable`. Its
tools are Gmail's (`mcp.shapers.gmail`, which writes its rows and its open email from
Google's answers).
"""

import concurrent.futures
import fcntl
import hashlib
import logging
import re
import secrets
import sqlite3
import threading
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager
from contextvars import copy_context
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from assistant import app_view, mail_copy
from assistant.agent import security
from assistant.context import builder
from assistant.tools import mail, store
from assistant.tools.tool import Failure, ToolResult

log = logging.getLogger(__name__)

LIST_TOOL = "find_emails"
OPEN_TOOL = "read_email"
KIND = "mail"
BATCH = 25  # emails a list gives at a time

# The tabs along the top of the list, in order: each one's id, its label, and the
# `find_emails` arguments that make its list (the copy keeps each, `mail_copy.LISTS`).
TABS = {
    "all": ("All", {}),
    "unread": ("Unread", {"which": "unread"}),
    "starred": ("Starred", {"which": "starred"}),
}
# What each tab's list is called (`Listed.what`, and the label the model is told).
LABELS = {
    "all": "newest emails",
    "unread": "unread emails",
    "starred": "starred emails",
}
SEARCHED = 'emails matching "{q}"'

# The tab of the person's drafts, after the tabs of emails: its id, its label, and what
# its list is called. A draft's ref is `tools.mail.draft_ref`'s, ``draft-<id>``.
DRAFTS = "drafts"
DRAFTS_TAB = "Drafts"
DRAFTS_LABEL = "drafts"
DRAFT_KIND = mail.DRAFT
_DRAFT_ID = re.compile(r"draft-([1-9][0-9]*)")
# The changes by hand of a draft, and the fields an edit or a send gives
# (`Provider.act`); the person's answer to Gmail's own confirmation of a send.
EDIT = "edit"
DELETE = "delete"
SEND = "send"
SEND_ANSWER = "send_answer"
ACKNOWLEDGE_SEND = "acknowledge_send"
# The Gmail call a send makes (`mcp/definitions/gmail.json`): only `_send` makes it.
SEND_CALL = "send_message"
DRAFT_FIELDS = ("to", "subject", "body")
PREVIEW_CHARS = 120  # the first words of a draft's text its row shows, at most

# What the model reads of the Drafts tab on the screen (`agent.snapshot.render`):
# provisional, to be sampled on the model. The rows' numbers are their places on the
# list, and the draft tools take a draft's id: the tail says what gives that (an open
# draft's text, `tools.mail.block`).
DRAFTS_HEAD = (
    "Mail is open on the screen. The user is looking at their drafts ({count}, most "
    "recently changed first):"
)
DRAFTS_TAIL = (
    "The user can see this list: if they asked you to read it out, say all of it from "
    "here; else do not. A draft can be opened, changed or "
    "thrown away by its number."
)
DRAFTS_EMPTY = "Mail is open on the screen. Its list ({what}) is empty."
# After a draft open on the screen, its text as `list_drafts` gives it (`tools.mail.block`).
OPEN_DRAFT_TAIL = (
    "The user can see this draft. Answer questions about it from this text."
)
# The line after the result of `draft_email` or `update_draft` in a chat turn, as the
# open item's line (`agent.snapshot.OPEN_ALONE`) says it.
OPENED_DRAFT = "This draft is open on the screen."
# The turn's answer when `list_drafts` showed the Drafts tab (the result's ``answer``,
# as `find_emails`' latest emails): a list cut at `BATCH` says how many there are.
LISTED_DRAFTS = "Here are your {count}."
LISTED_DRAFT = "Here is your draft."
LISTED_DRAFTS_CUT = "You have {count}. Showing the first {shown}."

# The lines around the rows and around the open email's text as the model reads them,
# kept in the request builder where it has always been (`context.builder`): sampled
# wording, except `ROWS_TAIL`, which is not sampled.
ROWS_HEAD = builder.ROWS_HEAD
ROWS_TAIL = builder.ROWS_TAIL
OPEN_EMAIL_HEAD = builder.OPEN_EMAIL_HEAD
OPEN_EMAIL_TAIL = builder.OPEN_EMAIL_TAIL

# A cursor of the provider's (`app_view.Listed.next`): `COPIED` and, as JSON, the place
# of the last email given in the copy's order (`mail_copy.place`) and the position of
# the next one; `PAST` and the position of the next one: the batch after the copy's
# end, from Gmail; `GMAIL`, how many emails come before the next page, ":" and Google's
# page token: the next page of a list read from Gmail. Each carries the position the
# next batch starts at, so positions never repeat within one listing.
COPIED = "c"
PAST = "e"
GMAIL = "g"


# The words of the Drafts tab for the model: the person's own text, not fenced. In a
# chat turn `list_drafts` shows the tab (`receipt`), and `draft_email` and
# `update_draft` open the draft they wrote (`opened_draft`), their results holding its
# text (`App.opened_by`).
DRAFTS_WORDS = app_view.App(
    name="mail",
    title="Mail",
    noun="draft",
    nouns="drafts",
    list_tool=mail.list_drafts.name,
    tabs={},
    rows_head=DRAFTS_HEAD,
    rows_tail=DRAFTS_TAIL,
    outside_text=False,
    empty=DRAFTS_EMPTY,
    open_tail=OPEN_DRAFT_TAIL,
    opened_by=(mail.draft_email.name, mail.update_draft.name),
)

APP = app_view.App(
    name="mail",
    title="Mail",
    noun="email",
    nouns="emails",
    list_tool=LIST_TOOL,
    tabs={tab: label for tab, (label, _) in TABS.items()},
    rows_head=ROWS_HEAD,
    rows_tail=ROWS_TAIL,
    outside_text=True,
    open_tool=OPEN_TOOL,
    open_head=OPEN_EMAIL_HEAD,
    open_tail=OPEN_EMAIL_TAIL,
    lists={DRAFTS: DRAFTS_WORDS},
)


class Provider:
    """Mail's items for the page and the conversation (`app_view.Provider`): the
    emails, and on the Drafts tab the drafts, which alone are changed by hand (edited,
    deleted, or sent)."""

    app = APP.name
    title = APP.title
    kinds = (KIND, DRAFT_KIND)
    search = True
    actions = (EDIT, DELETE, SEND, SEND_ANSWER, ACKNOWLEDGE_SEND)
    opens = True

    def __init__(self) -> None:
        self.tabs = {**APP.tabs, DRAFTS: DRAFTS_TAB}
        self.labels = {**LABELS, DRAFTS: DRAFTS_LABEL}

    def list(
        self, tab: str | None, q: str | None, cursor: str | None
    ) -> app_view.Listed:
        """One batch of a tab's list or of the person's search `q`: from the copy
        while it holds that list (by the place of the last email given, so an email
        added or removed before it shifts nothing), past its end and for a search from
        Gmail. The Drafts tab's from the drafts kept on this Mac (`_drafts`)."""
        if q is None and tab == DRAFTS:
            return _drafts(cursor)
        door = _door()
        if q is not None:
            return _from_gmail(door, _search_words(q), cursor, SEARCHED.format(q=q))
        if tab is None or tab not in TABS:
            raise app_view.BadRequest("tab")
        what = self.labels[tab]
        query = door.lists[tab]
        if cursor is not None and cursor.startswith(PAST):
            return _past_the_copy(door, query, what, _past(cursor))
        if cursor is not None and not cursor.startswith(COPIED):
            return _from_gmail(door, query, cursor, what)
        after, first = _copied(cursor)
        found, kept = mail_copy.listed(door, tab, after, BATCH + 1)
        if not kept:  # the copy does not hold this list: Gmail's
            if cursor is not None:
                raise app_view.BadRequest("cursor")
            return _from_gmail(door, query, None, what)
        batch = found[:BATCH]
        following: str | None = None
        if len(found) > BATCH:
            place = mail_copy.place(batch[-1])
            following = COPIED + app_view.cursor(place, first + len(batch))
        elif kept >= mail_copy.WINDOW:  # Gmail's list goes on past a full window
            following = f"{PAST}{first + len(batch)}"
        return app_view.Listed(_items(batch), following, what, first=first)

    def get(
        self,
        ids: Sequence[str],
        what: app_view.What | None = None,
        *,
        fetch: bool = True,
    ) -> dict[str, app_view.Item]:
        """The emails still there, by id: from the copy; with `fetch`, one it lacks
        fetched from Gmail once (and kept), left out when Gmail no longer has it;
        without, left out. `what` (the list they are of) changes nothing here. The
        drafts among `ids` are read from this Mac, without the mailbox."""
        drafts = {id: _draft_item(row) for id, row in _stored(ids).items()}
        emails = [id for id in ids if _draft_id(id) is None]
        if not emails:
            return drafts
        door = _door()
        found = mail_copy.summaries(door, emails)
        for id in emails if fetch else ():
            if id in found:
                continue
            fetched = mail_copy.fetched(door, id)
            if isinstance(fetched, ToolResult):
                if mail_copy.NOT_FOUND in fetched:
                    continue
                raise app_view.Unreachable(str(fetched))
            if fetched.get("messages"):
                found[id] = fetched
        answered = _answered()
        return {
            **{id: _item(summary, answered) for id, summary in found.items()},
            **drafts,
        }

    def open(self, id: str) -> dict | None:
        """The email `id` opened: its subject and messages as the page shows them, the
        drafts that answer it (``"drafts"``, oldest first, each as a draft opened shows
        it, `_draft_page`), and its text as the model reads it (``"text"``, without the
        drafts); a draft, `_opened_draft`."""
        if _draft_id(id) is not None:
            return _opened_draft(id)
        door = _door()
        found = mail_copy.fetched(door, id)
        if isinstance(found, ToolResult):
            if mail_copy.NOT_FOUND in found:
                raise app_view.NotFound(id)
            raise app_view.Unreachable(str(found))
        from assistant.mcp.shapers import gmail  # Google's answers: not at import

        return {**gmail.opened(found, door.server), "drafts": _answering(id)}

    def act(
        self,
        id: str,
        action: str,
        text: str | None = None,
        fields: dict[str, str] | None = None,
        items: Sequence[str] | None = None,
    ) -> Sequence[app_view.Ref] | app_view.Asks:
        """Edit a draft ("edit", with its `fields` ``to``, ``subject`` and ``body``,
        all three), delete it ("delete"), or send it (`_send`, with its `fields` as the
        person saw them; it may wait on Gmail's own confirmation, which the person
        answers with "send_answer", `text` the question's id: `_answer_send`); an
        email takes none (`BadRequest` "action"). An edit keeps
        the conversation the draft answers, unless its subject changes to one that is
        not the conversation's (`kept_link`): the draft is then a new email. An edit is
        checked by `update_draft`'s own checks (`tools.mail`): an address that is none
        (`BadRequest` "to"), an empty subject or text ("subject", "body"), the draft as
        it reads already ("unchanged"); `fields` that are not those three strings is
        "fields". Made, it moves the draft to the top of its list, as `update_draft`
        does. The page includes the original fields from the start of the edit
        (before_to, before_subject, before_body) or delete confirmation (to,
        subject, body). Refused if the draft changed since then or between
        its read here and the write
        (`Conflict` "changed"); `NotFound` when it is gone; an edit or a delete while
        a send of it runs or waits on the person's answer (`Conflict` "sending").
        After an uncertain send, "acknowledge_send" with the open draft's
        "unconfirmed" attempt id in `text` releases that draft for manual action."""
        did = _draft_id(id)
        if action not in self.actions or did is None:
            raise app_view.BadRequest("action")
        if action == SEND_ANSWER:
            return _answer_send(did, text, fields)
        row = _stored([id]).get(id)
        if row is None:
            raise app_view.NotFound(id)
        if action == ACKNOWLEDGE_SEND:
            return _acknowledge(row, text)
        _check_available(row)
        if action == SEND:
            return _send(id, did, row, fields)
        with _SENDING_LOCK:
            if did in _SENDING:  # sent now, or waiting on the person's answer: held
                raise app_view.Conflict("sending")
        # Compare the values the person started with, not only the values
        # on disk when Save arrived. Keep the check atomic through the write,
        # even when two changes have the same timestamp.
        stored = (row["recipient"], row["subject"], row["body"])
        match = (
            "WHERE id=? AND changed IS ? AND send_attempt IS NULL "
            "AND recipient IS ? AND subject IS ? AND body IS ? AND reply_to IS ?"
        )
        target = (did, row["changed"], *stored, row["reply_to"])
        if action == DELETE:
            if fields is not None and _draft_fields(fields) != stored:
                raise app_view.Conflict("changed")
            with store.connect() as conn:
                gone = conn.execute(f"DELETE FROM drafts {match}", target).rowcount
            if not gone:
                _not_written(id)
            return [mail.draft_ref(did)]
        if isinstance(fields, dict) and any(k.startswith("before_") for k in fields):
            fields = fields.copy()
            before = tuple(fields.pop("before_" + name, None) for name in DRAFT_FIELDS)
            if None in before:
                raise app_view.BadRequest("fields")
            if before != stored:
                raise app_view.Conflict("changed")
        to, subject, body = _draft_fields(fields)
        try:
            mail._address(to)
        except Failure:
            raise app_view.BadRequest("to") from None
        try:
            mail._filled(subject, body)
        except Failure:
            empty = "subject" if not subject.strip() else "body"
            raise app_view.BadRequest(empty) from None
        try:
            _, columns, _ = mail._change(did, to, subject, body)
        except Failure:  # the checks above passed: it reads that way, or it is gone
            if not _stored([id]):
                raise app_view.NotFound(id) from None
            raise app_view.BadRequest("unchanged") from None
        if "subject" in columns:
            columns["reply_to"] = kept_link(row["reply_to"], columns["subject"])
        with store.connect() as conn:
            written = conn.execute(
                f"UPDATE drafts SET {', '.join(f'{c}=?' for c in columns)} {match}",
                [*columns.values(), *target],
            ).rowcount
        if not written:
            _not_written(id)
        return [mail.draft_ref(did)]


PROVIDER = Provider()


# A number the model may give as a reply's `reply_to`: an email's place on the list its
# reply was written from, as `read_email`'s `number` is.
_LIST_NUMBER = re.compile(r"[1-9][0-9]{0,2}")
# The starts of a subject that make it a reply or a forward ("Re: Fwd: Plans").
_SUBJECT_START = re.compile(r"^\s*((re|fwd?)\s*:\s*)+", re.IGNORECASE)


def reply_link(to: str, subject: str, given: str | None) -> str | None:
    """The Gmail conversation a draft to `to` about `subject` answers, decided by code
    from what the chat's turn has in front of it (`snapshot.in_view`), read from the
    copy of the mailbox alone; None for a new email, and outside a turn's request.

    `given` (the model's ``reply_to``) is taken when it is a conversation the copy
    holds, or a list number, only when the recipient sent a message there and
    any explicit reply subject agrees. Otherwise the
    conversations in view are searched, group by group (the email open on the screen,
    the ones the turn opened, the rows of the list): the first group holding a
    conversation one of whose senders is `to`'s address decides. One there is the
    answer; several, the one whose subject is the draft's (without "Re:" and "Fwd:",
    in any case), when exactly one is; else None."""
    from assistant.agent import snapshot  # it reads the apps: not at import

    if snapshot.running() is None:
        return None
    door = mail_copy.door()
    if door is None or not door.signed_in():
        return None
    wanted = set(security.addresses(to))
    if not wanted:
        return None
    about = _plain_subject(subject)

    def matches(summary: dict) -> bool:
        # A model-supplied id can be real but belong to a different conversation.
        return bool(wanted & _senders(summary)) and (
            not _SUBJECT_START.match(subject)
            or _plain_subject(_subject_of(summary)) == about
        )

    if given:
        if _LIST_NUMBER.fullmatch(given.strip()):
            ref = snapshot.resolve(snapshot.numbered_list(KIND), int(given), KIND)
            given = None if ref is None else ref.id
        if given is not None:
            summary = mail_copy.summaries(door, [given]).get(given)
            if summary and matches(summary):
                return given
    for group in snapshot.in_view(KIND):
        held = mail_copy.summaries(door, [ref.id for ref in group])
        from_them = [
            (ref.id, held[ref.id])
            for ref in group
            if ref.id in held and matches(held[ref.id])
        ]
        if len(from_them) > 1:
            from_them = [
                (id, summary)
                for id, summary in from_them
                if _plain_subject(_subject_of(summary)) == about
            ]
            return from_them[0][0] if len(from_them) == 1 else None
        if from_them:
            return from_them[0][0]
    return None


@dataclass(frozen=True)
class Answered:
    """The email a reply answers: its conversation's id, who it goes to, and the
    reply's subject."""

    id: str
    sender: str | None
    subject: str


def answered(id: str) -> Answered | None:
    """The kept email `id` as a reply answers it: to the newest message's sender that
    is not the user. None when the copy of the mailbox does not hold it."""
    door = mail_copy.door()
    if door is None or not door.signed_in():
        return None
    summary = mail_copy.summaries(door, [id]).get(id)
    if summary is None:
        return None
    others = [
        address
        for message in summary.get("messages") or []
        if isinstance(message, dict) and "SENT" not in (message.get("labelIds") or [])
        for address in security.addresses(str(message.get("sender") or ""))
        if address != security.OWNER.lower()
    ]
    subject = f"Re: {reply_subject(_subject_of(summary))}".strip()
    return Answered(id, others[-1] if others else None, subject)


def kept_link(reply_to: str | None, subject: str) -> str | None:
    """The conversation a draft linked to `reply_to` answers once its subject is
    `subject`: `reply_to` while `subject` is the conversation's (`_held_subject`),
    compared without "Re:", "Fwd:" and "Fw:", in one case, as `reply_link` does;
    None (a new email, as in Gmail) when it is another. A conversation whose subject
    the copy can not give now keeps its link."""
    if not reply_to:
        return None
    held = _held_subject(str(reply_to))
    if held is None or _plain_subject(held) == _plain_subject(subject):
        return reply_to
    return None


def _senders(summary: dict) -> set[str]:
    """The addresses that sent a message of the conversation `summary`, as the copy
    holds it (every message when its text is kept, else the newest)."""
    return {
        address
        for message in summary.get("messages") or []
        if isinstance(message, dict)
        for address in security.addresses(str(message.get("sender") or ""))
    }


def _subject_of(summary: dict) -> str:
    """The subject of the conversation `summary`: its first message's the copy holds."""
    messages = [m for m in summary.get("messages") or [] if isinstance(m, dict)]
    return str(messages[0].get("subject") or "") if messages else ""


def reply_subject(subject: str) -> str:
    """The conversation's subject without reply/forward prefixes, preserving case."""
    return " ".join(_SUBJECT_START.sub("", subject).split())


def _plain_subject(subject: str) -> str:
    """`subject` without its "Re:" and "Fwd:" starts, in one case, its spaces squeezed."""
    return reply_subject(subject).casefold()


# The drafts being sent now: a second send of one is refused while the first runs.
_SENDING: set[int] = set()
# The sends waiting on the person's answer to Gmail's own confirmation, by draft id
# (`_send`, `_answer_send`): the question, the send's `hub.HandCall`, its outcome, and
# the draft and sign-in as they were when the person pressed Send.
_ASKED: dict[
    int, tuple[app_view.Asks, Any, concurrent.futures.Future, sqlite3.Row, str]
] = {}
_SENDING_LOCK = threading.Lock()

# Said to the person once, after a send whose Gmail is marked to ask its own
# confirmation went without asking (`_sent`).
UNASKED_NOTE = (
    "Sent. Gmail didn't ask to confirm this time, so Splash will ask you itself before "
    "the next send."
)


def _lease(attempt: str) -> Path:
    """One empty file per live call, named without putting the token in paths."""
    key = hashlib.sha256(attempt.encode()).hexdigest()
    return store.DB_PATH.resolve().with_name(f".mail-send-{key}.lock")


def _active(row: sqlite3.Row) -> bool:
    """The reservation is durable, the OS lock is gone if its owner crashed."""
    if store.in_memory():
        return row["id"] in _SENDING
    try:
        with _lease(row["send_attempt"]).open("rb") as lease:
            fcntl.flock(lease, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        pass  # a finished call with no definite answer
    except OSError:
        return True  # in use, or could not verify the owner stopped
    return False


def _check_available(row: sqlite3.Row) -> None:
    if row["send_attempt"] is not None:
        raise app_view.Conflict("sending" if _active(row) else "unconfirmed")


def _release(did: int, attempt: str) -> None:
    """Release this attempt alone, without editing the draft or sending anything."""
    with store.connect() as conn:
        released = conn.execute(
            "UPDATE drafts SET send_attempt=NULL WHERE id=? AND send_attempt=?",
            (did, attempt),
        ).rowcount
    if not released:
        raise app_view.Conflict("changed")


def _acknowledge(row: sqlite3.Row, attempt: str | None) -> list[app_view.Ref]:
    if not attempt:
        raise app_view.BadRequest("text")
    if row["send_attempt"] is None:
        raise app_view.Conflict("changed")
    if _active(row):
        raise app_view.Conflict("sending")
    if row["send_attempt"] != attempt:
        raise app_view.Conflict("changed")
    _release(row["id"], attempt)
    if not store.in_memory():
        _lease(attempt).unlink(missing_ok=True)  # unlocked file left by a crash
    return [mail.draft_ref(row["id"])]


# Holding a send changes the draft's approval version. Use the same exact
# fields at reservation, Gmail confirmation, and receipt, even if an edit
# shared the original timestamp.
_SEND_COLUMNS = ("id", "changed", "recipient", "subject", "body", "reply_to")
_SEND_MATCH = " AND ".join(f"{column} IS ?" for column in _SEND_COLUMNS)


def _send_version(row: sqlite3.Row) -> tuple:
    return tuple(row[column] for column in _SEND_COLUMNS)


@contextmanager
def _reserve(row: sqlite3.Row) -> Iterator[str]:
    """Commit a claim on the exact draft before either kind of Gmail handoff.

    Each attempt owns a unique lock file so cleanup cannot unlink a newer lock.
    Nothing holds SQLite's write lock during Gmail's call or confirmation. If the
    call or the receipt is lost, the claim remains until a manual acknowledgement.
    """
    attempt = secrets.token_urlsafe(24)
    with ExitStack() as live:
        if not store.in_memory():
            path = _lease(attempt)
            lease = live.enter_context(path.open("xb"))
            live.callback(path.unlink, missing_ok=True)
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with store.connect() as conn:
            taken = conn.execute(
                f"UPDATE drafts SET send_attempt=? WHERE send_attempt IS NULL AND {_SEND_MATCH}",
                (attempt, *_send_version(row)),
            ).rowcount
        if not taken:
            _not_written(mail.draft_ref(row["id"]).id)
        yield attempt


def _deliver(
    door: mail_copy.Door, row: sqlite3.Row, arguments: dict, hand: Any, box: str
) -> list:
    with _reserve(row) as attempt:
        try:
            sent = door.call(SEND_CALL, arguments, expected_box=box)
        except mail_copy.MailboxChanged:
            _release(row["id"], attempt)
            raise app_view.Conflict("mailbox_changed") from None
        except Exception:  # noqa: BLE001 — unknown provider outcome, no transport details
            raise app_view.Conflict("unconfirmed") from None
        return _sent(door, row, sent, hand, attempt)


def _send(
    id: str, did: int, row: sqlite3.Row, fields: dict | None
) -> list | app_view.Asks:
    """Send the draft `id` (`did`, stored as `row`) through Gmail, by the person's
    hand: its recipients' addresses, its subject and its plain text; a reply in the
    conversation its ``reply_to`` names (a Gmail conversation id, as the copy of the
    mailbox keys it), sent as ``replyThreadId``. Sent, the draft is deleted (left when
    it changed while it was sent). Never tried twice. Refused, the draft kept and
    nothing sent: `fields` that are not the draft as stored (`Conflict` "changed": the
    person saw another text; "fields" when not the three strings); no address in its
    recipient (`BadRequest` "to") or no text ("body"); no Gmail to send by, or a
    sign-in that can not be read (`NotConnected`); a sign-in that does not permit
    sending (`Conflict` "sign_in"); a send of it already running, or waiting on the
    person's answer (`Conflict` "sending"), or one that ended, or a change, since it
    was read here ("changed"; `NotFound` when it is gone); a reply whose conversation
    Gmail does not hold (`Conflict` "reply"), or could not be looked up
    (`Unreachable`); Gmail refused (`Conflict` "not_sent"). Gmail's outcome not known
    (no answer, an answer with no reason, or one that could not be read): `Conflict`
    "unconfirmed", the draft kept. A refusal that carries Gmail's own words has them as
    its `detail` (`_gmail_said`), for the person alone.

    When Gmail asks its own confirmation of a send (`Door.confirms`), the page asks no
    question of its own before this press: the call is made on a thread of its own
    (`_sending`) as one made on the person's press (`hub.HandCall`), and when Gmail
    asks, its question is given back (`app_view.Asks`) while the call waits, the draft
    held, for the person's answer (`_answer_send`). Else the person answered the page's
    own question before this press, and the call is made here."""
    from assistant.mcp import hub  # the door's own hub and shaper: not at import
    from assistant.mcp.keychain import KeychainProblem
    from assistant.mcp.shapers import gmail

    stored = (row["recipient"], row["subject"], row["body"])
    if _draft_fields(fields) != stored:
        raise app_view.Conflict("changed")
    to = security.addresses(str(row["recipient"]))
    if not to:
        raise app_view.BadRequest("to")
    if not str(row["body"]).strip():
        raise app_view.BadRequest("body")
    door = mail_copy.door()
    if door is None or (box := door.box()) is None:
        raise app_view.NotConnected(APP.name)
    try:
        granted = door.granted()
    except KeychainProblem:
        raise app_view.NotConnected(APP.name) from None
    if granted is not None and not granted & gmail.SEND_SCOPES:
        raise app_view.Conflict("sign_in")
    with _SENDING_LOCK:
        if did in _SENDING:
            raise app_view.Conflict("sending")
        _SENDING.add(did)
    handed = False  # to the thread of the send, which lets the draft go when it ends
    # Claimed, it is read again: a send that ended between the first read and the
    # claim has deleted it, or Splash has changed it.
    try:
        now = _stored([id]).get(id)
        if now is None:
            raise app_view.NotFound(id)
        if _send_version(now) != _send_version(row):
            raise app_view.Conflict("changed")
        arguments = {"to": to, "subject": row["subject"], "body": row["body"]}
        if row["reply_to"]:
            thread = mail_copy.fetched(door, str(row["reply_to"]))
            if isinstance(thread, ToolResult):
                detail = _gmail_said(did, door.server, thread)
                if mail_copy.NOT_FOUND in thread:
                    raise app_view.Conflict("reply", detail=detail)
                raise app_view.Unreachable(str(thread), detail=detail)
            arguments["replyThreadId"] = str(row["reply_to"])
        if not door.confirms(SEND_CALL):
            return _deliver(door, row, arguments, None, box)
        hand = hub.HandCall(door.server, SEND_CALL, f"draft {did}")
        outcome: concurrent.futures.Future = concurrent.futures.Future()
        threading.Thread(
            target=copy_context().run,
            args=(_sending, door, did, row, arguments, hand, outcome, box),
            name=f"send-draft-{did}",
            daemon=True,
        ).start()
        handed = True
        concurrent.futures.wait(
            [outcome, hand.question], return_when=concurrent.futures.FIRST_COMPLETED
        )
        with _SENDING_LOCK:
            if not outcome.done():
                asks = app_view.Asks(
                    secrets.token_urlsafe(12),
                    _one_line(hand.question.result()),
                    None if hand.choices is None else tuple(hand.choices),
                )
                _ASKED[did] = (asks, hand, outcome, row, box)
                return asks
        return outcome.result()  # Gmail answered, or the call failed, before it asked
    finally:
        if not handed:
            with _SENDING_LOCK:
                _SENDING.discard(did)


def _sending(
    door: mail_copy.Door,
    did: int,
    row: sqlite3.Row,
    arguments: dict,
    hand: Any,
    outcome: concurrent.futures.Future,
    box: str,
) -> None:
    """The call of a send whose Gmail asks its own confirmation, on a thread of its
    own, made on the person's press (`hub.by_hand`): the one plain confirmation Gmail
    asks during it is put to the person. Its outcome as `_sent` gives it, in
    `outcome`; ended, the draft is let go of."""
    from assistant.mcp import hub  # the door's own hub: not at import

    try:
        with hub.by_hand(hand):
            sent = _deliver(door, row, arguments, hand, box)
        outcome.set_result(sent)
    except Exception as exc:  # noqa: BLE001 — raised again where the outcome is read
        outcome.set_exception(exc)
    finally:
        with _SENDING_LOCK:
            _ASKED.pop(did, None)
            _SENDING.discard(did)


def _sent(
    door: mail_copy.Door, row: sqlite3.Row, sent: Any, hand: Any, attempt: str
) -> list:
    """What became of the send of the draft `did` (`row`) that Gmail answered with
    `sent`: sent, the draft is deleted (left when it changed meanwhile); else the
    refusal (`_send`). For a send whose Gmail asks its own confirmation (`hand`): Gmail
    asked for something other than one plain yes (`Conflict` "unanswerable"), the
    person did not answer in time ("unanswered") or said no ("declined"). Sent without
    Gmail asking, Gmail is taken not to ask from now on (`Door.stopped_confirming`), so
    the next send asks the page's own question first, and the person is told
    (`UNASKED_NOTE`)."""
    from assistant.mcp import hub  # the door's own hub: not at import

    did = row["id"]
    if isinstance(sent, ToolResult):
        if hand is not None and hand.unanswerable:
            error = app_view.Conflict("unanswerable")
        elif hand is not None and hand.asked and hand.answer.cancelled():
            error = app_view.Conflict("unanswered")
        elif hand is not None and hand.asked and hand.answer.result() is False:
            error = app_view.Conflict("declined")
        elif hub.LIMITED in str(sent):
            error = app_view.Conflict("limited")
        elif hub.may_have_run(door.server, sent):
            raise app_view.Conflict("unconfirmed")  # keep the reservation
        elif hub.NOT_CONNECTED in str(sent):
            error = app_view.NotConnected(APP.name)
        else:
            error = app_view.Conflict(
                "not_sent", detail=_gmail_said(did, door.server, sent)
            )
        _release(did, attempt)
        raise error
    # The hub checks that structured content is a dictionary. An empty or
    # malformed one is not a send receipt. Keep the reservation until the
    # user checks Sent, exactly as for a lost response.
    if (
        not isinstance(sent, dict)
        or not isinstance(sent.get("id"), str)
        or not sent["id"].strip()
    ):
        raise app_view.Conflict("unconfirmed")
    with store.connect() as conn:
        removed = conn.execute(
            f"DELETE FROM drafts WHERE send_attempt=? AND {_SEND_MATCH}",
            (attempt, *_send_version(row)),
        ).rowcount
        if not removed:
            # Gmail accepted the send, but a newer draft must survive the receipt.
            conn.execute(
                "UPDATE drafts SET send_attempt=NULL WHERE id=? AND send_attempt=?",
                (did, attempt),
            )
    if hand is not None and not hand.asked:
        door.stopped_confirming(SEND_CALL)
        return app_view.Noted([mail.draft_ref(did)], UNASKED_NOTE)
    return [mail.draft_ref(did)]


def _answer_send(did: int, asked: str | None, fields: dict | None) -> list:
    """The person's answer to Gmail's own question about the send of the draft `did`
    (`app_view.Asks`, by its id `asked`): `fields` ``{"answer": "send"}`` or
    ``{"answer": "cancel"}``; where Gmail asked a choice among a few options
    (`Asks.choices`), the position of the one picked, in figures (``{"answer": "2"}``;
    a field's value is text), or ``"cancel"``. It is passed to Gmail, and the send ends as `_send`'s does (a no:
    `Conflict` "declined"). An answer other than cancel to a draft that changed or went
    while the question waited is a no (`Conflict` "changed"): Gmail would send the text
    the person no longer sees. Refused: no such question waits, or it was answered
    already (`Conflict` "unanswered"; one not answered in time was declined); an answer
    the question does not take (`BadRequest` "answer")."""
    answer = (fields or {}).get("answer")
    if set(fields or {}) != {"answer"}:
        raise app_view.BadRequest("answer")
    with _SENDING_LOCK:
        waiting = _ASKED.get(did)
        if waiting is None:
            item = mail.draft_ref(did).id
            if row := _stored([item]).get(item):
                _check_available(row)
            raise app_view.Conflict("unanswered")
        if waiting[0].id != asked:
            raise app_view.Conflict("unanswered")
        choices = waiting[0].choices
        if choices is None:
            taken = answer in ("send", "cancel")
        else:
            picked = isinstance(answer, str) and answer.isdecimal()
            taken = (picked and int(answer) < len(choices)) or answer == "cancel"
        if not taken:
            raise app_view.BadRequest("answer")  # the question still waits
        del _ASKED[did]  # answered once
    _, hand, outcome, row, box = waiting
    now = _stored([mail.draft_ref(did).id]).get(mail.draft_ref(did).id)
    current = mail_copy.door()
    switched = current is None or current.box() != box
    changed = now is None or _send_version(now) != _send_version(row) or switched
    said: bool | int = False
    if answer != "cancel" and not changed:
        said = True if choices is None else int(answer)
    try:
        hand.answer.set_result(said)
    except concurrent.futures.InvalidStateError:
        pass  # not answered in time: declined, as the outcome says
    try:
        return outcome.result()
    except app_view.Conflict as refused:
        if answer != "cancel" and changed and refused.args[0] == "declined":
            raise app_view.Conflict(
                "mailbox_changed" if switched else "changed"
            ) from None
        raise


DETAIL_MOST = 300  # characters of Gmail's words shown to the person


def _one_line(said: str) -> str:
    """Words of Gmail's as one line for the person: spaces squeezed, control
    characters taken out, at most `DETAIL_MOST` characters."""
    line = " ".join(said.split())
    line = "".join(c for c in line if not (ord(c) < 32 or 127 <= ord(c) < 160))
    return line.strip()[:DETAIL_MOST]


def _gmail_said(did: int, server: str, failed: ToolResult) -> str | None:
    """Gmail's own words in the `failed` answer to a call a send of the draft `did`
    made (`hub.server_said`), as one line for the person (`_one_line`). Logged with the
    draft's id. None when the words are not Gmail's, or none are left. They are text
    from outside: they go to the page alone, never into the chat or to the model."""
    from assistant.mcp import hub  # the door's own hub: not at import

    said = hub.server_said(server, failed)
    if said is None:
        return None
    line = _one_line(said)
    if not line:
        return None
    log.warning("draft %s was not sent; Gmail said: %s", did, line)
    return line


def _draft_id(id: str) -> int | None:
    """The stored id of the draft `id` names (``draft-42``); None when it names none."""
    found = _DRAFT_ID.fullmatch(id)
    return int(found[1]) if found else None


def _stored(ids: Sequence[str]) -> dict[str, sqlite3.Row]:
    """The drafts of `ids` (refs' ids) still there, by the id given."""
    wanted = {id: did for id in ids if (did := _draft_id(id)) is not None}
    if not wanted:
        return {}
    store.ensure_ready()
    with store.connect() as conn:
        found = conn.execute(
            "SELECT id,recipient,subject,body,reply_to,changed,send_attempt FROM drafts "
            f"WHERE id IN ({','.join('?' * len(wanted))})",
            list(wanted.values()),
        ).fetchall()
    by_id = {row["id"]: row for row in found}
    return {id: by_id[did] for id, did in wanted.items() if did in by_id}


def _when(changed: object, *, page: bool) -> str:
    """When a draft was changed (its stored moment), as Mail's rows write a message's
    date: for the page ("9:27 AM", "Yesterday") or for the model ("today 09:27")."""
    from assistant.mcp.shapers import gmail  # Google's answers: not at import

    said = {"date": str(changed)}
    return gmail._page_when(said) if page else gmail._when(said)


def _draft_item(row) -> app_view.Item:
    """A stored draft as the Drafts tab shows it: whom it is to, its subject, the first
    words of its text and when it was changed; its line for the model is
    `sam@example.org | Saturday | changed today 09:27`. Its text is the person's own."""
    to = " ".join(str(row["recipient"]).split())
    subject = " ".join(str(row["subject"]).split())
    fields = {
        "to": to,
        "subject": subject,
        "preview": " ".join(str(row["body"]).split())[:PREVIEW_CHARS],
        "when": _when(row["changed"], page=True),
    }
    line = f"{to} | {subject} | changed {_when(row['changed'], page=False)}"
    return app_view.Item(mail.draft_ref(row["id"]), fields, line)


def _drafts(cursor: str | None) -> app_view.Listed:
    """One batch of the Drafts tab: the drafts, newest change first (a tie: the newest
    id first), from the cursor's place on, `BATCH` at a time."""
    after, first = app_view.place(cursor, (str, int))
    store.ensure_ready()
    found = mail.drafts()
    if after is not None:
        found = [row for row in found if (str(row["changed"]), row["id"]) < after]
    batch = found[:BATCH]
    following = None
    if len(found) > BATCH:
        last = batch[-1]
        place = (str(last["changed"]), last["id"])
        following = app_view.cursor(place, first + len(batch))
    return app_view.Listed(
        tuple(_draft_item(row) for row in batch), following, DRAFTS_LABEL, first=first
    )


def _drafts_what() -> app_view.What:
    return app_view.What(DRAFTS, None, DRAFTS_LABEL)


def receipt() -> ToolResult:
    """What `list_drafts` tells the model in a chat turn: how many drafts the Drafts
    tab shows (`app_view.SHOWN`: how many there are too, when its first batch is cut
    at `BATCH`), with one line that says so to the person (``data["answer"]``) and the
    tab shown to them (``data["shown"]``). With none, `tools.mail.NO_DRAFTS` and the tab
    shown empty."""
    store.ensure_ready()
    found = mail.drafts()
    rows = found[:BATCH]
    shown = {
        "app": APP.name,
        "what": _drafts_what(),
        "rows": [(mail.draft_ref(row["id"]), n) for n, row in enumerate(rows, 1)],
        "open": None,
    }
    if not found:
        return ToolResult(mail.NO_DRAFTS, data={"shown": shown})
    count, total = len(rows), len(found)
    if total > count:
        answer = LISTED_DRAFTS_CUT.format(count=DRAFTS_WORDS.count(total), shown=count)
    elif count == 1:
        answer = LISTED_DRAFT
    else:
        answer = LISTED_DRAFTS.format(count=DRAFTS_WORDS.count(count))
    return ToolResult(
        DRAFTS_WORDS.shown(count, DRAFTS_LABEL, total),
        data={"answer": answer, "shown": shown},
    )


def opened_draft(said: str, draft_id: int) -> ToolResult:
    """The result of `draft_email` or `update_draft` in a chat turn: what it says
    (`said`, holding the draft's text) and `OPENED_DRAFT`, with the draft `draft_id`
    open on the Drafts tab (``data["shown"]``; no rows: going back reads the tab's
    first batch), named as the one written (``data["changed"]``)."""
    shown = {
        "app": APP.name,
        "what": _drafts_what(),
        "rows": [],
        "open": mail.draft_ref(draft_id),
    }
    changed = [mail.draft_ref(draft_id)]
    return ToolResult(
        f"{said}\n\n{OPENED_DRAFT}", data={"shown": shown, "changed": changed}
    )


def _opened_draft(id: str) -> dict:
    """The draft `id` opened, as the page shows it (`_draft_page`); its text as the
    model reads it (``"text"``) is `list_drafts`' block of it. `NotFound` when it is
    gone."""
    row = _stored([id]).get(id)
    if row is None:
        raise app_view.NotFound(id)
    return {**_draft_page(row), "text": mail.block(row)}


def _draft_page(row) -> dict:
    """A stored draft as the page shows it opened: whom it is to, its subject, its
    text, when it was changed, for a reply the conversation it answers (its ref, and
    its subject as the copy holds it, `_held_subject`), and whether Gmail asks its own
    confirmation of its send (`confirms`, `Door.confirms`: the page then asks none of
    its own before the press)."""
    reply = None
    if row["reply_to"]:
        email_id = str(row["reply_to"])
        reply = {
            "ref": app_view.Ref(KIND, email_id).page(),
            "subject": _held_subject(email_id),
        }
    door = mail_copy.door()
    status = {}
    if attempt := row["send_attempt"]:
        status = {"sending": True} if _active(row) else {"unconfirmed": attempt}
    return {
        **status,
        "ref": mail.draft_ref(row["id"]).page(),
        "to": row["recipient"],
        "subject": row["subject"],
        "body": row["body"],
        "when": _when(row["changed"], page=True),
        "reply": reply,
        "confirms": door is not None and door.confirms(SEND_CALL),
    }


def _answering(email_id: str) -> list[dict]:
    """The drafts that answer the conversation `email_id`, oldest first (in the order
    they were written), each as the page shows it opened (`_draft_page`)."""
    store.ensure_ready()
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT id,recipient,subject,body,reply_to,changed,send_attempt FROM drafts "
            "WHERE reply_to=? ORDER BY id",
            (email_id,),
        ).fetchall()
    return [_draft_page(row) for row in rows]


def _answered() -> set[str]:
    """The conversations a draft answers, by id."""
    store.ensure_ready()
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT DISTINCT reply_to FROM drafts WHERE reply_to IS NOT NULL"
        ).fetchall()
    return {str(row[0]) for row in rows}


def _held_subject(email_id: str) -> str | None:
    """The subject of the conversation `email_id` (its first message's, as an email
    opened shows it) as the copy of the mailbox holds it, read with no call to Gmail;
    None when the mailbox may not be read now, or the copy does not hold it."""
    from assistant.mcp.shapers import gmail  # Google's answers: not at import

    door = mail_copy.door()
    if door is None or not door.signed_in():
        return None
    held = mail_copy.summaries(door, [email_id]).get(email_id)
    if held is None:
        return None
    messages = [m for m in held.get("messages") or [] if isinstance(m, dict)]
    return gmail._subject(messages[0]) if messages else None


def _draft_fields(fields: dict[str, str] | None) -> tuple[str, str, str]:
    """An edit's ``to``, ``subject`` and ``body``: exactly those three, each a string;
    any other `fields` is a `BadRequest` ("fields")."""
    if not isinstance(fields, dict) or set(fields) != set(DRAFT_FIELDS):
        raise app_view.BadRequest("fields")
    if not all(isinstance(fields[name], str) for name in DRAFT_FIELDS):
        raise app_view.BadRequest("fields")
    return fields["to"], fields["subject"], fields["body"]


def _not_written(id: str) -> None:
    """A change by hand wrote nothing: the draft is gone (`NotFound`), or it changed
    since it was read here (`Conflict` "changed")."""
    row = _stored([id]).get(id)
    if row is None:
        raise app_view.NotFound(id)
    _check_available(row)
    raise app_view.Conflict("changed")


def _door() -> mail_copy.Door:
    """The Gmail door to read by; `app_view.NotConnected` when there is none, or the
    mailbox may not be read now (signed out)."""
    door = mail_copy.door()
    if door is None or not door.signed_in():
        raise app_view.NotConnected(APP.name)
    return door


def _search_words(q: str) -> str:
    """Google's search words for the person's own words `q`."""
    from assistant.mcp.shapers import gmail  # Google's answers: not at import

    return gmail.search_words(q)


def _item(summary: dict, answered: set[str]) -> app_view.Item:
    """A conversation as Mail's list shows it (`gmail.item`), its row marked
    ``draft`` when a draft answers it (its id one of `answered`); its line for the
    model is `gmail.item`'s."""
    from assistant.mcp.shapers import gmail  # Google's answers: not at import

    item = gmail.item(summary)
    return replace(item, fields={**item.fields, "draft": item.ref.id in answered})


def _items(found: list[dict]) -> tuple[app_view.Item, ...]:
    answered = _answered()
    return tuple(_item(summary, answered) for summary in found)


def _copied(cursor: str | None) -> tuple[tuple[int, str] | None, int]:
    """The place a `COPIED` cursor holds (None for no cursor) and the position its
    batch starts at. Any other is a `BadRequest` ("cursor")."""
    if cursor is None:
        return None, 1
    return app_view.place(cursor[len(COPIED) :], (int, str))


def _past(cursor: str) -> int:
    """The position a `PAST` cursor's batch starts at."""
    said = cursor[len(PAST) :]
    if not said.isdigit() or int(said) < 1:
        raise app_view.BadRequest("cursor")
    return int(said)


def _gmail_cursor(before: int, token: str | None) -> str | None:
    """The cursor of the Gmail page `token`, which `before` emails come before."""
    return None if token is None else f"{GMAIL}{before}:{token}"


def _from_gmail(
    door: mail_copy.Door, query: str, cursor: str | None, what: str
) -> app_view.Listed:
    """One page of Gmail's search `query` (from the cursor's page token), its emails
    added to the copy."""
    before, token = 0, None
    if cursor is not None:
        counted, colon, token = cursor[len(GMAIL) :].partition(":")
        if not cursor.startswith(GMAIL) or not colon or not token:
            raise app_view.BadRequest("cursor")
        if not counted.isdigit():
            raise app_view.BadRequest("cursor")
        before = int(counted)
    found = mail_copy.search(door, query, BATCH, token)
    if isinstance(found, ToolResult):
        raise app_view.Unreachable(str(found))
    items = _items(mail_copy.threads(found))
    following = _gmail_cursor(before + len(items), mail_copy.token(found))
    return app_view.Listed(items, following, what, first=before + 1)


def _past_the_copy(
    door: mail_copy.Door, query: str, what: str, first: int
) -> app_view.Listed:
    """The batch after the copy's end of the list `query`, from Gmail, its first email
    at position `first`: its pages are walked to the copy's window (Google's page
    token can not be jumped to), then the emails after it given, and added to the
    copy."""
    box = door.box()
    walked: list[dict] = []
    token = None
    while len(walked) < mail_copy.WINDOW:
        page = door.search(query, mail_copy.PAGE, token)
        if isinstance(page, ToolResult):
            raise app_view.Unreachable(str(page))
        walked += mail_copy.threads(page)
        token = mail_copy.token(page)
        if token is None:
            break
    rest = walked[mail_copy.WINDOW :]
    if not rest and token is not None:
        page = door.search(query, BATCH, token)
        if isinstance(page, ToolResult):
            raise app_view.Unreachable(str(page))
        rest = mail_copy.threads(page)
        token = mail_copy.token(page)
    mail_copy.add(door, box, rest)
    following = _gmail_cursor(first - 1 + len(rest), token)
    return app_view.Listed(_items(rest), following, what, first=first)
