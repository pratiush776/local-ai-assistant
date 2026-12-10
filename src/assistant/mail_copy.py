"""The copy of the mailbox kept on this Mac: the lists Mail opens on (its tabs, `LISTS`),
each kept in step with Gmail by its own search, and each conversation once, whichever
lists hold it. Mail's lists and emails, and Splash's mail tools, read it.

One table in the app's database (`TABLE`, opened as the tools' tables are,
`tools.store`): a row per conversation, of one mailbox (`mailbox`: which Gmail, or the
demo mailbox), with Google's summary of it as a search gives it (its newest message:
sender, subject, date, labels; `summary`), when that message was sent (`newest`), its
history mark (`mark`: the newest message's `historyId`, which Gmail moves whenever the
conversation changes), its whole text as `get_thread` gave it once fetched (`thread`,
and the copy's mark when it was fetched, `thread_mark`), and its position in each synced list
that holds it (`pos_all`, `pos_unread`, `pos_starred`; none when that list does not).

`sync` (no arguments: on the app's timer, and after a change Splash makes) lists the
newest `WINDOW` conversations of each synced list again through the Gmail door (`Door`)
and fetches the text of those that are new or whose mark moved, at most
`TEXTS_PER_RUN` a run, so the first fill trickles in. One run at a time; it never
raises; a run of failing syncs is logged once. A list of which Google held some
conversations back (until the user allows this assistant to read them) is not kept: it
is read from Gmail, which says so. Gmail refuses a burst of calls (about 28 in 6 s were
seen refused), so every call through the door waits for its turn (`PACE`), and the
sync's own calls leave room for the person's.

A search's conversations are added to the copy, on no list (`search`); a text not yet
fetched is fetched when it is read, and kept (`fetched`). Our own changes (`changed`)
update the copy at once. `erase` empties it (a sign-out). The door is the one of the
mail tools on the menu now (`door`): the user's own Gmail, or the demo mailbox (the
Gmail double) standing in for it; a row of another mailbox is never read, and the next
sync removes it.
"""

import json
import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

from assistant.tools import store
from assistant.tools.tool import ToolResult

log = logging.getLogger(__name__)

