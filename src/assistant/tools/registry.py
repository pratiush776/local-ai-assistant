"""Every operation the app can carry out for the model (a `Tool`), and the one way to
run one (`run`).

They are the built-in tools (`BUILT_IN`) with the groups of outside tools that
`install` puts among them, each group from one outside server (its `source`). In a chat
the model reads a menu of its own, the thirteen entries of `tools.menu` (`menu`): what
it asks for there becomes one of these operations. A job with a scope of its own reads
the operations of that scope.

A request is settled once, when it is received (`settle`): the operation an entry
means, what it names relative to that moment, and the question waiting in the chat it
corrects, are fixed before it is recorded. It is checked before anything runs, and
before anybody is asked to approve it (`check`): a name that is no tool, a required
argument left out, or an argument the tool does not take is refused in plain words, so
the model can correct the request. Then the tool's own `check`, when it has one, says
whether the values can be carried out.
"""

import logging
import threading
from collections.abc import Collection, Iterable

from assistant import volatile
from assistant.tools import (
    calendar,
    compute,
    day,
    knowledge,
    mail,
    people,
    reminders,
    screen,
    spaces,
    store,
    web,
)
from assistant.tools import menu as entries
from assistant.tools.tool import (
    Card,
    Failure,
    Needless,
    Tool,
    ToolResult,
    generic_card,
)

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)

NOT_READ = "Nothing was done: this request could not be read. Say it another way."

# The outside tools that run on this Mac all the same: their pictures stay here.
_ON_THIS_MAC = frozenset({"pictures", "videos"})

BUILT_IN: tuple[Tool, ...] = (
    knowledge.search_knowledge,
    knowledge.deep_search,
    spaces.open_space,  # beside the searches: a space is asked for by its name
    day.day,
    calendar.list_events,
    calendar.find_event,
    calendar.add_event,
    calendar.update_event,
    calendar.delete_event,
    calendar.create_calendar_event,
    compute.calculate,
    compute.shift_date,
    compute.days_between,
    web.web_search,
    web.web_fetch,
    reminders.list_reminders,
    reminders.add_reminder,
    reminders.add_reminder_from_now,
    reminders.update_reminder,
    reminders.delete_reminder,
    screen.screen,  # on any app: before the mail tools that sit before draft_email
    mail.draft_email,
    mail.list_drafts,
    mail.update_draft,
    mail.delete_draft,
    people.find_people,
    people.recent_people_notes,
    people.add_person,
    people.update_person,
    people.delete_person,
)


def _index(tools: tuple[Tool, ...]) -> dict[str, Tool]:
    """The tools by name. Two tools with one name is an error."""
    by_name: dict[str, Tool] = {}
    for tool in tools:
        if tool.name in by_name:
            raise ValueError(f"two tools are named {tool.name!r}")
        by_name[tool.name] = tool
    return by_name


TOOLS: tuple[Tool, ...] = BUILT_IN  # every operation, in order
_BY_NAME = _index(TOOLS)

# The installed groups of outside tools, in the order they were installed: the source,
# its tools, and the built-in tool they sit before.
_groups: list[tuple[str, tuple[Tool, ...], str | None]] = []
_lock = threading.Lock()


def _arranged(
    groups: list[tuple[str, tuple[Tool, ...], str | None]],
) -> tuple[Tool, ...]:
    """The built-in tools with every group directly before the built-in tool it names,
    and the groups that name none at the end, each place in the order installed."""
    built_in = {tool.name for tool in BUILT_IN}
    menu: list[Tool] = []
    for tool in BUILT_IN:
        for _, tools, before in groups:
            if before == tool.name:
                menu.extend(tools)
        menu.append(tool)
    for _, tools, before in groups:
        if before not in built_in:
            menu.extend(tools)
    return tuple(menu)


def _replace(groups: list[tuple[str, tuple[Tool, ...], str | None]]) -> None:
    """Make `groups` the installed groups: the menu and its index are built first and
    swapped in together, so a clash leaves both as they were."""
    global TOOLS, _BY_NAME
    tools = _arranged(groups)
    by_name = _index(tools)
    _groups[:] = groups
    TOOLS, _BY_NAME = tools, by_name


def _sourced(source: str, tools: Iterable[Tool]) -> tuple[Tool, ...]:
    """`tools` as a tuple; a tool that does not carry `source` raises `ValueError`."""
    tools = tuple(tools)
    for tool in tools:
        if tool.source != source:
            raise ValueError(
                f"the tool {tool.name!r} has the source {tool.source!r}, not {source!r}"
            )
    return tools


def install(source: str, tools: Iterable[Tool], before: str | None = None) -> None:
    """Put the tools of the outside server `source` among the operations, one group directly
    before the built-in tool named `before`, or at the end when `before` is None or
    names no built-in tool. Every tool must carry `source`, and a name already
    taken raises `ValueError`.

    None of `install`, `remove` and `swap` is called while a turn is running: a turn
    reads the operations and their index as one."""
    tools = _sourced(source, tools)
    with _lock:
        _replace([*_groups, (source, tools, before)])


