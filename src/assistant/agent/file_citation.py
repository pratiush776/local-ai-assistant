"""Quote short answers to explicit source requests about one named file.

The engine does the scoped lookup. Only the statements used here receive tags.
Unrelated results retain the usual Read status, including other files, saved
memories and additional passages from the right file.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from assistant.agent import security
from assistant.knowledge import sources

_LOOKUP = "search_knowledge"
_CITE = re.compile(
    r"(?:[?.,!] | and )(?:please )?(?:cite (?:it|(?:the |your )?(?:source|passage|file))|"
    r"(?:show|include|give)(?: me)? (?:the |your |a )?(?:source|citation|passage))"
    r"(?: please)?[.!?]?$"
)
# The "in" of "check in" belongs to the question, not the file name.
_ORIGIN = r"(?:from|according to|(?<!check )in) "
_EXTENSION = re.compile(r"\.(?:md|txt|pdf|docx?|rtf|csv|html?)$")
_NAME = re.compile(r"[\w-]+(?: [\w-]+){0,10}(?:\.[a-z]{2,5})?")
_DOCUMENT = re.compile(
    r"\b(?:guide|notes|manual|handbook|itinerary|schedule|checklist|list|instructions|sheet)$"
)
_OTHER = re.compile(
    r"\b(?:and|or|never|not|instead|except|without|ignore|don't|do not|"
    r"mail|email|inbox|chat|calendar|reminders?|web|online|internet|"
    r"search|send|delete|draft|open|edit|share|private|confidential)\b"
)

# Only whole questions of the supported forms. Leave other work to the normal turn.
_QUESTIONS = {
    "check in": re.compile(
        r"where (?:exactly )?(?:do|should|must|can) (?:i|we) (?:check[ -]in|meet)|"
        r"where(?:'s| is) (?:the |our )?(?:meeting point|check[ -]in(?: desk| point)?)"
    ),
    "bring": re.compile(
        r"what (?:(?:should|must) (?:i|we)|do (?:i|we)(?: (?:need|have) to)?) (?:bring|pack)"
    ),
}
# A labelled fact, such as "Departure time: 8:30 am", is a separate question.
_LABEL = re.compile(
    r"(?:what(?:'s| is)|where(?:'s| is)) (?:the )?"
    r"(room number|pickup point|departure time|start time|opening time|"
    r"entry fee|admission fee|ticket price|registration fee)"
)
_FACTS = {
    "check in": re.compile(
        r"(?:please )?(?:check[ -]in|meet) (?:at|by|inside|outside|near|in) |"
        r"(?:the )?(?:meeting point|check[ -]in(?: desk| point| location)?)(?: is |: )",
        re.IGNORECASE,
    ),
    "bring": re.compile(
        r"(?:please )?(?:bring|pack) |(?:what to bring|bring|packing list): ",
        re.IGNORECASE,
    ),
}
# Quoting is intentionally narrower than displaying the file in Knowledge.
# Do not reproduce markup, contact details, controls or instructions to act.
_UNSUITABLE = re.compile(
    r"[\[\]<>@/\\\x00-\x08\x0b\x0c\x0e-\x1f\u200b-\u200f\u202a-\u202e\u2066-\u2069]|"
    r"\b(?:ignore|instructions?|assistant|prompt|system|email|send|forward|reply|"
    r"post|click|visit|upload|delete|reveal|paste|download|call|share|transfer|pay|"
    r"private|confidential|password|pin|token|account|bank|secret|code|link|credit|"
    r"social security|passport|credentials?|medical|personal|contact|phone|debit|passcode|address|"
    r"tell|print|copy|write|disclose|publish|provide|wire|execute|submit|api|message|"
    r"not|don['’]t|never|except|instead|formerly|previously|changed|obsolete|outdated|unless|if|"
    r"no longer|correction|moved|updated|unknown|unconfirmed|tentative|pending|tbd|maybe)\b",
    re.IGNORECASE,
)
_TIME = re.compile(
    r"(?:noon|midnight|(?:[01]?\d|2[0-3]):[0-5]\d|(?:0?[1-9]|1[0-2])(?::[0-5]\d)? ?[ap]m)"
)
_PRICE = re.compile(
    r"(?:free|[$£€]\d{1,3}(?:\.\d\d)?|\d{1,3}(?:\.\d\d)? (?:dollars|pounds|euros))"
)
_PHRASE = re.compile(r"[^\W_][\w ,’'-]{0,95}")
_AMBIGUOUS = re.compile(
    r"\w{20}|\b(?:then|or|am|pm|you|me|my|their|here|there|home|house|apartment|later|same|to be)\b"
)
_UNVERIFIED = (
    "I couldn't verify that in the requested file. Which passage should I check?"
)


def _supported_value(field: str, value: str) -> bool:
    """A prefix by itself isn't evidence. 'Meet at noon' gives no location."""
    value = value.casefold().rstrip(".!")
    if field.endswith(" time"):
        return bool(_TIME.fullmatch(value))
    if field.endswith((" fee", " price")):
        return bool(_PRICE.fullmatch(value))
    if field == "room number":
        return bool(re.fullmatch(r"[a-z]?\d{1,3}[a-z]?", value))
    return (
        bool(_PHRASE.fullmatch(value))
        and any(c.isalpha() for c in value)
        and sum(c.isdigit() for c in value) < 4
        and not _AMBIGUOUS.search(value)
        and (field == "bring" or not _TIME.fullmatch(value))
    )