LISTS = ("all", "unread", "starred")  # the synced lists: Mail's tabs, in order
WINDOW = 300  # the newest conversations of each synced list kept
PAGE = 50  # the most conversations Google gives for one page of a search
TEXTS_PER_RUN = 60  # conversations' texts one sync fetches at most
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
    PRIMARY KEY (mailbox, id)
)
"""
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


@dataclass(frozen=True)
class Door:
    """Gmail as the copy and the mail tools reach it (made by the Gmail shaper):
    `mailbox` names the mailbox (the same for every door to it), `server` is the
    server's name, `lists` each synced list's Gmail search words by its tab, `fetch`
    makes one call of an entry by its name (`Hub.fetch`: Google's structured answer,
    or a failed result saying why), and `signed_in` says whether the mailbox may be
    read now (a Gmail that needs a sign-in has one kept)."""

    mailbox: str
    server: str
    lists: dict[str, str]
    fetch: Callable[[str, dict], dict | ToolResult]
    signed_in: Callable[[], bool]

    def call(
        self, name: str, arguments: dict, *, most: int = PACE_MOST
    ) -> dict | ToolResult:
        """One call, when Google's pace allows it (`PACE`, at most `most` calls in
        `PACE_SECONDS`)."""
        PACE.wait(most)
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


def _labels(conversation: dict) -> list[str]:
    return [str(x) for x in _newest(conversation).get("labelIds") or []]


def _holds(name: str, labels: Sequence[str]) -> bool:
    """Whether the synced list `name` holds a conversation with `labels` (its newest
    message's), as the Gmail shaper's search for that tab finds it: All is the inbox
    without adverts, Unread its unread ones, Starred the starred ones anywhere."""
    inbox = "INBOX" in labels and "CATEGORY_PROMOTIONS" not in labels
    if name == "all":
        return inbox
    if name == "unread":
        return inbox and "UNREAD" in labels
    return "STARRED" in labels


def _summary_of(conversation: dict) -> dict:
    """A conversation as a search's summary gives it, from `get_thread`'s: its newest
    message without its text."""
    newest = {
        k: v
        for k, v in _newest(conversation).items()
        if k not in ("plaintextBody", "attachmentIds", "attachments")
    }
    return {"id": str(conversation.get("id", "")), "messages": [newest]}


# ---------- kept ----------


def _keep(conn, mailbox: str, summary: dict) -> None:
    """Keep a conversation's summary (and its mark), its text and positions as they
    were."""
    conn.execute(
        "INSERT INTO mail_copy (mailbox, id, summary, newest, mark) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT (mailbox, id) DO UPDATE SET "
        "summary = excluded.summary, newest = excluded.newest, mark = excluded.mark",
        (
            mailbox,
            str(summary["id"]),
            json.dumps(summary),
            _sent(summary),
            _mark(summary),
        ),
    )


def _keep_list(conn, mailbox: str, name: str, summaries: list[dict] | None) -> None:
    """The synced list `name` is `summaries`, newest first (None: not kept)."""
    column = f"pos_{name}"
    conn.execute(f"UPDATE mail_copy SET {column} = NULL WHERE mailbox = ?", (mailbox,))
    for pos, summary in enumerate(summaries or (), start=1):
        _keep(conn, mailbox, summary)
        conn.execute(
            f"UPDATE mail_copy SET {column} = ? WHERE mailbox = ? AND id = ?",
            (pos, mailbox, str(summary["id"])),
        )


def _keep_thread(conn, mailbox: str, conversation: dict) -> None:
    """Keep a conversation's whole text, at the copy's mark; one of which Google held
    something back is not kept (it is fetched again when read)."""
    if conversation.get("omittedContent") or not conversation.get("messages"):
        return
    id = str(conversation.get("id", ""))
    found = conn.execute(
        "SELECT 1 FROM mail_copy WHERE mailbox = ? AND id = ?", (mailbox, id)
    ).fetchone()
    if found is None:
        _keep(conn, mailbox, _summary_of(conversation))
    # At the mark the copy holds (a search's), so the two are compared as one call of
    # Google's gave them.
    conn.execute(
        "UPDATE mail_copy SET thread = ?, thread_mark = mark "
        "WHERE mailbox = ? AND id = ?",
        (json.dumps(conversation), mailbox, id),
    )


def _kept_while_signed_in(gmail: Door, keep: Callable[..., None], *args) -> bool:
    """`keep(conn, *args)`, in one transaction that holds the database's write lock
    from before it asks whether the mailbox may still be read until the rows are
    written. A sign-out removes the sign-in before it erases the copy
    (`mcp.signin.logout`), and the erase waits for that lock: so a sync running
    through a sign-out writes nothing back after the erase, in this process or in
    another (the terminal's). False, with nothing written, once signed out."""
    with _db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not gmail.signed_in():
            return False
        keep(conn, *args)
    return True


def listed(door: Door, name: str, offset: int, size: int) -> tuple[list[dict], int]:
    """`size` conversations of the synced list `name` from `offset`, as their
    summaries, and how many the copy holds of it (0: it holds none, the list is read
    from Gmail)."""
    column = f"pos_{name}"
    if name not in LISTS:
        raise ValueError(f"no synced list is called {name!r}")
    with _db() as conn:
        count = conn.execute(
            f"SELECT COUNT(*) FROM mail_copy WHERE mailbox = ? AND {column} IS NOT NULL",
            (door.mailbox,),
        ).fetchone()[0]
        rows = conn.execute(
            f"SELECT summary FROM mail_copy WHERE mailbox = ? AND {column} IS NOT NULL "
            f"ORDER BY {column} LIMIT ? OFFSET ?",
            (door.mailbox, size, offset),
        ).fetchall()
    return [json.loads(row[0]) for row in rows], count


def summaries(door: Door, ids: Sequence[str]) -> dict[str, dict]:
    """The summaries the copy holds of the conversations `ids`, by id."""
    if not ids:
        return {}
    marks = ", ".join("?" for _ in ids)
    with _db() as conn:
        rows = conn.execute(
            f"SELECT id, summary FROM mail_copy WHERE mailbox = ? AND id IN ({marks})",
            (door.mailbox, *ids),
        ).fetchall()
    return {row[0]: json.loads(row[1]) for row in rows}


def search(door: Door, query: str, size: int, after: str | None) -> dict | ToolResult:
    """One page of Gmail's search `query` (from the page token `after`), its
    conversations added to the copy, on no list. Google's answer, or why there is
    none."""
    found = door.search(query, size, after)
    if isinstance(found, ToolResult):
        return found
    add(door, threads(found))
    return found


def add(door: Door, found: Sequence[dict]) -> None:
    """Keep the conversations' summaries `found` (as a search gives them)."""
    with _db() as conn:
        for summary in found:
            _keep(conn, door.mailbox, summary)


def fetched(door: Door, id: str) -> dict | ToolResult:
    """The conversation `id` with its messages' text: the copy's, while it is as
    Gmail holds it (fetched at the mark the copy last saw); else Gmail's, then kept.
    Why there is none, when Gmail could not give it."""
    with _db() as conn:
        row = conn.execute(
            "SELECT thread FROM mail_copy WHERE mailbox = ? AND id = ? "
            "AND thread IS NOT NULL AND thread_mark = mark",
            (door.mailbox, id),
        ).fetchone()
    if row is not None:
        return json.loads(row[0])
    found = door.thread(id)
    if isinstance(found, ToolResult):
        return found
    with _db() as conn:
        _keep_thread(conn, door.mailbox, found)
    return found


def changed(door: Door, ids: Sequence[str], *, on: str = "", off: str = "") -> None:
    """Our own change to the conversations `ids` (the label `on` put on, or `off`
    taken off, every message), in the copy at once: their labels, and the synced
    lists that hold them now (a conversation that joins one is placed by its date)."""
    with _db() as conn:
        for id in ids:
            row = conn.execute(
                "SELECT summary, newest FROM mail_copy WHERE mailbox = ? AND id = ?",
                (door.mailbox, id),
            ).fetchone()
            if row is None:
                continue
            summary, newest = json.loads(row[0]), row[1]
            for message in summary.get("messages") or []:
                labels = [x for x in message.get("labelIds") or [] if x != off]
                if on and on not in labels:
                    labels.append(on)
                message["labelIds"] = labels
            conn.execute(
                "UPDATE mail_copy SET summary = ? WHERE mailbox = ? AND id = ?",
                (json.dumps(summary), door.mailbox, id),
            )
            for name in LISTS:
                _place(
                    conn, door.mailbox, id, name, newest, _holds(name, _labels(summary))
                )


def _place(conn, mailbox: str, id: str, name: str, newest: int, held: bool) -> None:
    """Put the conversation `id` on the synced list `name` (`held`) or take it off.
    One that joins it goes before the first one sent earlier; a list the copy does
    not hold (read from Gmail) is left so."""
    column = f"pos_{name}"
    pos = conn.execute(
        f"SELECT {column} FROM mail_copy WHERE mailbox = ? AND id = ?", (mailbox, id)
    ).fetchone()[0]
    if not held:
        if pos is not None:
            conn.execute(
                f"UPDATE mail_copy SET {column} = NULL WHERE mailbox = ? AND id = ?",
                (mailbox, id),
            )
        return
    if pos is not None:
        return
    last, after = conn.execute(
        f"SELECT MAX({column}), MIN(CASE WHEN newest < ? THEN {column} END) "
        f"FROM mail_copy WHERE mailbox = ? AND {column} IS NOT NULL",
        (newest, mailbox),
    ).fetchone()
    if last is None:
        return
    at = after if after is not None else last + 1
    conn.execute(
        f"UPDATE mail_copy SET {column} = {column} + 1 "
        f"WHERE mailbox = ? AND {column} >= ?",
        (mailbox, at),
    )
    conn.execute(
        f"UPDATE mail_copy SET {column} = ? WHERE mailbox = ? AND id = ?",
        (at, mailbox, id),
    )


def erase() -> None:
    """Empty the copy, of every mailbox."""
    with _db() as conn:
        conn.execute("DELETE FROM mail_copy")


# ---------- kept in step ----------

_running = threading.Lock()  # one sync at a time
_failing = False  # the last sync failed: the next failure is not logged again


def sync() -> None:
    """Bring the copy up to date with Gmail (the door's mailbox), when it may be read:
    each synced list's newest `WINDOW` conversations listed again, then the texts of
    those new or changed fetched (at most `TEXTS_PER_RUN`). Nothing while another sync
    runs. Never raises: Google's failure is logged once for a run of failing syncs, a
    fault of the code each time."""
    global _failing
    if not _running.acquire(blocking=False):
        return
    try:
        failures = _sync()
    except Exception:  # a fault of the code, not Google's answer: each one logged
        log.exception("bringing the copy of the mail up to date failed")
        return
    finally:
        _running.release()
    first, _failing = not _failing, bool(failures)
    if failures and first:
        log.warning(
            "the copy of the mail could not be brought up to date: %s",
            "; ".join(failures),
        )


def _sync() -> list[str]:
    """One sync; what failed, in plain words."""
    gmail = door()
    if gmail is None or not gmail.signed_in():
        return []
    with _db() as conn:
        conn.execute("DELETE FROM mail_copy WHERE mailbox != ?", (gmail.mailbox,))
    failures: list[str] = []
    for name in LISTS:
        found = _window(gmail, gmail.lists[name])
        if isinstance(found, ToolResult):
            failures.append(f"the {name} list: {found}")
            continue
        if not _kept_while_signed_in(gmail, _keep_list, gmail.mailbox, name, found):
            return failures  # signed out meanwhile: nothing is written back
    with _db() as conn:
        stale = [
            row[0]
            for row in conn.execute(
                f"SELECT id FROM mail_copy WHERE mailbox = ? AND ({_ON_A_LIST}) "
                "AND (thread IS NULL OR thread_mark IS NOT mark) "
                f"ORDER BY {_FIRST_POS} LIMIT ?",
                (gmail.mailbox, TEXTS_PER_RUN),
            )
        ]
    for id in stale:
        found = gmail.thread(id, most=SYNC_MOST)
        if isinstance(found, ToolResult):
            if NOT_FOUND in found:
                continue  # gone from Gmail: the next listing leaves it off its lists
            failures.append(f"a conversation's text: {found}")
            break
        if not _kept_while_signed_in(gmail, _keep_thread, gmail.mailbox, found):
            return failures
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
