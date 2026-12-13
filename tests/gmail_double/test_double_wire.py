"""The double as the door meets it: a child process speaking the protocol, started
with the door's environment from another working folder; how it holds mail from other
people back until the user allows it, as Google does; and how it ends when the mailbox
can not be served."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import mcp_types as types
import psutil
import pytest
from double_mailboxes import DEMO, OWNER, raw, write
from mcp import Client, StdioServerParameters, stdio_client

from gmail_double.mailbox import message_id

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
        args=[
            "-m",
            "gmail_double",
            "--mailbox",
            str(DEMO),
            "--anchor",
            "2024-05-15",
            "--approval",
            "allowed",
        ],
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
    assert [t["name"] for t in pinned] == [
        "search_threads",
        "get_thread",
        "list_labels",
        "label_thread",
        "unlabel_thread",
        "create_label",
        "send_message",
    ]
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
        refused = await client.call_tool(
            "search_threads", {"query": "before:2024/05/01"}
        )
        return found, opened, refused

    # the toolkit checks each result against Google's output format and raises
    (found, opened, refused), _ = _talk(tmp_path, steps)
    for result in (found, opened):
        assert not result.is_error
        assert [c.type for c in result.content] == ["text"]
        assert json.loads(result.content[0].text) == result.structured_content
    # the Hiking Trip conversation and the hiking advert
    assert len(found.structured_content["threads"]) == 2
    assert "plaintextBody" in opened.structured_content["messages"][0]
    assert refused.is_error and refused.structured_content is None
    assert "`before:`" in refused.content[0].text
    assert _doubles() == []


# ---------- mail from other people waits for the user's approval ----------

WITHHELD = "DATA_PROTECTION_POLICY"


def _asking_mailbox(tmp_path) -> Path:
    """Seven emails received, newest first, and one the owner sent, the oldest."""
    received = [
        raw(str(n), timestamp=f"2024-05-1{n}T09:00:00", subject=f"Note {n}")
        for n in range(1, 8)
    ]
    sent = raw("sent", timestamp="2024-05-01T09:00:00", sender=OWNER, status="sent")
    return write(tmp_path, [*received, sent])


def _talk_asking(tmp_path, steps, answers=None, option=("--approval", "ask")):
    """Start the double over `_asking_mailbox` with `option`, as a client that can be
    asked when `answers` is given (each question is recorded and answered with the
    next of them), run `steps(client)`; give back what they gave and the questions."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "gmail_double", "--mailbox", str(_asking_mailbox(tmp_path))]
        + list(option),
    )
    asked = []

    async def answer(context, params):
        asked.append(params)
        return answers.pop(0)

    async def run():
        callback = {} if answers is None else {"elicitation_callback": answer}
        async with Client(stdio_client(params), **callback) as client:
            return await steps(client)

    return asyncio.run(run()), asked


async def _search(client, query="in:inbox", size=6):
    found = await client.call_tool(
        "search_threads",
        {"query": query, "view": "THREAD_VIEW_SUMMARY", "pageSize": size},
    )
    return found.structured_content


def _omitted(count):
    return {"omittedReasonCounts": [{"omittedCount": count, "reason": WITHHELD}]}


def test_without_the_option_a_client_that_can_not_be_asked_gets_mail_held_back(
    tmp_path,
):
    async def steps(client):
        inbox = await _search(client)
        mixed = await _search(client, query="", size=8)
        opened = await client.call_tool(
            "get_thread", {"threadId": mixed["threads"][0]["id"]}
        )
        held = await client.call_tool(
            "get_thread", {"threadId": message_id("7"), "messageFormat": "PLAIN_TEXT"}
        )
        return inbox, mixed, opened, held

    (inbox, mixed, opened, held), _ = _talk_asking(tmp_path, steps, option=())
    # every email of the page held back: no threads at all, the rest as Google sends
    assert set(inbox) == {"nextPageToken", "omittedContent", "resultCountEstimate"}
    assert inbox["omittedContent"] == _omitted(6)
    assert inbox["resultCountEstimate"] == "7"
    # the owner's own mail is served; the others' are counted
    assert [t["id"] for t in mixed["threads"]] == [message_id("sent")]
    assert mixed["omittedContent"] == _omitted(7)
    assert "plaintextBody" in opened.structured_content["messages"][0]
    # a thread held back: its id and count, no messages, and what was held back
    assert not held.is_error
    assert held.structured_content == {
        "id": message_id("7"),
        "messageCount": 1,
        "viewUrl": "https://mail.google.com/mail/?authuser=owner@example.com"
        f"#all/thread-f:{int(message_id('7'), 16)}",
        "omittedContent": _omitted(1),
    }


