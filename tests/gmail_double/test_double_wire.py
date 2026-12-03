"""The double as the door meets it: a child process speaking the protocol, started
with the door's environment from another working folder; and how it ends when the
mailbox can not be served."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import psutil
import pytest
from double_mailboxes import DEMO, raw
from mcp import Client, StdioServerParameters, stdio_client

CONTRACT = (
    Path(__file__).resolve().parents[2] / "src" / "gmail_double" / "contract.json"
)


def _doubles() -> list[psutil.Process]:
    return [
        child
        for child in psutil.Process().children(recursive=True)
        if "gmail_double" in " ".join(child.cmdline())
    ]


def _talk(tmp_path, steps):
    """Start the double on the demo mailbox, run `steps(client)`, close; give back
    what the steps gave and the doubles that were running while they ran."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "gmail_double", "--mailbox", str(DEMO), "--anchor", "2024-05-15"],
        cwd=tmp_path,  # another working folder; the environment is the door's own
    )

    async def run():
        async with Client(stdio_client(params)) as client:
            return await steps(client), _doubles()

    return asyncio.run(run())


def test_the_tool_list_is_the_pinned_contract_and_no_child_is_left(tmp_path):
    async def steps(client):
        return (await client.list_tools()).tools

    tools, running = _talk(tmp_path, steps)
    pinned = json.loads(CONTRACT.read_text())["tools"]
    assert [t["name"] for t in pinned] == ["search_threads", "get_thread"]
    listed = [
        t.model_dump(mode="json", by_alias=True, exclude_unset=True) for t in tools
    ]
    assert listed == pinned
    assert len(running) == 1
    assert _doubles() == []


def test_one_search_and_one_open_succeed_over_the_wire(tmp_path):
    async def steps(client):
        found = await client.call_tool(
            "search_threads",
            {"query": "hiking", "view": "THREAD_VIEW_SUMMARY", "pageSize": 3},
        )
        thread_id = found.structured_content["threads"][0]["id"]
        opened = await client.call_tool("get_thread", {"threadId": thread_id})
        refused = await client.call_tool("search_threads", {"query": "newer_than:7d"})
        return found, opened, refused

    # the toolkit checks each result against Google's output format and raises
    (found, opened, refused), _ = _talk(tmp_path, steps)
    for result in (found, opened):
        assert not result.is_error
        assert [c.type for c in result.content] == ["text"]
        assert json.loads(result.content[0].text) == result.structured_content
    assert len(found.structured_content["threads"]) == 3
    assert "plaintextBody" in opened.structured_content["messages"][0]
    assert refused.is_error and refused.structured_content is None
    assert "`newer_than:`" in refused.content[0].text
    assert _doubles() == []


def _start(tmp_path, mailbox: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "gmail_double", "--mailbox", str(mailbox)],
        cwd=tmp_path,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.mark.parametrize(
    ("contents", "says"),
    [
        (None, "does not exist"),
        ("{not json", "is not valid JSON"),
        (json.dumps({"emails": [{"id": "1"}]}), "has no timestamp, sender"),
        (json.dumps({"emails": [raw("7"), raw("7")]}), "The id '7' is used twice"),
    ],
)
def test_a_missing_or_malformed_mailbox_ends_the_process_with_a_plain_sentence(
    tmp_path, contents, says
):
    mailbox = tmp_path / "mailbox.json"
    if contents is not None:
        mailbox.write_text(contents)
    ended = _start(tmp_path, mailbox)
    assert ended.returncode != 0
    assert ended.stdout == ""
    sentence = ended.stderr.strip()
    assert says in sentence
    assert "\n" not in sentence and sentence.endswith(".")