def remove(source: str) -> None:
    """Take away the group of the outside server `source` (nothing when it has
    none)."""
    with _lock:
        _replace([group for group in _groups if group[0] != source])


def swap(
    source: str, tools: Iterable[Tool], before: str | None = None
) -> tuple[tuple[Tool, ...], str | None] | None:
    """Put the tools of `source` in place of the group `source` has, in that
    group's place, and give back the group taken off (its tools and its `before`); when
    `source` has no group, put them on as `install` does and give back None. The same
    checks as `install`: every tool carries `source`, and a name already taken
    (outside the group taken off) raises `ValueError` and changes nothing."""
    tools = _sourced(source, tools)
    with _lock:
        groups = list(_groups)
        at = next((i for i, g in enumerate(groups) if g[0] == source), None)
        if at is None:
            _replace([*groups, (source, tools, before)])
            return None
        _, earlier, earlier_before = groups[at]
        groups[at] = (source, tools, before)
        _replace(groups)
        return earlier, earlier_before


def get(name: str) -> Tool | None:
    """The tool called `name`, or None."""
    privacy = volatile.current.get()
    tool = _BY_NAME.get(name)
    if privacy is None or tool is None:
        return tool
    if tool.source in {"pictures", "videos"}:
        # Never use a closure bound to the regular media queue.
        return privacy.media.get(name)
    if name in {
        "screen",
        "erase_memory",
        "add_person",
        "update_person",
        "delete_person",
    }:
        return None
    if not privacy.knowledge and name in {
        "search_knowledge",
        "deep_search",
        "open_space",
        "find_people",
        "recent_people_notes",
    }:
        return None
    return tool


def consent(name: str) -> str | None:
    """Disclose outbound and durable effects even for ordinarily free reads."""
    if volatile.current.get() is None:
        return None
    tool = get(name)
    if not tool or tool.source in _ON_THIS_MAC:
        return None
    if name == "web_search":
        return "The search provider will receive this query and may keep it."
    if name == "web_fetch":
        return "This contacts the website. It may keep a record of the request."
    if tool.source:
        return (
            "This sends the details shown to a connected service. It may keep a record."
        )
    if tool.asks:
        return "This change will remain after you end the private chat."
    return None


def needs_press(name: str) -> bool:
    """Whether a yes in words is not enough for the change the tool `name` makes: what
    can not be taken back here, because it deletes for good, sends or happens at an
    outside service, takes the button of its card. A name that is no tool does too."""
    tool = get(name)
    if tool is None or tool.sends or (tool.deletes and not tool.undo):
        return True
    return tool.source is not None and tool.source not in _ON_THIS_MAC


def names() -> frozenset[str]:
    """The name of every operation there is now."""
    return frozenset(name for name in _BY_NAME if get(name) is not None)


def asks(name: str, args: dict) -> bool:
    """Whether this request waits for the user's decision before it runs: its tool asks
    and the request is not one the tool lets run at once (`Tool.free`). A name that is
    no tool, or a `free` that raises (logged), asks."""
    tool = get(name)
    if tool is None or consent(name):
        return True
    if not tool.asks or tool.free is None:
        return tool.asks
    try:
        return not tool.free(args)
    except Exception:
        log.exception("whether the tool %s asks could not be read", name)
        return True


def menu(names: Collection[str] | None = None) -> list[dict]:
    """The menu the model reads: the thirteen entries (`tools.menu`), always all of
    them, or, when `names` is given (a job's scope), the entries of those operations."""
    if names is None:
        return [ask.entry() for ask in entries.ASKS]
    return [
        selected.entry()
        for t in TOOLS
        if t.name in names and (selected := get(t.name)) is not None
    ]


def _quoted(names: list[str]) -> str:
    return ", ".join(f"'{n}'" for n in names)


def settle(name: str, args: dict, *, waiting: dict | None) -> dict:
    """The request of the model as it is recorded, by its keys: the operation it means
    and that one's arguments (``name``, ``arguments``) and, where they are not what the
    model wrote, its own words (``said``: a name and arguments). One that means no
    operation keeps the model's words as its name and arguments, with the reason it is
    refused for (``refused``), ``outside_text`` when that quotes others' text, and
    ``needless`` when the app does it by itself (`Needless`)."""
    asked = entries.BY_NAME.get(name)
    if asked is not None and _shape(name, asked.parameters, args) is not None:
        # an operation may share its name with an entry: it is taken as it is
        operation = get(name)
        if operation and _shape(name, operation.parameters, args) is None:
            asked = None
    if asked is None:
        operation, settled = settled_operation(name, args, waiting=waiting)
        return {"name": operation, "arguments": settled}
    try:
        misshapen = _shape(name, asked.parameters, args)
        if misshapen is not None:
            raise Failure(misshapen)
        operation, given = asked.into(args, waiting)
    except Failure as failure:
        marks = {}
        if failure.outside_text:
            marks["outside_text"] = True
        if isinstance(failure, Needless):
            marks["needless"] = True
        return {"name": name, "arguments": args, "refused": str(failure), **marks}
    except Exception:
        log.exception("the request %s could not be made an operation", name)
        return {"name": name, "arguments": args, "refused": NOT_READ}
    operation, settled = settled_operation(operation, given, waiting=waiting)
    said = {"name": name, "arguments": args}  # its keys in the order it wrote them
    request = {"name": operation, "arguments": settled}
    return said if request == said else {**request, "said": said}


