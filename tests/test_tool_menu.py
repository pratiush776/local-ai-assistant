"""The menu of tools, exactly as the model reads it.

The menu is part of every request, so its text is pinned in `tool_menu.json`: a change
to a tool's name, description or parameters, or to the order of the tools, shows up as a
diff of that file. Such a change is made on purpose, with the model's behaviour measured
before and after.
"""

import json
from pathlib import Path

from assistant.mcp import client as mcp_client

PINNED = Path(__file__).with_name("tool_menu.json")


def as_pinned(menu: list[dict]) -> str:
    """The menu as the pinned file holds it: the order of the tools and of every key
    counts, because the model reads the menu as text."""
    return json.dumps(menu, indent=1, ensure_ascii=False) + "\n"


def test_the_menu_the_model_reads_is_the_pinned_one():
    assert as_pinned(mcp_client.SCHEMAS) == PINNED.read_text()
