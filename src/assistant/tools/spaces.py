"""`open_space`: one of the person's spaces opened on the screen by its name, as their
own click on its row opens it, or, with no name, the list of their spaces.

It reads Knowledge through its provider (`apps.PROVIDERS`) and says what it shows in
its result (``data["shown"]``), as `screen` does: the turn engine records it and sends
the page its ``show``, and the model reads the space's text as the screen shows it
(`snapshot.render`) and answers from it. It changes only what is shown. A space is
named as a person names it (`_plain`): "my health space" is Health.
"""

import logging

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


def names_one(said: str) -> bool:
    """Whether `said` names a space of theirs, or more than one (which `open_named`
    then asks about). Knowledge that can not be read raises `Unreachable`."""
    try:
        return bool(_plain(said) and _fitting(said, _spaces()))
    except BadRequest as exc:
        raise Unreachable(str(exc)) from exc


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
                SEVERAL.format(said=said, names=_names(fitting)), failed=True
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