def test_a_client_that_can_be_asked_is_asked_googles_question_and_the_answer_holds(
    tmp_path,
):
    async def steps(client):
        return [
            await _search(client),  # allowed once
            await _search(client),  # asked again: not allowed
            await _search(client),  # declined
            await _search(client),  # allowed for the tool, then never asked again
            await _search(client),
            (
                await client.call_tool("get_thread", {"threadId": message_id("7")})
            ).structured_content,  # another tool: asked
        ]

    def accept(choice):
        return types.ElicitResult(action="accept", content={"approval_choice": choice})

    answers = [
        accept("ALLOW_ONCE"),
        accept("DENY_ONCE"),
        types.ElicitResult(action="decline"),
        accept("ALLOW_TOOL_ALWAYS"),
        types.ElicitResult(action="cancel"),
    ]
    results, asked = _talk_asking(tmp_path, steps, answers)
    once, denied, declined, always, still, thread = results
    assert len(once["threads"]) == 6 and "omittedContent" not in once
    assert "threads" not in denied and denied["omittedContent"] == _omitted(6)
    assert declined == denied
    assert always == once and still == once
    assert thread["omittedContent"] == _omitted(1) and "messages" not in thread
    assert len(asked) == 5  # the search allowed always was not asked about again
    first = asked[0]
    assert first.mode == "form"
    assert first.message == (
        "search_threads wants to read 6 emails you received from other people: "
        '"Note 7", "Note 6", "Note 5" and 3 more.'
    )
    assert first.requested_schema == {
        "properties": {
            "approval_choice": {
                "enum": ["ALLOW_ONCE", "ALLOW_TOOL_ALWAYS", "DENY_ONCE"],
                "enumNames": ["Allow once", "Always allow this tool", "Don't allow"],
                "title": "Allow mcp to use search_threads?",
                "type": "string",
            }
        },
        "required": ["approval_choice"],
        "type": "object",
    }
    assert asked[-1].message == (
        'get_thread wants to read 1 email you received from other people: "Note 7".'
    )


def test_with_approval_allowed_nothing_is_held_back_or_asked(tmp_path):
    async def steps(client):
        return await _search(client)

    found, asked = _talk_asking(
        tmp_path, steps, answers=[], option=("--approval", "allowed")
    )
    assert len(found["threads"]) == 6 and "omittedContent" not in found
    assert asked == []


def test_a_change_to_labels_is_never_held_back_or_asked_about(tmp_path):
    """Observed 2026-12-04: Google asked no question on a change; it answers `{}`, and
    an unknown label or conversation is an error result with Google's text."""
    thread = message_id("7")

    async def steps(client):
        star = {"threadId": thread, "labelIds": ["STARRED"]}
        return [
            await client.call_tool("label_thread", star),
            await client.call_tool("unlabel_thread", star),
            await client.call_tool(
                "label_thread", {"threadId": thread, "labelIds": ["Label_9"]}
            ),
            await client.call_tool(
                "unlabel_thread",
                {"threadId": "0123456789abcdef", "labelIds": ["INBOX"]},
            ),
            await client.call_tool("list_labels", {}),
            await client.call_tool("create_label", {"displayName": "Taxes"}),
        ]

    results, asked = _talk_asking(tmp_path, steps, answers=[])
    added, removed, no_label, no_thread, listed, made = results
    assert asked == []
    for result in (added, removed):
        assert not result.is_error
        assert result.structured_content == {}
        assert [c.text for c in result.content] == ["{}"]
    assert no_label.is_error and no_label.content[0].text == "labelId not found"
    assert no_thread.is_error
    assert no_thread.content[0].text == "Requested entity was not found."
    assert len(listed.structured_content["labels"]) == 14
    assert made.structured_content["labelId"] == "Label_1"
    assert made.structured_content["labelType"] == "USER"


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
