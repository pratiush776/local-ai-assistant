"""The subset of Gmail's search words this double understands, and nothing else.

Terms are joined by "and"; `AND` between them is accepted and changes nothing. Words
match whole and ignore case (`hike` does not match `hiking`). Any other form is refused
with a message that names it: a term is never dropped in silence, because the point is
to see what the assistant's model writes.
"""

import re
from collections.abc import Callable, Collection
from datetime import datetime, timedelta

from gmail_double.mailbox import Address, Email

Match = Callable[[Email], bool]
Labels = Callable[[Email], Collection[str]]  # the ids of the labels an email has now
Named = Callable[[str], str | None]  # the id of the label a `label:` word names

UNDERSTOOD = (
    'plain words, "quoted phrases", from:, to:, subject:, is:read, is:unread, '
    "is:starred, in:inbox, in:sent, label:NAME, category:primary, category:social, "
    "category:promotions, category:updates, category:forums, each is:, in:, label: and "
    "category: with a leading - (not so), newer_than:Nd, has:attachment and AND"
)
_LEFT_OUT = ("is", "in", "label", "category")  # with a leading `-`
# `category:` words and the category labels they find (primary: its own, or none)
_CATEGORY = {
    "primary": ("CATEGORY_PERSONAL", None),
    "social": ("CATEGORY_SOCIAL",),
    "promotions": ("CATEGORY_PROMOTIONS",),
    "updates": ("CATEGORY_UPDATES",),
    "forums": ("CATEGORY_FORUMS",),
}
_DAYS = re.compile(r"^(?P<days>[0-9]+)d$")
_WORD = re.compile(r"\w+")
_OPERATOR = re.compile(r"^(?P<name>[A-Za-z_]+):(?P<value>.*)$", re.DOTALL)
_EMAIL_ADDRESS = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_GROUPING = set("(){}")


class Unsupported(ValueError):
    """The query holds a form this double does not understand."""


def words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def parse(
    query: str, now: Callable[[], datetime], labels: Labels, named: Named
) -> Match:
    """One test of an email for the whole query. `now` gives the present moment on
    the clock the mailbox's dates are written in (read once, for `newer_than:`);
    `labels` gives the labels an email has at the moment it is tested, and `named` the
    label a `label:` word names (None for none). Raises `Unsupported`, naming every
    form it does not understand."""
    tests: list[Match] = []
    refused: list[str] = []
    try:
        tokens = _tokens(query)
    except Unsupported as exc:
        tokens, refused = [], [str(exc)]
    for token in tokens:
        try:
            test = _term(token, now, labels, named)
        except Unsupported as exc:
            refused.append(str(exc))
            continue
        if test is not None:
            tests.append(test)
    if refused:
        raise Unsupported(
            f"This double does not support {'; '.join(refused)} in a search query. "
            f"It understands {UNDERSTOOD}."
        )
    return lambda email: all(test(email) for test in tests)


def _tokens(query: str) -> list[str]:
    """The query split at white space outside double quotes."""
    tokens, current, quoted = [], [], False
    for char in query:
        if char == '"':
            quoted = not quoted
        if char.isspace() and not quoted:
            if current:
                tokens.append("".join(current))
                current = []
        else:
            current.append(char)
    if quoted:
        raise Unsupported(f"an unclosed quote in {query!r}")
    if current:
        tokens.append("".join(current))
    return tokens


def _unquoted(token: str) -> str:
    return "".join(part for i, part in enumerate(token.split('"')) if i % 2 == 0)