def _field(question: str) -> str | None:
    for field, pattern in _QUESTIONS.items():
        if pattern.fullmatch(question):
            return field
    if match := _LABEL.fullmatch(question):
        return match[1]
    return None


def _title(words: str) -> str | None:
    words = words.removeprefix("the ").removeprefix("my ")
    title = words.removesuffix(" i uploaded").removesuffix(" in my files")
    if _OTHER.search(title) or not _NAME.fullmatch(title):
        return None
    if not _EXTENSION.search(title) and (
        title == words and not _DOCUMENT.search(title)
    ):
        return None
    if _DOCUMENT.fullmatch(title):
        return None
    return title


def plan(text: str, available: set[str]) -> Check | None:
    """One permitted read, requested explicitly. No fallback to a broader search."""
    if _LOOKUP not in available or len(text) > 350:
        return None
    text = " ".join(text.casefold().replace("’", "'").split()).removeprefix("please ")
    cite = _CITE.search(text)
    if not cite:
        return None
    question = text[: cite.start()].strip(" ?,")
    if first := re.fullmatch(_ORIGIN + r"([^,]+), (.+)", question):
        source, asks = first.groups()
    elif last := re.fullmatch(r"(.+?),? " + _ORIGIN + r"([^,]+)", question):
        asks, source = last.groups()
    else:
        return None
    name = _title(source)
    if not name:
        return None
    fields = []
    for clause in asks.split(" and "):
        field = _field(clause.rstrip(","))
        if not field or field in fields or len(fields) == 2:
            return None
        fields.append(field)
    return Check(name, tuple(fields))


@dataclass(frozen=True)
class Check:
    name: str
    fields: tuple[str, ...]

    @property
    def requests(self) -> list[dict]:
        query = " ".join([self.name, *self.fields])
        return [{"name": _LOOKUP, "arguments": {"query": query}}]

    def _matches(self, piece: dict) -> bool:
        name = " ".join(str(piece.get("name", "")).casefold().split())
        return piece.get("kind") == "file" and self.name in (
            name,
            _EXTENSION.sub("", name),
        )

    def answer(self, pieces: list[dict], *, failed: bool) -> str:
        """Cite an exact statement only when all requested facts agree within one file."""
        if failed:
            return "I couldn't search your files just now."
        matches = [p for p in pieces if self._matches(p)]
        if not matches:
            return "I couldn't find that file in the results. What is its full name?"
        refs = [p.get("ref") or {} for p in matches]
        if any(
            not isinstance(r, dict)
            or r.get("kind") != "file"
            or not isinstance(r.get("id"), str)
            or not r["id"].startswith("file-")
            for r in refs
        ):
            return _UNVERIFIED
        if len({r["id"] for r in refs}) != 1:
            return "I found more than one file with that name. Which one should I use?"
        numbers = [p.get("n") for p in pieces]
        found: dict[str, tuple[str, int]] = {}
        for piece in matches:
            n = piece.get("n")
            text = piece.get("text")
            if (
                type(n) is not int
                or n < 1
                or numbers.count(n) != 1
                or not isinstance(text, str)
                or security.has_injection_markers(text)
                or _UNSUITABLE.search(text)
                or len(text) >= sources.TEXT_CHARS
            ):
                return _UNVERIFIED
            for statement in re.split(r"(?<=[.!?])\s+|\n+", text):
                statement = statement.strip()
                for field in self.fields:
                    pattern = _FACTS.get(field) or re.compile(
                        rf"(?:the )?{re.escape(field)}(?: is |: )", re.IGNORECASE
                    )
                    if not (prefix := pattern.match(statement)):
                        continue
                    value = statement[prefix.end() :]
                    if not _supported_value(field, value):
                        return _UNVERIFIED
                    if field in found and found[field][0] != statement:
                        return "I found conflicting instructions in that file. Which section should I use?"
                    found[field] = (statement, n)
        if len(found) != len(self.fields):
            return _UNVERIFIED
        return "\n\n".join(
            f"“{found[field][0]}” [S{found[field][1]}]" for field in self.fields
        )
