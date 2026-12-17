"""`open_space`: one of the person's spaces opened on the screen by its name, as their
own click on its row opens it, or, with no name, the list of their spaces.

It reads Knowledge through its provider (`apps.PROVIDERS`) and says what it shows in
its result (``data["shown"]``), as `screen` does: the turn engine records it and sends
the page its ``show``, and the model reads the space's text as the screen shows it
(`snapshot.render`) and answers from it. It changes only what is shown. A space is
named as a person names it (`_plain`): "my health space" is Health.
"""

import logging
import re

from assistant import apps
from assistant.app_view import BadRequest, Item, NotFound, Unreachable, What
from assistant.tools import screen
from assistant.tools.tool import Tool, ToolResult

log = logging.getLogger(__name__)

NAME = "open_space"
APP = "knowledge"
TAB = "spaces"
DESCRIPTION = (
    "Open one of the user's spaces and read what is in it. A space keeps the "
    "memories, people and files of one area of the user's life together, such as "
    "Health or Work. With no name, show the list of their spaces."
)
PARAMETERS = {
    "type": "object",
    "properties": {
        "name": {
            "type": "string",
            "description": "The space's name, such as Health. Leave it out to list "
            "the spaces.",
        }
    },
    "required": [],
}

# What the model is told (the space's text follows it, as the screen shows it), and
# what it is told when the name opens nothing.
OPENED = "The space {name} is open on the screen."
LISTED = "Opened your spaces."
NO_SPACES = "The user has no spaces yet. They make one in Knowledge, on its Spaces tab."
UNKNOWN = 'The user has no space called "{said}". Their spaces: {names}.'
SEVERAL = '"{said}" fits more than one space: {names}. Ask which one.'
NOT_READ = "The spaces could not be read now."

# The words a person puts around a space's name: "the" anywhere, "my" first, and last
# the kind of thing named ("my health space").
LEADING = frozenset({"my"})
TRAILING = frozenset({"space", "spaces"})


def _plain(said: str) -> str:
    """`said` as names are compared: case folded, its spaces squeezed, without the
    words a person puts around a name (`LEADING`, `TRAILING`), as long as one word is
    left."""
    words = [word for word in said.casefold().split() if word != "the"]
    while len(words) > 1 and words[0] in LEADING:
        words.pop(0)
    while len(words) > 1 and words[-1] in TRAILING:
        words.pop()
    return " ".join(words)


# Only a direct read of one named space, optionally followed by a request to
# list its contents. Match the whole message so a quoted command, a file name
# or an instruction in a longer request cannot supply the target.
_ITEMS = r"(?:items|files|people|memories|notes)"
_CONTENTS = (
    rf"(?:is there anything|what(?:['’]s| is)|(?:what|which|how many) {_ITEMS} are)"
)
_FOLLOWUP = (
    rf"(?:(?:(?:tell|show) me )?{_CONTENTS} (?:there|inside|in (?:it|there))|"
    rf"list (?:its|the) (?:contents|{_ITEMS})|summari[sz]e it)"
)
_READ = re.compile(
    r"(?:(?:can|could|would|will) you )?(?:please )?"
    rf"(?:(?:(?:tell me|show me|check|see) )?{_CONTENTS} (?:filed |saved )?(?:in|inside)"
    r"|(?:open|show(?: me)?|list|read|check|look (?:at|in|inside)|take a look at|"
    rf"pull up|summari[sz]e)(?: (?:the )?(?:contents of|{_ITEMS} (?:in|inside|from)))?) "
    r"(?:my |the )?(?:(?P<before>.+?) space|space (?:called |named )?(?P<after>.+?))"
    rf"(?:,? please|(?:[.?!,] | and ){_FOLLOWUP})?[.?!]?",
    re.IGNORECASE,
)
_UNCLEAR = re.compile(
    r"\b(?:and|or|then|except|but|instead|not|never|don['’]t|without|other|"
    r"my|this|that|spaces?|called|named|saying|says|about|mentions?|for|"
    r"in|from|inside|what|which|where|whose|with)\b"
    r"|^(?:a|an|any|some|I|you|it|file|note|email|document|message|reminder|screen)\b",
    re.IGNORECASE,
)


