"""The sources of an answer: what a turn read, numbered, and what the answer cites.

A source is how the person checks where an answer came from. It reads in human terms
(the email, the file, the saved memory, the person, the past chat, the web page), never
an internal id; it shows the passage that was read; and it opens the real thing in the
page's apps when there is one.

Each piece of evidence a turn gathers is numbered by the engine, chat-wide, and
resolved here into a piece (`piece`): ``{"n", "id", "kind", "name", "detail", "text",
"ref", "url"}``, where `id` is the evidence id (kept so a repeat keeps its number) and
the rest is the source (`source`), which the page reads with whether the answer cites
it (`of_answer`):

* `kind`: one of `KINDS`.
* `name`: "Mark's email" when the sender is in People, else "Email from <sender>"; a
  file's display name; "Saved memory"; the person's name; "A chat from <Month D>"; a web
  page's host.
* `detail`: one line or None: an email's subject and day, "Added <Month D>" for a file,
  a web page's title when known.
* `text`: the passage read, at most `TEXT_CHARS` characters.
* `ref`: ``{"kind", "id"}`` as the page's apps name the item (``memory-<row>``,
  ``person-<pid>``, ``file-<doc_id>``, an email's conversation id), or None (a past
  chat, a web page, or an item no longer found).
* `url`: a web page's address, else None.

The model reads each passage after its source tag, ``[S<n>]`` (`tools.tool.tag`), and
the answer cites a piece by that tag (``[S2]``, ``[S1, S3]``, ``[S1][S3]``; ``[S1, 3]``
is read as ``[S1, S3]``). A bare number in brackets is the answer's own text. Code only
resolves those markers against the pieces the turn read: an unknown number names
nothing, and a piece the answer does not mark is not cited. The answer's sources are
every piece the turn read, each with whether the answer cites it (`of_answer`).
"""

import re
from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse

from assistant.app_view import Ref
from assistant.ingest import documents
from assistant.knowledge import rag
from assistant.storage import APP_DB_PATH
from assistant.tools import when

KINDS = ("mail", "file", "memory", "person", "chat", "web")
TEXT_CHARS = 1_500  # the most of a passage a source keeps

MAIL = "mail:"
MEMORY = "memory:"
PERSON = "person:"

# One marker: a source tag, or several in one pair of brackets separated by commas: the
# first number after its S, the others with or without one.
_MARKER = re.compile(r"(?<!\\)\[S([0-9]+(?:\s*,\s*S?[0-9]+)*)\](?!\()")
_FENCE = re.compile(r"^ {0,3}(```+|~{3,})")
_CODE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)")

SAVED_MEMORY = "Saved memory"
A_FILE = "A file"  # a passage whose file is not known
A_CONTACT = "A saved contact"  # a person no longer in People
ADDED = "Added {day}"
A_CHAT = "A chat from {day}"
THEIR_EMAIL = "{first}'s email"
EMAIL_FROM = "Email from {sender}"
DETAIL_SEPARATOR = " · "


def piece(evidence, n: int, *, db_path: Path = APP_DB_PATH) -> dict:
    """The evidence `evidence` (a `knowledge.evidence.Evidence`) as the piece numbered
    `n`. Its source is resolved by its id: ``mail:``, ``memory:``, ``person:``, a web
    address, else a file's passage. Raises what a store raises when it can not be read
    (the engine keeps the piece unresolved then, `unresolved`)."""
    ev_id = evidence.id
    text = evidence.text[:TEXT_CHARS]
    if ev_id.startswith(MAIL):
        found = _mail(evidence)
    elif ev_id.startswith(MEMORY):
        row = ev_id[len(MEMORY) :]
        found = _source("memory", SAVED_MEMORY, ref=Ref("memory", f"memory-{row}"))
    elif ev_id.startswith(PERSON):
        found = _person(ev_id)
    elif _is_web(ev_id):
        found = _source(
            "web", urlparse(ev_id).netloc or ev_id, detail=evidence.title, url=ev_id
        )
    else:
        found = _file(ev_id, db_path)
    return {"n": n, "id": ev_id, **found, "text": text}


def unresolved(evidence, n: int) -> dict:
    """The piece numbered `n` for `evidence` when its source could not be resolved: its
    kind by its id, a plain name, no detail and nothing to open."""
    ev_id = evidence.id
    if ev_id.startswith(MAIL):
        found = _source("mail", EMAIL_FROM.format(sender=_sender(evidence)))
    elif ev_id.startswith(MEMORY):
        found = _source("memory", SAVED_MEMORY)
    elif ev_id.startswith(PERSON):
        found = _source("person", A_CONTACT)
    elif _is_web(ev_id):
        found = _source("web", urlparse(ev_id).netloc or ev_id, url=ev_id)
    else:
        found = _source("file", A_FILE)
    return {"n": n, "id": ev_id, **found, "text": evidence.text[:TEXT_CHARS]}


