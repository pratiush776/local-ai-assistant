"""The copy of the mailbox kept on this Mac: the lists Mail opens on (its tabs, `LISTS`),
each kept in step with Gmail by its own search, and each conversation once, whichever
lists hold it. Mail's lists and emails, and Splash's mail tools, read it.

One table in the app's database (`TABLE`, opened as the tools' tables are,
`tools.store`): a row per conversation, of one mailbox under one sign-in (`mailbox`:
which Gmail, or the demo mailbox, and the sign-in it was read under, `Door.box`), with
Google's summary of it as a search gives it (its newest message: sender, subject, date,
labels; `summary`), when that message was sent (`newest`), its history mark (`mark`:
the newest message's `historyId`, which Gmail moves whenever the conversation changes),
its whole text as `get_thread` gave it once fetched (`thread`, and that text's own
mark, `thread_mark`), its position in each synced list that holds it (`pos_all`,
`pos_unread`, `pos_starred`; none when that list does not), when it was last read
(`read_at`: added by a search, served by id, opened) and the listed mark at which the
sync last fetched its text (`tried_mark`: it failed, was held back, or was kept).

`sync` (no arguments: on the app's timer, and after a change Splash makes) lists the
newest `WINDOW` conversations of each synced list again through the Gmail door (`Door`)
and fetches the text of those that are new or whose mark moved, at most
`TEXTS_PER_RUN` a run, so the first fill trickles in; a text is not fetched again at
the same mark (one that failed, was held back, or came at another mark is fetched when
read), and a run stops after `FAILURES_MOST` failed
texts. At its end a conversation on no list that was not read for `OFF_LIST_SECONDS` is
deleted. One run at a time; it never raises; a run of failing syncs is logged once. A
list of which Google held some conversations back (until the user allows this
assistant to read them) is not kept: it is read from Gmail, which says so. Gmail
refuses a burst of calls (about 28 in 6 s were seen refused), so every call through the
door waits for its turn (`PACE`), and the sync's own calls leave room for the person's.

A search's conversations are added to the copy, on no list (`search`); a text not yet
fetched is fetched when it is read, and kept (`fetched`). Our own changes (`changed`)
update the copy at once. Every write is made under the sign-in the Gmail answer it
keeps was read under, and only while that sign-in is still the one kept
(`_kept_while_signed_in`). `erase` empties it (a sign-out, a sign-in). The door is the
one of the mail tools on the menu now (`door`): the user's own Gmail, or the demo
mailbox (the Gmail double) standing in for it; a row of another mailbox, or of another
sign-in, is never read, and the next sync removes it.
"""

import json
import logging
import sqlite3
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass

from assistant.agent import security
from assistant.tools import store
from assistant.tools.tool import ToolResult

log = logging.getLogger(__name__)

LISTS = ("all", "unread", "starred")  # the synced lists: Mail's tabs, in order
WINDOW = 300  # the newest conversations of each synced list kept
PAGE = 50  # the most conversations Google gives for one page of a search
TEXTS_PER_RUN = 60  # conversations' texts one sync fetches at most
FAILURES_MOST = 3  # failed texts after which a sync stops fetching texts
# How long a conversation on no synced list (a search's) is kept after it was last read.
OFF_LIST_SECONDS = 7 * 24 * 3600.0
PACE_SECONDS = 6.0  # the stretch of time Google's burst limit is counted over
PACE_MOST = 24  # calls through the door in that stretch, at most
SYNC_MOST = 12  # of them, the sync's own: the rest are left for the person's calls
# Google's words the copy uses.
SUMMARY = "THREAD_VIEW_SUMMARY"  # each conversation with its newest message
PLAIN_TEXT = "PLAIN_TEXT"  # a conversation's messages with their text
NOT_FOUND = "Requested entity was not found."  # Google's answer for an unknown id