_EXCEPT = re.compile(
    r"(?:please )?(?:don['’]t|do not) open (?:the |my )?([\w][\w '-]{0,59})\. (.+)",
    re.IGNORECASE,
)


def direct_name(user: str) -> str | None:
    """The name in a direct Space lookup, from the person's current message only."""
    words = " ".join(user.split())
    exclusion = _EXCEPT.fullmatch(words)
    match = _READ.fullmatch(exclusion[2] if exclusion else words)
    if not match:
        return None
    title = match["before"] or match["after"]
    if (title[0], title[-1]) in {('"', '"'), ("“", "”"), ("'", "'"), ("‘", "’")}:
        title = title[1:-1].strip()
    if not re.fullmatch(r"[\w][\w '’\-]{0,59}", title) or _UNCLEAR.search(title):
        return None
    if exclusion:
        # Only carry a distinct positive request. A shorter name that
        # could still refer to the excluded title isn't a correction.
        blocked = set(_plain(exclusion[1]).split())
        requested = set(_plain(title).split())
        if not blocked - requested or not requested - blocked:
            return None
    return title if _plain(title) else None


def requested_name(user: str, args: dict) -> str | None:
    """Keep every word the person gave, even if the model dropped or added
    a qualifier. Leave list requests and invalid arguments alone. The tool
    still checks the full reference against the live catalog exactly once.
    """
    name = args.get("name")
    if set(args) != {"name"} or not isinstance(name, str) or not name.strip():
        return None
    return direct_name(user)


def _spaces() -> list[tuple[Item, int]]:
    """Every space of the Spaces tab in its order (the active ones first), each with
    its position on that list."""
    provider = apps.PROVIDERS[APP]
    found: list[tuple[Item, int]] = []
    cursor = None
    while True:
        listed = provider.list(TAB, None, cursor)
        found += [(item, listed.first + n) for n, item in enumerate(listed.items)]
        cursor = listed.next
        if cursor is None:
            return found


def _fitting(said: str, spaces: list[tuple[Item, int]]) -> list[tuple[Item, int]]:
    """The spaces `said` names: the one of that very name, an active one before an
    archived one; else those whose name holds every word of it."""
    wanted = _plain(said)
    named = [each for each in spaces if _plain(each[0].fields["title"]) == wanted]
    if not named:
        words = wanted.split()
        named = [
            each
            for each in spaces
            if all(word in _plain(each[0].fields["title"]).split() for word in words)
        ]
    active = [each for each in named if not each[0].fields.get("archived")]
    return active or named


def _names(spaces: list[tuple[Item, int]]) -> str:
    return ", ".join(item.fields["title"] for item, _ in spaces)


def open_named(name: object = None) -> ToolResult:
    """`open_space`: the space `name` names, opened beside the list of the spaces; with
    no name, that list. A name that fits no space, or more than one, says so and names
    the spaces there are."""
    said = " ".join(name.split()) if isinstance(name, str) else ""
    if not said:
        return screen.show_list(APP, TAB, LISTED)
    try:
        spaces = _spaces()
    except (BadRequest, Unreachable) as exc:
        log.warning("the spaces could not be read: %r", exc)
        return ToolResult(NOT_READ, failed=True)
    if not spaces:
        return ToolResult(NO_SPACES, failed=True)
    fitting = _fitting(said, spaces)
    if len(fitting) != 1:
        if fitting:
            return ToolResult(
                SEVERAL.format(said=said, names=_names(fitting)),
                data={"clarification": "What’s the full name of the space you mean?"},
                failed=True,
            )
        return ToolResult(UNKNOWN.format(said=said, names=_names(spaces)), failed=True)
    [(item, _)] = fitting
    try:
        apps.PROVIDERS[APP].open(item.ref.id)
    except NotFound:
        names = _names(spaces)
        return ToolResult(UNKNOWN.format(said=said, names=names), failed=True)
    shown = {
        "app": APP,
        "what": What(TAB, None, apps.PROVIDERS[APP].labels[TAB]),
        "rows": [(each.ref, pos) for each, pos in spaces[:25]],
        "open": item.ref,
    }
    return ToolResult(OPENED.format(name=item.fields["title"]), data={"shown": shown})


open_space = Tool(
    name=NAME,
    description=DESCRIPTION,
    parameters=PARAMETERS,
    run=open_named,
    asks=False,  # it changes only what is shown
)
