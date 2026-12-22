"""What an operation's result tells the model names only what the model can ask for:
the strings of the modules that write results hold the name of no operation that is not
on the menu (`tools.menu`)."""

import ast
import re
from pathlib import Path

import pytest

import assistant
from assistant.tools import edits, menu, pictures, registry, videos

SOURCE = Path(assistant.__file__).parent
MODULES = sorted(
    [
        *(SOURCE / "tools").glob("*.py"),
        *(SOURCE / "mcp" / "shapers").glob("*.py"),
        SOURCE / "calendar_view.py",
        SOURCE / "reminders_view.py",
        SOURCE / "mail_view.py",
        SOURCE / "agent" / "snapshot.py",
    ]
)
# Mail's, pictures' and videos' operations are installed while the app runs.
OPERATIONS = {
    *(tool.name for tool in registry.BUILT_IN),
    "find_emails",
    "read_email",
    "mark_emails",
    pictures.NAME,
    pictures.SEQUENCE,
    edits.NAME,
    edits.ANIMATE,
    videos.NAME,
}
# A name with no "_" is an everyday word too ("screen").
HIDDEN = {n for n in OPERATIONS if "_" in n} - set(menu.BY_NAME)
_NAMED = re.compile(rf"\b({'|'.join(sorted(HIDDEN))})\b")
# What describes an operation itself, for a job's own menu and the code.
_DESCRIBES = ("DESCRIPTION", "PARAMETERS", "_PERSON_ID", "_EVENT_ID", "_NUMBER")


def _skipped(tree: ast.Module) -> set[int]:
    """The nodes that are no result's words: docstrings, and an operation's own entry
    (its `Tool(...)` and the constants that hold its description and schema)."""
    found: set[int] = set()
    for node in ast.walk(tree):
        inside: list[ast.AST] = []
        if isinstance(
            node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
        ):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                inside.append(first)
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Tool":
            inside.append(node)
        if isinstance(node, ast.Assign | ast.AnnAssign):
            names = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(
                isinstance(name, ast.Name) and name.id.endswith(_DESCRIBES)
                for name in names
            ):
                inside.append(node)
        for each in inside:
            found |= {id(part) for part in ast.walk(each)}
    return found


def _named(source: str) -> list[str]:
    tree = ast.parse(source)
    skipped = _skipped(tree)
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in skipped
        and node.value not in OPERATIONS  # the name itself, used by code
        and _NAMED.search(node.value)
    ]


@pytest.mark.parametrize("path", MODULES, ids=lambda path: path.stem)
def test_a_result_names_no_operation_the_model_can_not_ask_for(path):
    assert _named(path.read_text(encoding="utf-8")) == []


def test_the_check_reads_a_sentence_and_leaves_an_entry_and_a_docstring():
    assert _named('SAID = "Call read_email with its number."') != []
    assert _named('NAME = "read_email"') == []
    assert _named('"""`read_email` opens one."""') == []
    assert _named('t = Tool(name="x", description="see read_email")') == []
