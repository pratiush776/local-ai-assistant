"""Mail as an app the island holds (`assistant.app_view`): its words for the model
(`APP`) and what it offers the page (`PROVIDER`, `assistant.apps.PROVIDERS["mail"]`).

Its items are emails (whole conversations, each by its Gmail thread id), its tabs the
newest, the unread and the starred emails (`TABS`), and the person can search it. Its
lists are read from the copy of the mailbox kept on this Mac (`assistant.mail_copy`):
a tab's list from the copy while it holds that list, `BATCH` emails at a time; past the
copy's end, and any search, from Gmail, whose emails are then added to the copy. An
email is read the same way, and opened with its text. Its rows and its open email are
text written by others. With neither the person's Gmail nor the demo mailbox to read,
it refuses (`app_view.NotConnected`); Gmail not reached, `app_view.Unreachable`. Its
tools are Gmail's (`mcp.shapers.gmail`, which writes its rows and its open email from
Google's answers).
"""

import json
from collections.abc import Sequence

from assistant import app_view, mail_copy
from assistant.context import builder
from assistant.tools.tool import ToolResult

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
)


class Provider:
    """Mail's items for the page and the conversation (`app_view.Provider`). No
    change by hand in this build (`actions` is empty)."""

    app = APP.name
    title = APP.title
    kinds = (KIND,)
    search = True
    actions: tuple[str, ...] = ()
    opens = True

    def __init__(self) -> None:
        self.tabs = dict(APP.tabs)
        self.labels = dict(LABELS)

    def list(
        self, tab: str | None, q: str | None, cursor: str | None
    ) -> app_view.Listed:
        """One batch of a tab's list or of the person's search `q`: from the copy
        while it holds that list (by the place of the last email given, so an email
        added or removed before it shifts nothing), past its end and for a search from
        Gmail."""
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
            place = [*mail_copy.place(batch[-1]), first + len(batch)]
            following = COPIED + json.dumps(place)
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
        without, left out. `what` (the list they are of) changes nothing here."""
        door = _door()
        found = mail_copy.summaries(door, ids)
        for id in ids if fetch else ():
            if id in found:
                continue
            fetched = mail_copy.fetched(door, id)
            if isinstance(fetched, ToolResult):
                if mail_copy.NOT_FOUND in fetched:
                    continue
                raise app_view.Unreachable(str(fetched))
            if fetched.get("messages"):
                found[id] = fetched
        return {id: _item(summary) for id, summary in found.items()}

    def open(self, id: str) -> dict | None:
        """The email `id` opened: its subject and messages as the page shows them, and
        its text as the model reads it (``"text"``)."""
        door = _door()
        found = mail_copy.fetched(door, id)
        if isinstance(found, ToolResult):
            if mail_copy.NOT_FOUND in found:
                raise app_view.NotFound(id)
            raise app_view.Unreachable(str(found))
        from assistant.mcp.shapers import gmail  # Google's answers: not at import

        return gmail.opened(found, door.server)

    def act(
        self, id: str, action: str, text: str | None = None
    ) -> Sequence[app_view.Ref]:
        raise app_view.BadRequest("action")


PROVIDER = Provider()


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


def _item(summary: dict) -> app_view.Item:
    from assistant.mcp.shapers import gmail  # Google's answers: not at import

    return gmail.item(summary)


def _items(found: list[dict]) -> tuple[app_view.Item, ...]:
    return tuple(_item(summary) for summary in found)


def _copied(cursor: str | None) -> tuple[tuple[int, str] | None, int]:
    """The place a `COPIED` cursor holds (None for no cursor) and the position its
    batch starts at. Any other is a `BadRequest` ("cursor")."""
    if cursor is None:
        return None, 1
    try:
        newest, id, first = json.loads(cursor[len(COPIED) :])
    except (ValueError, TypeError):
        raise app_view.BadRequest("cursor") from None
    if not (type(newest) is int and isinstance(id, str) and type(first) is int):
        raise app_view.BadRequest("cursor")
    if first < 1:
        raise app_view.BadRequest("cursor")
    return (newest, id), first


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