TABLE = """
CREATE TABLE IF NOT EXISTS mail_copy (
    mailbox TEXT NOT NULL,
    id TEXT NOT NULL,
    summary TEXT NOT NULL,
    newest INTEGER NOT NULL,
    mark TEXT NOT NULL,
    thread TEXT,
    thread_mark TEXT,
    pos_all INTEGER,
    pos_unread INTEGER,
    pos_starred INTEGER,
    read_at REAL,
    tried_mark TEXT,
    PRIMARY KEY (mailbox, id)
)
"""
# The columns a table made before them lacks: added when the table is opened.
ADDED = {"read_at": "REAL", "tried_mark": "TEXT"}
_ON_A_LIST = " OR ".join(f"pos_{name} IS NOT NULL" for name in LISTS)
_FIRST_POS = "MIN(" + ", ".join(f"COALESCE(pos_{name}, 1e9)" for name in LISTS) + ")"


class _Pace:
    """The calls made through the door in the last `PACE_SECONDS`, and a wait for a
    call's turn: until fewer than `most` were made. `now` and `sleep` are the clock it
    is timed by."""

    def __init__(
        self,
        now: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._now = now
        self._sleep = sleep
        self._made: deque[float] = deque()
        self._lock = threading.Lock()

    def wait(self, most: int) -> None:
        while True:
            with self._lock:
                now = self._now()
                while self._made and now - self._made[0] >= PACE_SECONDS:
                    self._made.popleft()
                if len(self._made) < most:
                    self._made.append(now)
                    return
                # the first of the calls that may not be counted yet
                wait = self._made[len(self._made) - most] + PACE_SECONDS - now
            self._sleep(max(wait, 0.0))


PACE = _Pace()


class MailboxChanged(Exception):
    """The sign-in changed while waiting, before any call to Gmail."""


@dataclass(frozen=True)
class Door:
    """Gmail as the copy and the mail tools reach it (made by the Gmail shaper):
    `mailbox` names the mailbox (the same for every door to it), `server` is the
    server's name, `lists` each synced list's Gmail search words by its tab, `fetch`
    makes one call of an entry by its name (`Hub.fetch`: Google's structured answer,
    or a failed result saying why), `sign_in` gives the mark of the sign-in the
    mailbox is read under now: None when it may not be read (a Gmail that needs a
    sign-in has none kept), "" for a mailbox that needs none, and `granted` the scopes
    the kept sign-in grants (`Hub.granted`: None for a mailbox that needs no sign-in;
    raises `KeychainProblem` when the Keychain can not be read). `confirms` says
    whether Gmail asks its own confirmation of a call of an entry, by its name
    (`Hub.confirms`), and `stopped_confirming` notes that it carried one out without
    asking (`Hub.stopped_confirming`)."""

    mailbox: str
    server: str
    lists: dict[str, str]
    fetch: Callable[[str, dict], dict | ToolResult]
    sign_in: Callable[[], str | None]
    granted: Callable[[], frozenset[str] | None]
    confirms: Callable[[str], bool]
    stopped_confirming: Callable[[str], None]

    def signed_in(self) -> bool:
        """Whether the mailbox may be read now."""
        return self.sign_in() is not None

    def box(self) -> str | None:
        """What the copy keeps the mailbox's rows under now: the mailbox and the mark
        of its sign-in (the mailbox alone when it needs none), so the rows read under
        one sign-in are never read under another; None when it may not be read."""
        mark = self.sign_in()
        if mark is None:
            return None
        return f"{self.mailbox}:{mark}" if mark else self.mailbox

    def call(
        self,
        name: str,
        arguments: dict,
        *,
        most: int = PACE_MOST,
        expected_box: str | None = None,
    ) -> dict | ToolResult:
        """One call, when Google's pace allows it (`PACE`, at most `most` calls in
        `PACE_SECONDS`)."""
        PACE.wait(most)
        # A hand send can wait here while the user signs out or switches
        # accounts. Its original permission never moves to a different box.
        if expected_box is not None and self.box() != expected_box:
            raise MailboxChanged
        return self.fetch(name, arguments)

    def search(
        self, query: str, size: int, token: str | None, *, most: int = PACE_MOST
    ) -> dict | ToolResult:
        """One page of the search `query`: `size` conversations, each with its newest
        message, from Google's page `token` (None: the first page)."""
        arguments: dict = {"query": query, "pageSize": size, "view": SUMMARY}
        if token is not None:
            arguments["pageToken"] = token
        return self.call("search_threads", arguments, most=most)

    def thread(self, id: str, *, most: int = PACE_MOST) -> dict | ToolResult:
        """The conversation `id`, its messages with their text."""
        return self.call(
            "get_thread", {"threadId": id, "messageFormat": PLAIN_TEXT}, most=most
        )


def door() -> Door | None:
    """The Gmail door of the mail tools on the menu now, or None when there are none
    (no Gmail and no demo mailbox)."""
    from assistant import mail_view
    from assistant.tools import registry  # the menu holds every tool: not at import

    tool = registry.get(mail_view.LIST_TOOL)
    owner = getattr(tool.run, "__self__", None) if tool is not None else None
    found = getattr(owner, "door", None)
    return found if isinstance(found, Door) else None


@contextmanager
def _db() -> Iterator:
    store.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with store.connect() as conn:
        conn.execute(TABLE)
        have = {row[1] for row in conn.execute("PRAGMA table_info(mail_copy)")}
        for column, kind in ADDED.items():
            if column not in have:
                conn.execute(f"ALTER TABLE mail_copy ADD COLUMN {column} {kind}")
        yield conn


# ---------- Google's answers, as the copy reads them ----------


def threads(found: dict) -> list[dict]:
    """The conversations of a page of a search, in Google's order."""
    return [
        t for t in found.get("threads") or [] if isinstance(t, dict) and t.get("id")
    ]


def token(found: dict) -> str | None:
    """Google's token for the search's next page, or None when there is none."""
    value = found.get("nextPageToken")
    return value if isinstance(value, str) and value else None


def _newest(conversation: dict) -> dict:
    messages = [m for m in conversation.get("messages") or [] if isinstance(m, dict)]
    return messages[-1] if messages else {}


def _mark(conversation: dict) -> str:
    return str(_newest(conversation).get("historyId") or "")


def _sent(conversation: dict) -> int:
    try:
        return int(_newest(conversation).get("internalDate") or 0)
    except (TypeError, ValueError):
        return 0


def _labels(conversation: dict) -> list[list[str]]:
    """The labels of each message `conversation` holds."""
    return [
        [str(x) for x in m.get("labelIds") or []]
        for m in conversation.get("messages") or []
        if isinstance(m, dict)
    ]


def _holds(name: str, labels: Sequence[Sequence[str]]) -> bool:
    """Whether the synced list `name` holds a conversation whose messages have
    `labels` (each one's), as the Gmail shaper's search for that tab finds it, which
    finds a conversation when any one of its messages matches: All is the inbox
    without adverts, Unread its unread ones, Starred the starred ones anywhere."""
    for one in labels:
        inbox = "INBOX" in one and "CATEGORY_PROMOTIONS" not in one
        if name == "all" and inbox:
            return True
        if name == "unread" and inbox and "UNREAD" in one:
            return True
        if name == "starred" and "STARRED" in one:
            return True
    return False


def _without_text(message: dict) -> dict:
    return {
        k: v
        for k, v in message.items()
        if k not in ("plaintextBody", "attachmentIds", "attachments")
    }


def _summary_of(conversation: dict) -> dict:
    """A conversation as a search's summary gives it, from `get_thread`'s: how many
    messages it has, and its newest message without its text."""
    summary: dict = {"id": str(conversation.get("id", ""))}
    if "messageCount" in conversation:
        summary["messageCount"] = conversation["messageCount"]
    summary["messages"] = [_without_text(_newest(conversation))]
    return summary


def _whole(summary: str, thread: str | None, same_mark: bool) -> dict:
    """A kept conversation's summary, with its earlier messages (without their text)
    before its newest one when its text is kept at the summary's mark (`same_mark`),
    so each message's labels are read where the copy holds them; as kept otherwise."""
    found = json.loads(summary)
    if thread is None or not same_mark:
        return found
    kept = [m for m in json.loads(thread).get("messages") or [] if isinstance(m, dict)]
    newest = (found.get("messages") or [])[-1:]
    return {**found, "messages": [*map(_without_text, kept[:-1]), *newest]}


# The columns a reader of the copy selects for one conversation's summary (`_as_kept`).
_AS_KEPT = "summary, thread, thread_mark IS mark, " + ", ".join(
    f"pos_{name} IS NOT NULL" for name in LISTS
)


def _as_kept(summary: str, thread: str | None, same_mark: bool, *held: bool) -> dict:
    """A conversation's summary as the copy gives it (`_AS_KEPT`'s columns): `_whole`,
    with the synced lists that hold it (``"lists"``, of `LISTS`). Gmail's search for a
    list finds a conversation when any one of its messages matches, so a conversation
    on Unread has an unread message, also one whose text is not kept."""
    found = _whole(summary, thread, same_mark)
    found["lists"] = [name for name, on in zip(LISTS, held, strict=True) if on]
    return found


def _held_back(conversation: dict) -> bool:
    """Google held something of the conversation back (until the user allows this
    assistant to read it), or gave none of its messages."""
    return bool(conversation.get("omittedContent")) or not conversation.get("messages")


# ---------- kept ----------


def _keep(conn, box: str, summary: dict) -> None:
    """Keep a conversation's summary (and its mark), its text and positions as they
    were."""
    conn.execute(
        "INSERT INTO mail_copy (mailbox, id, summary, newest, mark) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT (mailbox, id) DO UPDATE SET "
        "summary = excluded.summary, newest = excluded.newest, mark = excluded.mark",
        (
            box,
            str(summary["id"]),
            json.dumps(summary),
            _sent(summary),
            _mark(summary),
        ),
    )


def _read_now(conn, box: str, ids: Sequence[str]) -> None:
    """The conversations `ids` were read now (`read_at`)."""
    marks = ", ".join("?" for _ in ids)
    conn.execute(
        f"UPDATE mail_copy SET read_at = ? WHERE mailbox = ? AND id IN ({marks})",
        (time.time(), box, *ids),
    )


def _keep_found(conn, box: str, found: Sequence[dict]) -> None:
    """Keep the summaries `found` (a search's), read now."""
    for summary in found:
        _keep(conn, box, summary)
    if found:
        _read_now(conn, box, [str(summary["id"]) for summary in found])


def _keep_list(conn, box: str, name: str, summaries: list[dict] | None) -> None:
    """The synced list `name` is `summaries`, newest first (None: not kept)."""
    column = f"pos_{name}"
    conn.execute(f"UPDATE mail_copy SET {column} = NULL WHERE mailbox = ?", (box,))
    for pos, summary in enumerate(summaries or (), start=1):
        _keep(conn, box, summary)
        conn.execute(
            f"UPDATE mail_copy SET {column} = ? WHERE mailbox = ? AND id = ?",
            (pos, box, str(summary["id"])),
        )


def _keep_thread(conn, box: str, conversation: dict) -> None:
    """Keep a conversation's whole text, at its own mark (the newest message's as this
    answer gave it, so a text is never taken for newer than it is); one of which
    Google held something back is not kept (it is fetched again when read)."""
    if _held_back(conversation):
        return
    id = str(conversation.get("id", ""))
    found = conn.execute(
        "SELECT 1 FROM mail_copy WHERE mailbox = ? AND id = ?", (box, id)
    ).fetchone()
    if found is None:
        _keep(conn, box, _summary_of(conversation))
    conn.execute(
        "UPDATE mail_copy SET thread = ?, thread_mark = ? WHERE mailbox = ? AND id = ?",
        (json.dumps(conversation), _mark(conversation), box, id),
    )


def _keep_opened(conn, box: str, conversation: dict) -> None:
    """Keep the text of a conversation just opened, read now."""
    _keep_thread(conn, box, conversation)
    _read_now(conn, box, [str(conversation.get("id", ""))])


def _keep_fetched(conn, box: str, conversation: dict, mark: str) -> None:
    """Keep a text the sync fetched for the conversation listed at `mark`, tried at
    that mark: a text whose own mark is not the listed one is not fetched again by the
    sync until the listed mark moves (it is fetched when read)."""
    _keep_thread(conn, box, conversation)
    _tried(conn, box, str(conversation.get("id", "")), mark)


def _tried(conn, box: str, id: str, mark: str) -> None:
    """Fetching the text of the conversation `id` at `mark` was tried (it failed, was
    held back, or gave a text at another mark): the sync does not try it again until
    its mark moves."""
    conn.execute(
        "UPDATE mail_copy SET tried_mark = ? WHERE mailbox = ? AND id = ?",
        (mark, box, id),
    )


def _kept_while_signed_in(
    door: Door, box: str | None, keep: Callable[..., None], *args
) -> bool:
    """`keep(conn, box, *args)`, in one transaction that holds the database's write
    lock from before it asks whether the mailbox is still read under the sign-in `box`
    names (the one the Gmail answer being kept was read under, `Door.box`, taken
    before that call) until the rows are written. A sign-out removes the sign-in before
    it erases the copy (`mcp.signin.logout`), a sign-in erases it once the new one is
    kept (`mcp.signin.login`), and the erase waits for that lock: so an answer read
    under one sign-in is never written after the erase, or under another sign-in, in
    this process or in another (the terminal's). False, with nothing written, when the
    sign-in is not that one any more (or there was none)."""
    if box is None:
        return False
    with _db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if door.box() != box:
            return False
        keep(conn, box, *args)
    return True


def listed(
    door: Door, name: str, after: tuple[int, str] | None, size: int
) -> tuple[list[dict], int]:
    """`size` conversations of the synced list `name`, newest first, as their
    summaries (`_as_kept`): from its start, or after the conversation whose place in
    that order is `after` (when its newest message was sent, and its id), so a
    conversation added or removed before it does not shift the rest; and how many the
    copy holds of the list (0: it holds none, the list is read from Gmail)."""
    column = f"pos_{name}"
    if name not in LISTS:
        raise ValueError(f"no synced list is called {name!r}")
    box = door.box()
    if box is None:
        return [], 0
    since, params = "", [box]
    if after is not None:
        since = " AND (newest < ? OR (newest = ? AND id > ?))"
        params += [after[0], after[0], after[1]]
    with _db() as conn:
        count = conn.execute(
            f"SELECT COUNT(*) FROM mail_copy WHERE mailbox = ? AND {column} IS NOT NULL",
            (box,),
        ).fetchone()[0]
        rows = conn.execute(
            f"SELECT {_AS_KEPT} FROM mail_copy "
            f"WHERE mailbox = ? AND {column} IS NOT NULL"
            f"{since} ORDER BY newest DESC, id LIMIT ?",
            (*params, size),
        ).fetchall()
    return [_as_kept(*row) for row in rows], count


def place(summary: dict) -> tuple[int, str]:
    """Where a conversation sits in a synced list's order (`listed`'s `after`)."""
    return _sent(summary), str(summary.get("id", ""))


@contextmanager
def _existing() -> Iterator[sqlite3.Connection]:
    """Check a lookup without creating, migrating or updating the mailbox."""
    if store.in_memory():
        with store.connect() as conn:
            yield conn
    else:
        uri = store.DB_PATH.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            yield conn


def summaries(door: Door, ids: Sequence[str], *, touch: bool = True) -> dict[str, dict]:
    """The kept summaries by id. Verification (touch=False) leaves read times alone."""
    box = door.box()
    if not ids or box is None:
        return {}
    marks = ", ".join("?" for _ in ids)
    with _db() if touch else _existing() as conn:
        rows = conn.execute(
            f"SELECT id, {_AS_KEPT} FROM mail_copy "
            f"WHERE mailbox = ? AND id IN ({marks})",
            (box, *ids),
        ).fetchall()
    found = {row[0]: _as_kept(*row[1:]) for row in rows}
    if not touch and door.box() != box:
        return {}
    if found and touch:
        _kept_while_signed_in(door, box, _read_now, list(found))
    return found


def display_name(message: dict, address: str) -> str | None:
    """The display name the message gives `address`, or None when it gives none."""
    for pair in message.get("addressDisplayNames") or []:
        if not isinstance(pair, dict):
            continue
        if str(pair.get("emailAddress", "")).lower() == address.lower():
            name = " ".join(str(pair.get("displayName") or "").split())
            if name:
                return name
    return None


def senders(door: Door) -> list[tuple[str, str]]:
    """Everybody a kept conversation's summary names as a sender, as (address in lower
    case, the name they write under or ""), each pair once, by name; the user's own
    address left out. Read from the copy alone."""
    box = door.box()
    if box is None:
        return []
    with _db() as conn:
        rows = conn.execute(
            f"SELECT {_AS_KEPT} FROM mail_copy WHERE mailbox = ?", (box,)
        ).fetchall()
    found: set[tuple[str, str]] = set()
    for row in rows:
        for message in _as_kept(*row).get("messages") or []:
            if not isinstance(message, dict):
                continue
            address = str(message.get("sender") or "").strip().lower()
            if not address or address == security.OWNER.lower():
                continue
            found.add((address, display_name(message, address) or ""))
    return sorted(found, key=lambda each: (each[1].casefold(), each[0]))


def search(door: Door, query: str, size: int, after: str | None) -> dict | ToolResult:
    """One page of Gmail's search `query` (from the page token `after`), its
    conversations added to the copy, on no list. Google's answer, or why there is
    none."""
    box = door.box()
    found = door.search(query, size, after)
    if isinstance(found, ToolResult):
        return found
    add(door, box, threads(found))
    return found


def add(door: Door, box: str | None, found: Sequence[dict]) -> None:
    """Keep the conversations' summaries `found` (as a search gives them), read under
    the sign-in `box` names (`Door.box`, taken before the search)."""
    _kept_while_signed_in(door, box, _keep_found, list(found))


def fetched(door: Door, id: str) -> dict | ToolResult:
    """The conversation `id` with its messages' text: the copy's, while it is as
    Gmail holds it (fetched at the mark the copy last saw); else Gmail's, then kept.
    Why there is none, when Gmail could not give it."""
    box = door.box()
    row = None
    if box is not None:
        with _db() as conn:
            row = conn.execute(
                "SELECT thread FROM mail_copy WHERE mailbox = ? AND id = ? "
                "AND thread IS NOT NULL AND thread_mark = mark",
                (box, id),
            ).fetchone()
    if row is not None:
        _kept_while_signed_in(door, box, _read_now, [id])
        return json.loads(row[0])
    found = door.thread(id)
    if isinstance(found, ToolResult):
        return found
    _kept_while_signed_in(door, box, _keep_opened, found)
    return found


def changed(door: Door, ids: Sequence[str], *, on: str = "", off: str = "") -> None:
    """Our own change to the conversations `ids` (the label `on` put on, or `off`
    taken off, every message), in the copy at once: their labels, in the summary and
    the kept text, and the synced lists that hold them now (judged by every message
    the copy holds, `_whole`; a conversation that joins one is placed by its date)."""
    _kept_while_signed_in(door, door.box(), _change, list(ids), on, off)


def _relabelled(conversation: dict, on: str, off: str) -> str:
    """`conversation` with the label `on` put on, or `off` taken off, every message,
    as kept."""
    for message in conversation.get("messages") or []:
        labels = [x for x in message.get("labelIds") or [] if x != off]
        if on and on not in labels:
            labels.append(on)
        message["labelIds"] = labels
    return json.dumps(conversation)


def _change(conn, box: str, ids: Sequence[str], on: str, off: str) -> None:
    for id in ids:
        row = conn.execute(
            "SELECT summary, newest, thread, thread_mark IS mark FROM mail_copy "
            "WHERE mailbox = ? AND id = ?",
            (box, id),
        ).fetchone()
        if row is None:
            continue
        summary = _relabelled(json.loads(row[0]), on, off)
        newest, thread, same_mark = row[1], row[2], row[3]
        if thread is not None:
            thread = _relabelled(json.loads(thread), on, off)
        conn.execute(
            "UPDATE mail_copy SET summary = ?, thread = ? WHERE mailbox = ? AND id = ?",
            (summary, thread, box, id),
        )
        labels = _labels(_whole(summary, thread, same_mark))
        for name in LISTS:
            _place(conn, box, id, name, newest, _holds(name, labels))


def _place(conn, box: str, id: str, name: str, newest: int, held: bool) -> None:
    """Put the conversation `id` on the synced list `name` (`held`) or take it off.
    One that joins it goes before the first one sent earlier; a list the copy does
    not hold (read from Gmail) is left so."""
    column = f"pos_{name}"
    pos = conn.execute(
        f"SELECT {column} FROM mail_copy WHERE mailbox = ? AND id = ?", (box, id)
    ).fetchone()[0]
    if not held:
        if pos is not None:
            conn.execute(
                f"UPDATE mail_copy SET {column} = NULL WHERE mailbox = ? AND id = ?",
                (box, id),
            )
        return
    if pos is not None:
        return
    last, after = conn.execute(
        f"SELECT MAX({column}), MIN(CASE WHEN newest < ? THEN {column} END) "
        f"FROM mail_copy WHERE mailbox = ? AND {column} IS NOT NULL",
        (newest, box),
    ).fetchone()
    if last is None:
        return
    at = after if after is not None else last + 1
    conn.execute(
        f"UPDATE mail_copy SET {column} = {column} + 1 "
        f"WHERE mailbox = ? AND {column} >= ?",
        (box, at),
    )
    conn.execute(
        f"UPDATE mail_copy SET {column} = ? WHERE mailbox = ? AND id = ?",
        (at, box, id),
    )


def erase() -> None:
    """Empty the copy, of every mailbox."""
    with _db() as conn:
        conn.execute("DELETE FROM mail_copy")


# ---------- kept in step ----------

_running = threading.Lock()  # one sync at a time
_failing = False  # the last sync failed: the next failure is not logged again
# Asked too often (Google's HTTP 429, or its refusal with no reason), the sync rests:
# no sync before `_rest_until`, the rest doubling with each one in a row up to
# `REST_MOST_SECONDS`. A sync that goes on asking keeps the limit on, for the person's
# own calls too (seen 2026-12-14: a send refused while the sync was being refused).
REST_SECONDS = 600.0
REST_MOST_SECONDS = 3600.0
_rests = 0
_rest_until = 0.0


def _limited(failure: object) -> bool:
    """Whether a failed call's answer says Google is limiting how often it is asked."""
    from assistant.mcp import hub  # the door's own hub: not at import

    return hub.LIMITED in str(failure) or hub.NOT_ACCEPTED in str(failure)


def sync() -> None:
    """Bring the copy up to date with Gmail (the door's mailbox), when it may be read:
    each synced list's newest `WINDOW` conversations listed again, then the texts of
    those new or changed fetched (at most `TEXTS_PER_RUN`), then the conversations on
    no list not read for `OFF_LIST_SECONDS` deleted. Nothing while another sync runs.
    Never raises: Google's failure is logged once for a run of failing syncs, a fault
    of the code each time."""
    global _failing, _rests, _rest_until
    if time.monotonic() < _rest_until:
        return  # resting: Google is limiting how often it is asked
    if not _running.acquire(blocking=False):
        return
    try:
        failures = _sync()
    except Exception:  # a fault of the code, not Google's answer: each one logged
        log.exception("bringing the copy of the mail up to date failed")
        return
    finally:
        _running.release()
    if any(_limited(failure) for failure in failures):
        _rests += 1
        rest = min(REST_MOST_SECONDS, REST_SECONDS * 2 ** (_rests - 1))
        _rest_until = time.monotonic() + rest
        log.warning(
            "the copy of the mail rests %d minutes: Gmail limits it", rest // 60
        )
    else:
        _rests = 0
    first, _failing = not _failing, bool(failures)
    if failures and first:
        log.warning(
            "the copy of the mail could not be brought up to date: %s",
            "; ".join(failures),
        )


def _sync() -> list[str]:
    """One sync; what failed, in plain words."""
    gmail = door()
    box = None if gmail is None else gmail.box()
    if gmail is None or box is None:
        return []
    with _db() as conn:
        conn.execute("DELETE FROM mail_copy WHERE mailbox != ?", (box,))
    failures: list[str] = []
    for name in LISTS:
        found = _window(gmail, gmail.lists[name])
        if isinstance(found, ToolResult):
            failures.append(f"the {name} list: {found}")
            if _limited(found):
                return failures  # asked too often: nothing more is asked this run
            continue
        if not _kept_while_signed_in(gmail, box, _keep_list, name, found):
            return failures  # signed out meanwhile: nothing is written back
    with _db() as conn:
        stale = conn.execute(
            f"SELECT id, mark FROM mail_copy WHERE mailbox = ? AND ({_ON_A_LIST}) "
            "AND (thread IS NULL OR thread_mark IS NOT mark) "
            "AND (tried_mark IS NULL OR tried_mark IS NOT mark) "
            f"ORDER BY {_FIRST_POS} LIMIT ?",
            (box, TEXTS_PER_RUN),
        ).fetchall()
    failed = 0
    for id, mark in stale:
        found = gmail.thread(id, most=SYNC_MOST)
        if isinstance(found, ToolResult) and NOT_FOUND in found:
            continue  # gone from Gmail: the next listing leaves it off its lists
        if isinstance(found, ToolResult) or _held_back(found):
            if not _kept_while_signed_in(gmail, box, _tried, id, mark):
                return failures
            if isinstance(found, ToolResult):
                failures.append(f"a conversation's text: {found}")
                failed += 1
                if failed >= FAILURES_MOST:
                    break
            continue
        if not _kept_while_signed_in(gmail, box, _keep_fetched, found, mark):
            return failures
    with _db() as conn:
        conn.execute(
            f"DELETE FROM mail_copy WHERE mailbox = ? AND NOT ({_ON_A_LIST}) "
            "AND (read_at IS NULL OR read_at < ?)",
            (box, time.time() - OFF_LIST_SECONDS),
        )
    return failures


def _window(gmail: Door, query: str) -> list[dict] | ToolResult | None:
    """The newest `WINDOW` conversations of the search `query`, as their summaries;
    None when Google held some back; why there are none, when Google could not give
    them."""
    found: list[dict] = []
    after = None
    while len(found) < WINDOW:
        page = gmail.search(
            query, min(PAGE, WINDOW - len(found)), after, most=SYNC_MOST
        )
        if isinstance(page, ToolResult):
            return page
        if page.get("omittedContent"):
            return None
        found += threads(page)
        after = token(page)
        if after is None:
            break
    return found[:WINDOW]