def settled_operation(
    name: str, args: dict, *, waiting: dict | None
) -> tuple[str, dict]:
    """An operation's name and arguments as they are recorded: the tool's own `settle`
    of them and of the question `waiting` in the chat that the request may correct
    (``{"id", "name", "arguments"}``, or None), else the request as it is. A name that
    is no tool, or a `settle` that raises (logged), gives the request as it is, for
    `check` to refuse what it can not read."""
    tool = get(name)
    if tool is None or tool.settle is None:
        return name, args
    try:
        return tool.settle(args, waiting)
    except Exception:
        log.exception("the request of the tool %s could not be settled", name)
        return name, args


def _shape(name: str, parameters: dict, args: dict) -> str | None:
    """Why `args` do not fit the schema `parameters` of `name`, or None: missing
    arguments before unknown ones, each list in the schema's order."""
    taken = list(parameters.get("properties", {}))
    required = [p for p in taken if p in parameters.get("required", ())]
    missing = [p for p in required if p not in args]
    if missing:
        return (
            f"Error: {name} was called without {_quoted(missing)}. "
            f"It needs: {', '.join(required)}."
        )
    unknown = [a for a in args if a not in taken]
    if unknown:
        offered = (
            f"Its arguments: {', '.join(taken)}." if taken else "It takes no arguments."
        )
        return f"Error: {name} has no argument {_quoted(unknown)}. {offered}"
    return None


def check(name: str, args: dict) -> str | None:
    """Why this request can not run as asked, or None. First its shape against the
    tool's schema (`_shape`). Then the tool's own `check` of the values, when it has one: its `Failure` is
    the reason; anything else it raises is logged and given as an error."""
    tool = get(name)
    if tool is None:
        return f"Error: No such tool: {name}"
    misshapen = _shape(name, tool.parameters, args)
    if misshapen is not None:
        return misshapen
    if tool.check is not None:
        try:
            store.ensure_ready()
            tool.check(**args)
        except Failure as failure:
            return str(failure)
        except Exception as exc:
            log.exception("the check of the tool %s failed", name)
            return f"Error: {exc}"
    return None


def card(name: str, args: dict) -> Card:
    """The question the user is asked before the request runs: the tool's own `card`,
    else `generic_card`. It is asked after `check`, so the tool's card can read the
    request; if it fails anyway (its `Failure`, or anything else, which is logged), the
    generic card asks, so a request never reaches the user without one. A tool no
    longer on the menu has the generic card too. A web request (it asks in a private
    chat, and after text written by others, `security.web_warning`) shows its search
    words or its address under the question of its own."""
    tool = get(name)
    source = tool.source if tool is not None else None
    if name in ("web_search", "web_fetch"):
        search = name == "web_search"
        return Card(
            kind="other",
            title="Search the web?" if search else "Visit this page?",
            action="Search" if search else "Visit",
            rows=generic_card(name, args, source).rows,
            note=None,
            done="Searched" if search else "Visited",
            not_done="Skipped",
            failed="Request failed",
        )
    if tool is not None and tool.card is not None:
        try:
            store.ensure_ready()
            return tool.card(args)
        except Failure:
            pass  # what it names is gone since: the generic card asks
        except Exception:
            log.exception("the card of the tool %s failed", name)
    return generic_card(name, args, source)


def run(name: str, args: dict) -> ToolResult:
    """Run one request and give back its result. A request `check` refuses runs
    nothing; a tool that fails (its `Failure`, or any other exception, which is
    logged) gives a failed result the model reads."""
    refused = check(name, args)
    if refused is not None:
        return ToolResult(refused, failed=True)
    tool = get(name)
    if tool is None:
        return ToolResult("This tool is unavailable.", failed=True)
    try:
        store.ensure_ready()
        result = tool.run(**args)
    except Failure as failure:
        return ToolResult(str(failure), failed=True)
    except Exception as exc:
        log.exception("the tool %s failed", name)
        return ToolResult(f"Error: {exc}", failed=True)
    return result if isinstance(result, ToolResult) else ToolResult(result)