def _term(
    token: str, now: Callable[[], datetime], labels: Labels, named: Named
) -> Match | None:
    """The test for one term, or None for the `AND` between terms."""
    if token == "AND":
        return None
    if token in ("OR", "AROUND"):
        raise Unsupported(f"`{token}`")
    if token.startswith("-"):
        operator = _OPERATOR.match(token[1:])
        if operator is None or operator["name"].lower() not in _LEFT_OUT:
            raise Unsupported(f"a leading `-` (`{token}`)")
        name, value = operator["name"].lower(), operator["value"]
        test = _operator(token, name, value, now, labels, named)
        return lambda email: not test(email)
    if token.startswith("+"):
        raise Unsupported(f"`+word` (`{token}`)")
    if _GROUPING & set(_unquoted(token)):
        raise Unsupported(f"`( )` or `{{ }}` (`{token}`)")
    operator = _OPERATOR.match(token)
    if operator is not None:
        name, value = operator["name"].lower(), operator["value"]
        return _operator(token, name, value, now, labels, named)
    if token.startswith('"') and token.endswith('"') and len(token) > 1:
        phrase = _needle(token, token[1:-1])
        return lambda email: _in(phrase, email.subject) or _in(phrase, email.body)
    if _EMAIL_ADDRESS.match(token):
        return _address_anywhere(token)
    needle = _needle(token, token)
    return lambda email: (
        _in(needle, email.subject)
        or _in(needle, email.body)
        or any(_on(needle, a) for a in email.addresses)
    )


def _operator(
    token: str,
    name: str,
    value: str,
    now: Callable[[], datetime],
    labels: Labels,
    named: Named,
) -> Match:
    if name in ("is", "in", "has"):
        test = {
            "is:unread": lambda email: "UNREAD" in labels(email),
            "is:read": lambda email: "UNREAD" not in labels(email),
            "is:starred": lambda email: "STARRED" in labels(email),
            "in:inbox": lambda email: "INBOX" in labels(email),
            "in:sent": lambda email: "SENT" in labels(email),
            "has:attachment": lambda email: bool(email.attachments),
        }.get(f"{name}:{value.lower()}")
        if test is None:
            raise Unsupported(f"`{token}`")
        return test
    if name == "category":
        categories = _CATEGORY.get(value.lower())
        if categories is None:
            raise Unsupported(f"`{token}`")
        return lambda email: _category(labels(email)) in categories
    if name == "label":
        if not value:
            raise Unsupported(f"`{token}` with nothing after it")
        if value.startswith('"') and value.endswith('"') and len(value) > 1:
            value = value[1:-1]
        label = named(value)  # a name no label has finds nothing, as in Gmail
        return lambda email: label is not None and label in labels(email)
    if name == "newer_than":
        days = _DAYS.match(value.lower())
        if days is None:
            raise Unsupported(f"`{token}` (only a number of days, such as 7d)")
        since = now() - timedelta(days=int(days["days"]))
        return lambda email: email.timestamp > since
    if name not in ("from", "to", "subject"):
        raise Unsupported(f"`{name}:` (`{token}`)")
    if not value:
        raise Unsupported(f"`{token}` with nothing after it")
    if value.startswith('"') and value.endswith('"') and len(value) > 1:
        value = value[1:-1]
    if name == "subject":
        needle = _needle(token, value)
        return lambda email: _in(needle, email.subject)
    whom = _whom(token, value)
    if name == "from":
        return lambda email: whom(email.sender)
    return lambda email: any(whom(a) for a in email.recipients)


def _category(labels: Collection[str]) -> str | None:
    """The category label among `labels`, or None when there is none."""
    return next((label for label in labels if label.startswith("CATEGORY_")), None)


def _whom(token: str, value: str) -> Callable[[Address], bool]:
    """`x` of `from:x` or `to:x`: the address itself, or words of an address or a
    display name."""
    if _EMAIL_ADDRESS.match(value):
        address = value.lower()
        return lambda a: a.address.lower() == address
    needle = _needle(token, value)
    return lambda a: _on(needle, a)


def _address_anywhere(address: str) -> Match:
    """An address as a plain term: the sender or any recipient, or in the text."""
    exact = address.lower()
    needle = words(address)
    return lambda email: (
        any(a.address.lower() == exact for a in email.addresses)
        or _in(needle, email.subject)
        or _in(needle, email.body)
    )


def _needle(token: str, text: str) -> list[str]:
    needle = words(text)
    if not needle:
        raise Unsupported(f"`{token}`, which has no word to search for")
    return needle


def _in(needle: list[str], text: str) -> bool:
    """The words of `needle` stand next to each other, in order, in `text`."""
    hay = words(text)
    n = len(needle)
    return any(hay[i : i + n] == needle for i in range(len(hay) - n + 1))


def _on(needle: list[str], address: Address) -> bool:
    return _in(needle, address.address) or (
        address.name is not None and _in(needle, address.name)
    )