def source(numbered: dict) -> dict:
    """A piece without its evidence id: ``{"n", "kind", "name", "detail", "text", "ref",
    "url"}``, which the page reads with ``cited`` (`of_answer`)."""
    return {key: value for key, value in numbered.items() if key != "id"}


def _prose(text: str) -> Iterator[str]:
    """Ignore the literal tags in Markdown examples, as the page does."""
    fence = ""
    for line in text.splitlines():
        start = _FENCE.match(line)
        if fence:
            if start and start[1].startswith(fence) and not line[start.end() :].strip():
                fence = ""
        elif start:
            fence = start[1]
        else:
            yield _CODE.sub(" ", line)


def of_answer(pieces: list[dict], text: str) -> list[dict]:
    """Every piece of `pieces` as a source of the answer `text` (`source`), once per
    number, with ``cited``: whether the text cites it by its tag. The cited ones come
    first, in the order the text first cites them; then the rest, in the order they were
    read. A number no piece has names nothing."""
    by_number: dict[int, dict] = {}
    for piece in pieces:
        by_number.setdefault(piece["n"], piece)
    cited: list[int] = []
    # Match only actual numbers. An arbitrarily long tag in model text
    # must not raise an integer conversion error while finishing a turn.
    known = {str(n): n for n in by_number}
    for line in _prose(text):
        for marker in _MARKER.finditer(line):
            for number in marker[1].split(","):
                n = known.get(number.strip().removeprefix("S").lstrip("0"))
                if n is not None and n not in cited:
                    cited.append(n)
    rest = [n for n in by_number if n not in cited]
    return [{**source(by_number[n]), "cited": n in cited} for n in [*cited, *rest]]


# ---------- one source by its kind ----------


def _source(
    kind: str,
    name: str,
    *,
    detail: str | None = None,
    ref: Ref | None = None,
    url: str | None = None,
) -> dict:
    return {
        "kind": kind,
        "name": name,
        "detail": detail,
        "ref": None if ref is None else ref.page(),
        "url": url,
    }


def _is_web(ev_id: str) -> bool:
    return ev_id.startswith(("http://", "https://"))


def _day(moment: str | None) -> date | None:
    """The local day of a stored moment (ISO), or None when there is none."""
    if not moment:
        return None
    try:
        return datetime.fromisoformat(moment).astimezone().date()
    except ValueError:
        return None


def _sender(evidence) -> str:
    """An email's sender as its name says it: their name, else their address."""
    return evidence.sender or evidence.address or "an unknown sender"


def _mail(evidence) -> dict:
    """An email: named after its sender, by first name when the sender is in People;
    its subject and day as its detail; opened in Mail by its conversation id."""
    from assistant.people import store as people

    name = EMAIL_FROM.format(sender=_sender(evidence))
    if evidence.address:
        pid = people.resolve_handle(evidence.address)
        known = people.display_name(pid) if pid is not None else None
        if known and known.split():
            name = THEIR_EMAIL.format(first=known.split()[0])
    day = _day(evidence.date)
    parts = [evidence.title or "", when.month_day(day) if day is not None else ""]
    detail = DETAIL_SEPARATOR.join(part for part in parts if part) or None
    conversation = evidence.id[len(MAIL) :]
    return _source("mail", name, detail=detail, ref=Ref("mail", conversation))


def _person(ev_id: str) -> dict:
    """A note of a person ("person:<pid>:note:<nid>"): named by their name, opened in
    Knowledge; a person no longer in People has a plain name and nothing to open."""
    from assistant.people import store as people

    try:
        pid = int(ev_id.split(":")[1])
    except (IndexError, ValueError):
        return _source("person", A_CONTACT)
    name = people.display_name(pid)
    if name is None:
        return _source("person", A_CONTACT)
    return _source("person", name, ref=Ref("person", f"person-{pid}"))


def _file(chunk_id: str, db_path: Path) -> dict:
    """A file's passage, by its chunk id: the file by its display name, opened in
    Knowledge; a file written from a past chat is that chat, by its day. A passage of a
    file the registry does not hold (a corpus read from disk) is named by its file
    name, with nothing to open."""
    found = rag.sources_for_chunks([chunk_id]).get(chunk_id)
    if found is None:
        return _source("file", A_FILE)
    doc = documents.get(found, db_path=db_path)
    if doc is None:
        return _source("file", Path(found).name or A_FILE)
    day = _day(doc.created_at)
    words = when.month_day(day) if day is not None else None
    if doc.origin == "conversation":
        return _source("chat", A_CHAT.format(day=words) if words else "A chat")
    return _source(
        "file",
        doc.display_name or doc.title or A_FILE,
        detail=ADDED.format(day=words) if words else None,
        ref=Ref("file", f"file-{doc.doc_id}"),
    )
