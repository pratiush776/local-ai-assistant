"""The hub (`assistant.mcp.hub`): connections to outside servers on a thread of their
own, and calls that never raise and never hang. Every test of a call runs over a real
child process (tests/mcp_servers/tools_server.py), so the protocol goes over the wire,
but for the calls over a connection that asks its questions from a task of its own
(`_SessionAsking`); the answer to a server's question is also tested alone."""

import asyncio
import dataclasses
import json
import logging
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest

from assistant.mcp import demo, hub, keychain, settings
from assistant.mcp.hub import Hub
from assistant.mcp.settings import Definition, Entry, Server
from gmail_double.mailbox import message_id

SCRIPT = Path(__file__).with_name("mcp_servers") / "tools_server.py"
TEXT = {"text": {"type": "string"}}


def entry(name, tool=None, properties=None, required=(), **labels) -> Entry:
    labels.setdefault("asks", False)
    return Entry(
        name=name,
        tool=tool or name,
        description=f"The {name} tool.",
        parameters={
            "type": "object",
            "properties": properties or {},
            "required": list(required),
        },
        **labels,
    )


ECHO = entry("echo", properties=TEXT, required=["text"])
SLOW = entry("slow", properties={"seconds": {"type": "number"}}, required=["seconds"])
PID = entry("pid")


def local(*entries, **overrides) -> Server:
    settings = {"command": sys.executable, "args": (str(SCRIPT),), **overrides}
    return Server(
        name="tools",
        definition=Definition(service="Tools", entries=entries),
        **settings,
    )


@pytest.fixture(autouse=True)
def _quick_retries(monkeypatch):
    monkeypatch.setattr(hub, "RETRY_FIRST_SECONDS", 0.05)
    monkeypatch.setattr(hub, "RETRY_MOST_SECONDS", 0.2)


@pytest.fixture
def started():
    """Start a hub over the given servers; every hub is stopped after the test."""
    hubs: list[Hub] = []

    def start(*servers, **options) -> Hub:
        made = Hub(list(servers), **options)
        hubs.append(made)
        made.start()
        return made

    yield start
    for made in hubs:
        made.stop()


def until(check, seconds=5.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = check()
        if found:
            return found
        time.sleep(0.02)
    raise AssertionError("it did not happen in time")


def state(h: Hub) -> str:
    [server] = h.status()
    return server.state


def test_a_call_that_works_and_the_status_is_ready(started):
    h = started(local(ECHO))
    result = h.call("tools", ECHO, {"text": "hello"})  # waits for the first connect
    assert result == '{"result":"hello"}'
    assert result.failed is False
    [status] = h.status()
    assert (status.name, status.state, status.reason) == ("tools", "ready", None)
    assert [(e.name, e.on, e.reason) for e in status.entries] == [("echo", True, None)]


def test_the_servers_own_error_is_its_text_failed(started):
    oops = entry("oops")
    result = started(local(oops)).call("tools", oops, {})
    assert result == "Error executing tool oops: the mailbox is locked"
    assert result.failed is True


def test_a_slow_tool_times_out_and_a_later_call_works(started):
    asking = entry(
        "slow_write",
        tool="slow",
        properties=SLOW.parameters["properties"],
        required=["seconds"],
        asks=True,
    )
    h = started(local(SLOW, ECHO, asking, call_seconds=0.4))
    late = h.call("tools", SLOW, {"seconds": 1.5})
    assert late == "tools did not answer within 0.4 s. The call was cancelled."
    assert late.failed is True
    assert h.call("tools", asking, {"seconds": 1.5}) == (
        "tools did not answer within 0.4 s. The call was cancelled. "
        "It may or may not have been carried out."
    )
    assert h.call("tools", ECHO, {"text": "still here"}) == '{"result":"still here"}'


def test_a_server_that_dies_during_a_call_is_reconnected(started):
    die = entry("die")
    h = started(local(die, ECHO))
    assert h.call("tools", ECHO, {"text": "one"}).failed is False
    [before] = h.status()
    lost = h.call("tools", die, {})
    assert lost == "The connection to tools was lost during the call."
    assert lost.failed is True
    until(lambda: h.status()[0].state == "ready" and h.status()[0].since > before.since)
    assert h.call("tools", ECHO, {"text": "two"}) == '{"result":"two"}'


def test_a_command_that_does_not_exist_is_down_and_calls_say_so(started):
    began = time.monotonic()
    h = started(local(ECHO, command="no-such-command-for-the-door"))
    assert time.monotonic() - began < 0.5  # `start` returned at once
    result = h.call("tools", ECHO, {"text": "x"})
    assert result == (
        "tools is not connected right now (the command "
        "'no-such-command-for-the-door' was not found). Nothing was read."
    )
    assert result.failed is True
    asking = entry("echo", properties=TEXT, required=["text"], asks=True)
    assert h.call("tools", asking, {"text": "x"}).endswith("Nothing was done.")
    [status] = h.status()
    assert status.state in {"down", "starting"}  # it keeps trying
    until(lambda: h.status()[0].state == "down")
    assert (
        h.status()[0].reason
        == "the command 'no-such-command-for-the-door' was not found"
    )


def test_an_entry_that_does_not_fit_is_switched_off_and_the_others_work(started):
    loud = entry(
        "loud_echo",
        tool="echo",
        properties={**TEXT, "loud": {"type": "boolean"}},
        required=["text"],
    )
    h = started(local(loud, ECHO))
    assert h.call("tools", loud, {"text": "x"}) == (
        "This tool changed on tools and is switched off until it is reviewed "
        "(the server's 'echo' takes no argument 'loud')."
    )
    assert h.call("tools", ECHO, {"text": "x"}) == '{"result":"x"}'
    [status] = h.status()
    assert [(e.name, e.on) for e in status.entries] == [
        ("loud_echo", False),
        ("echo", True),
    ]


@pytest.mark.parametrize(
    ("the_entry", "reason"),
    [
        (entry("x", tool="gone"), "the server has no tool 'gone'"),
        (
            entry(
                "x",
                tool="search",
                properties={"query": {"type": "string"}},
                required=["query"],
                constants={"size": 3},
            ),
            "the server's 'search' takes no argument 'size'",
        ),
        (
            entry(
                "x",
                tool="search",
                properties={"query": {"type": "integer"}},
                constants={"page_size": 3},
            ),
            "the argument 'query' has another type on the server",
        ),
        (
            entry(
                "x",
                tool="search",
                properties={"query": {"type": "string"}},
                constants={"page_size": 3},
            ),
            "the server requires an argument this entry may leave out",
        ),
        (
            entry(
                "x",
                tool="search",
                properties={"query": {}},
                required=["query"],
                constants={"page_size": 3},
            ),
            None,
        ),
    ],
)
def test_the_fit_of_an_entry(the_entry, reason):
    search = SimpleNamespace(
        name="search",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "page_size": {"type": "integer"},
            },
            "required": ["query", "page_size"],
        },
    )
    assert hub.fit(the_entry, None if the_entry.tool == "gone" else search) == reason


def test_a_result_that_breaks_its_declared_format(started):
    broken = entry("broken")
    result = started(local(broken)).call("tools", broken, {})
    assert result == "tools returned a result that does not match its own description."
    assert result.failed is True


def test_a_server_that_asks_for_the_model_is_refused(started):
    ask = entry("ask_model")
    result = started(local(ask)).call("tools", ask, {})
    assert result == "tools asked for something this assistant does not provide."
    assert result.failed is True


def test_an_error_of_the_protocol_gives_the_servers_message_cut_short():
    h = Hub([local(ECHO)])
    live = h._live["tools"]
    refused = hub.MCPError(-32602, "Invalid  query:\n" + "x" * 400)

    result = h._outcome(live, ECHO, refused)

    assert result.failed is True
    assert result.startswith("tools answered with an error: Invalid query: xxx")
    assert len(result) == len("tools answered with an error: ") + hub.ERROR_MOST


@pytest.mark.parametrize("gone", [hub.ClosedResourceError(), hub.BrokenResourceError()])
def test_a_stream_that_closed_under_a_call_is_a_lost_connection(gone):
    h = Hub([local(ECHO)])
    live = h._live["tools"]

    result = h._outcome(live, ECHO, gone)

    assert result == "The connection to tools was lost during the call."
    assert result.failed is True
    assert live.wake.is_set()  # the supervisor is told to connect again


def test_calls_from_several_threads_run_at_most_four_at_once(started):
    h = started(local(SLOW))
    assert h.call("tools", SLOW, {"seconds": 0}) == '{"result":"late"}'
    results = []
    began = time.monotonic()
    threads = [
        threading.Thread(
            target=lambda: results.append(h.call("tools", SLOW, {"seconds": 0.4}))
        )
        for _ in range(5)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    took = time.monotonic() - began
    assert results == ['{"result":"late"}'] * 5
    assert 0.8 <= took < 1.6  # four at once, then the fifth


def test_after_stop_no_child_process_is_left(started):
    h = started(local(PID))
    pid = int(h.call("tools", PID, {}).removeprefix('{"result":').removesuffix("}"))
    assert psutil.pid_exists(pid)
    began = time.monotonic()
    h.stop()
    assert time.monotonic() - began < hub.STOP_SECONDS
    gone = (
        not psutil.pid_exists(pid)
        or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    )
    assert gone
    assert not any(t.name == "mcp-door" and t.is_alive() for t in threading.enumerate())
    assert h.call("tools", PID, {}) == (
        "tools is not connected right now (it is stopped). Nothing was read."
    )


def test_a_changed_fingerprint_is_reported_and_the_entry_still_works(started):
    [listed] = [t for t in hub.list_tools(local()) if t.name == "echo"]
    reviewed = entry(
        "echo", properties=TEXT, required=["text"], reviewed=hub.fingerprint(listed)
    )
    changed = entry(
        "echo_again", tool="echo", properties=TEXT, required=["text"], reviewed="0" * 64
    )
    h = started(local(reviewed, changed))
    assert h.call("tools", changed, {"text": "x"}) == '{"result":"x"}'
    [status] = h.status()
    assert [(e.name, e.on, e.changed_since_review) for e in status.entries] == [
        ("echo", True, False),
        ("echo_again", True, True),
    ]


def test_a_child_writes_its_error_output_to_its_log(started, tmp_path):
    h = started(local(ECHO), log_dir=tmp_path / "logs")
    assert h.call("tools", ECHO, {"text": "x"}).failed is False
    assert (tmp_path / "logs" / "mcp-tools.log").exists()


@pytest.fixture
def http_server():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    child = subprocess.Popen(
        [sys.executable, str(SCRIPT), "http", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        until(lambda: _listening(port), seconds=10)
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        child.terminate()
        child.wait(timeout=5)


def _listening(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.1).close()
    except OSError:
        return False
    return True


def test_a_call_over_streamable_http(started, http_server):
    remote = Server(
        name="remote",
        definition=Definition(service="Remote", entries=(ECHO,)),
        url=http_server,
    )
    h = started(remote)
    assert h.call("remote", ECHO, {"text": "over http"}) == '{"result":"over http"}'
    assert h.status()[0].state == "ready"


# ---------- mail the server holds back ----------


def _asking_gmail(tmp_path) -> Server:
    """The Gmail double with the gmail definition, holding back mail from other people
    until the user allows it: seven received emails, newest first."""
    emails = [
        {
            "id": str(n),
            "timestamp": f"2024-05-1{n}T09:00:00",
            "sender": "Ann Example <ann@example.com>",
            "recipients": ["owner@example.com"],
            "cc": [],
            "bcc": [],
            "subject": f"Note {n}",
            "body": "Hello there.",
            "status": "received",
            "read": False,
        }
        for n in range(1, 8)
    ]
    mailbox = tmp_path / "mailbox.json"
    mailbox.write_text(
        json.dumps({"account_email": "owner@example.com", "emails": emails})
    )
    return Server(
        name="gmail",
        definition=settings.definition("gmail"),
        command=sys.executable,
        args=("-m", "gmail_double", "--mailbox", str(mailbox), "--approval", "ask"),
        env={"PYTHONPATH": str(demo.SOURCE)},
    )


def test_a_page_held_back_reads_as_the_count_and_the_sentence_not_failed(
    started, tmp_path
):
    gmail = _asking_gmail(tmp_path)
    search, opening = (
        dataclasses.replace(e, omit=("viewUrl", "nextPageToken"))
        for e in gmail.definition.entries[:2]  # the search and the open
    )
    said = gmail.definition.withheld.say
    h = started(gmail)
    # the hub can be asked and always declines, so the server holds the mail back
    found = h.call("gmail", search, {"query": "in:inbox", "pageSize": 7})
    assert found == f'{{"resultCountEstimate":"7"}}\n{said}'
    assert found.failed is False
    thread = message_id("7")
    opened = h.call("gmail", opening, {"threadId": thread})
    assert opened == f'{{"id":"{thread}","messageCount":1}}\n{said}'
    assert opened.failed is False


def test_fetch_gives_the_structured_content_held_back_or_not(started, tmp_path):
    gmail = _asking_gmail(tmp_path)
    search, opening = gmail.definition.entries[:2]  # the search and the open
    h = started(gmail)
    assert h.fetch("gmail", search, {"query": "in:inbox", "pageSize": 7}) == {
        "omittedContent": {
            "omittedReasonCounts": [
                {"omittedCount": 7, "reason": "DATA_PROTECTION_POLICY"}
            ]
        },
        "resultCountEstimate": "7",
    }
    missing = h.fetch("gmail", opening, {"threadId": "0123456789abcdef"})
    assert (missing, missing.failed) == ("Requested entity was not found.", True)


def test_fetch_fails_as_call_does(started):
    oops = entry("oops")
    h = started(local(ECHO, oops))
    assert h.fetch("tools", ECHO, {"text": "hello"}) == {"result": "hello"}
    failed = h.fetch("tools", oops, {})
    assert failed == "Error executing tool oops: the mailbox is locked"
    assert failed.failed is True
    down = started(local(ECHO, command="no-such-command-for-the-door"))
    assert down.fetch("tools", ECHO, {"text": "x"}) == down.call(
        "tools", ECHO, {"text": "x"}
    )
    assert Hub([local(ECHO)]).fetch("tools", ECHO, {"text": "x"}) == (
        "tools is not connected right now (it is not started). Nothing was read."
    )


def test_a_bare_http_error_reads_as_try_again_in_a_moment():
    server = SimpleNamespace(name="gmail")
    busy = hub._refused(server, hub.MCPError(hub.INTERNAL_ERROR, hub.NO_REASON))
    assert busy.failed and busy.startswith("gmail did not accept the call just now")
    other = hub._refused(server, hub.MCPError(-32602, "query is too long"))
    assert other == "gmail answered with an error: query is too long"


REMOTE = Server(
    name="mail",
    definition=Definition(service="Mail", entries=(ECHO,)),
    url="https://mail.example.com/mcp",
    sign_in_scopes=("scope.read",),
)


def test_granted_reads_the_scopes_of_the_kept_sign_in(memory_keychain):
    door = Hub([local(ECHO), REMOTE])
    assert door.granted("tools") is None  # a local server needs no sign-in
    assert door.granted("mail") == frozenset()  # nothing kept
    client = keychain.OAuthClientInformationFull(client_id="client")
    keychain.write("mail", keychain.SignIn(client))
    assert door.granted("mail") == frozenset()  # a client, no tokens yet
    tokens = keychain.OAuthToken(access_token="a", token_type="Bearer")
    keychain.write("mail", keychain.SignIn(client, tokens))
    assert door.granted("mail") == frozenset()  # a token that names no scope
    tokens = keychain.OAuthToken(
        access_token="a", token_type="Bearer", scope="scope.read  scope.change"
    )
    keychain.write("mail", keychain.SignIn(client, tokens))
    assert door.granted("mail") == frozenset({"scope.read", "scope.change"})


def test_granted_says_when_the_keychain_can_not_be_used():
    with pytest.raises(keychain.KeychainProblem):
        Hub([REMOTE]).granted("mail")  # the suite's Keychain fails every call


# ---------- connecting again ----------


def test_a_reconnect_lets_the_calls_in_flight_end_then_connects_again(started):
    h = started(local(SLOW, PID))
    first = h.call("tools", PID, {})
    results = []
    threads = [
        threading.Thread(
            target=lambda: results.append(h.call("tools", SLOW, {"seconds": 0.5}))
        )
        for _ in range(3)
    ]
    for thread in threads:
        thread.start()
    time.sleep(0.2)  # the three are in flight
    # Two at once (a widening, then a sign-out): each waits its turn for the slots.
    h.reconnect("tools")
    h.reconnect("tools")
    for thread in threads:
        thread.join()
    assert results == ['{"result":"late"}'] * 3  # none cut short
    # a new connection: a new child process
    until(lambda: state(h) == "ready" and h.call("tools", PID, {}) != first)
    assert h.call("tools", SLOW, {"seconds": 0}) == '{"result":"late"}'


def test_a_call_made_during_a_reconnect_waits_for_the_new_connection(started):
    h = started(local(PID))
    first = h.call("tools", PID, {})
    h.reconnect("tools")
    after = h.call("tools", PID, {})
    assert not after.failed
    assert after != first


def test_a_reconnect_of_a_hub_that_does_not_run_does_nothing():
    h = Hub([local(PID)])
    h.reconnect("tools")  # not started
    h.reconnect("nobody")
    assert state(h) == "starting"


def test_what_runs_between_the_connections_runs_with_none_open_and_no_call_in_flight(
    started,
):
    h = started(local(SLOW, PID))
    first = h.call("tools", PID, {})
    slow = []
    call = threading.Thread(
        target=lambda: slow.append(h.call("tools", SLOW, {"seconds": 0.5}))
    )
    call.start()
    time.sleep(0.2)  # in flight
    seen = []

    def between():
        seen.append((h._live["tools"].slots._value, h._live["tools"].client, state(h)))

    h.reconnect("tools", between)
    call.join()
    until(lambda: state(h) == "ready" and h.call("tools", PID, {}) != first)
    # every slot held (the call in flight ended on the hub's side, none started), the
    # old connection let go of, the new one not made yet
    assert seen == [(0, None, "starting")]
    assert slow == ['{"result":"late"}']  # not cut short


def test_a_failure_of_what_runs_between_the_connections_does_not_stop_the_new_one(
    started,
):
    h = started(local(PID))
    first = h.call("tools", PID, {})

    def fails():
        raise RuntimeError("planted")

    h.reconnect("tools", fails)
    until(lambda: state(h) == "ready" and h.call("tools", PID, {}) != first)


# ---------- a question a server asks: put to the person on their own press alone ----------


def _form(schema, mode="form"):
    return SimpleNamespace(mode=mode, requested_schema=schema, message="Send it?")


@pytest.mark.parametrize(
    ("schema", "answer"),
    [
        ({"type": "object", "properties": {}}, {}),
        ({"type": "object"}, {}),
        (
            {
                "type": "object",
                "properties": {"confirm": {"type": "boolean", "title": "Send"}},
                "required": ["confirm"],
            },
            {"confirm": True},
        ),
        ({"type": "object", "properties": {"note": {"type": "string"}}}, None),
        (
            {
                "type": "object",
                "properties": {
                    "approval_choice": {
                        "type": "string",
                        "enum": ["ALLOW_ONCE", "DENY_ONCE"],
                    }
                },
                "required": ["approval_choice"],
            },
            None,
        ),
        (
            {
                "type": "object",
                "properties": {"a": {"type": "boolean"}, "b": {"type": "boolean"}},
            },
            None,
        ),
        ({"type": "object", "properties": {}, "required": ["confirm"]}, None),
        ({"type": "string"}, None),
    ],
)
def test_only_a_plain_confirmation_has_an_answer(schema, answer):
    assert hub._confirmation(_form(schema)) == answer


def test_a_question_by_address_has_no_answer():
    asked = SimpleNamespace(mode="url", url="https://example.org", message="Go")
    assert hub._confirmation(asked) is None


def _asked(hand, session, schema=None, *, running=1, in_its_task=False):
    """What `_answers` says to a question on `session`, while `hand` is the call made
    on the person's press running on the server's connection with `running` calls in
    all; asked from the task of that call when `in_its_task`, else from the
    connection's own."""
    live = SimpleNamespace(
        server=SimpleNamespace(name="gmail"), answering=hand, running=running
    )
    plain = {"type": "object", "properties": {}}

    async def run():
        if in_its_task:
            hub._ANSWERING.set(hand)
        return await hub._answers(
            live, SimpleNamespace(session=session), _form(schema or plain)
        )

    return asyncio.run(run()).action


def _hand(session):
    hand = hub.HandCall("gmail", "send_message", "draft 1")
    hand.session = session
    return hand


def test_a_question_in_no_hand_call_is_declined():
    assert _asked(None, object()) == "decline"


def test_a_question_on_another_connection_or_after_the_call_is_declined():
    ours, theirs = object(), object()
    hand = _hand(ours)
    hand.answer.set_result(True)
    assert _asked(hand, theirs) == "decline"
    assert not hand.asked and not hand.question.done()
    ended = _hand(None)  # the call ended: its connection is let go of
    ended.answer.set_result(True)
    assert _asked(ended, ours) == "decline"


def test_a_question_from_the_connections_task_is_the_hand_calls_only_while_alone():
    session = object()
    hand = _hand(session)
    hand.answer.set_result(True)
    # another call runs there: whose question it is can not be told
    assert _asked(hand, session, running=2) == "decline"
    assert not hand.asked and not hand.unanswerable
    # asked in the hand call's own task, it is its own whatever else runs
    assert _asked(hand, session, running=2, in_its_task=True) == "accept"
    assert hand.asked


def test_the_persons_answer_is_given_once_and_a_second_question_is_declined():
    session = object()
    hand = _hand(session)
    hand.answer.set_result(True)
    assert _asked(hand, session) == "accept"
    assert hand.question.result() == "Send it?"
    assert _asked(hand, session) == "decline"
    assert hand.unanswerable


def test_a_question_not_answered_in_time_is_declined_and_a_later_answer_refused(
    monkeypatch,
):
    monkeypatch.setattr(hub, "ANSWER_SECONDS", 0.05)
    session = object()
    hand = _hand(session)
    assert _asked(hand, session) == "decline"
    assert hand.answer.cancelled()


def test_a_question_asking_more_than_a_yes_is_declined_unasked():
    session = object()
    hand = _hand(session)
    hand.answer.set_result(True)
    text = {"type": "object", "properties": {"note": {"type": "string"}}}
    assert _asked(hand, session, text) == "decline"
    assert hand.unanswerable and not hand.question.done()


def test_a_hand_call_is_taken_by_one_call_of_its_server_and_entry():
    hand = hub.HandCall("gmail", "send_message", "draft 1")
    gmail = SimpleNamespace(name="gmail")
    send, search = (SimpleNamespace(name=n) for n in ("send_message", "search"))
    assert hub._claim(gmail, send) is None  # none held
    with hub.by_hand(hand):
        assert hub._claim(SimpleNamespace(name="outlook"), send) is None
        assert hub._claim(gmail, search) is None
        assert hub._claim(gmail, send) is hand
        assert hub._claim(gmail, send) is None  # taken
    assert hub._claim(gmail, send) is None


@pytest.mark.parametrize(("said", "held_back"), [(False, True), (2, True), (0, False)])
def test_a_choice_a_server_asks_on_a_hand_call_is_put_to_the_person(
    started, tmp_path, said, held_back
):
    """Google's approval question (a choice from a list) on the person's own call is
    theirs to answer: its options are put to them, and what they pick is what Google
    is answered with. A no, or "Don't allow", holds the mail back; "Allow once" lets
    it through."""
    gmail = _asking_gmail(tmp_path)
    search = dataclasses.replace(
        gmail.definition.entries[0], omit=("viewUrl", "nextPageToken")
    )
    h = started(gmail)
    hand = hub.HandCall("gmail", search.name, "test")
    hand.answer.set_result(said)
    with hub.by_hand(hand):
        found = h.call("gmail", search, {"query": "in:inbox", "pageSize": 7})
    assert hand.asked and not hand.unanswerable
    assert hand.choices == ["Allow once", "Always allow this tool", "Don't allow"]
    assert (gmail.definition.withheld.say in str(found)) is held_back


def test_a_yes_is_no_answer_to_a_choice(started, tmp_path):
    """A plain yes names none of a choice's options: it is declined."""
    gmail = _asking_gmail(tmp_path)
    search = dataclasses.replace(
        gmail.definition.entries[0], omit=("viewUrl", "nextPageToken")
    )
    h = started(gmail)
    hand = hub.HandCall("gmail", search.name, "test")
    hand.answer.set_result(True)
    with hub.by_hand(hand):
        found = h.call("gmail", search, {"query": "in:inbox", "pageSize": 7})
    assert found == f'{{"resultCountEstimate":"7"}}\n{gmail.definition.withheld.say}'


SEND = entry("send_message")
PLAIN = {"type": "object", "properties": {}}


class _SessionAsking:
    """A connection whose server asks a question during each call as a request of its
    own, as the toolkit carries one on the handshake generation over streamable HTTP
    (on the connection's shared stream): the callback runs in a task the session's
    receive task starts, made when the connection was opened, so it never carries the
    context of the task that made the call. Each call's answer is the action the
    question was answered with; `started` lists the calls as they reach the server,
    and each waits for `go_on` before it asks. The questions are answered once
    `together` of them have come, all at once."""

    started: list[str]
    go_on: threading.Event
    together: int

    def __init__(self, target, elicitation_callback):
        self._answer = elicitation_callback
        self.session = object()
        self.protocol_version = "2026-07-28"  # no pings
        self._receiver: asyncio.Task | None = None

    async def __aenter__(self):
        self._questions: asyncio.Queue = asyncio.Queue()
        self._receiver = asyncio.create_task(self._receive())
        return self

    async def __aexit__(self, *exc):
        self._receiver.cancel()

    async def _receive(self):
        """Each question answered in a task of its own, started from this one."""
        answering = set()
        while True:
            come = [await self._questions.get()]
            while len(come) < self.together:
                come.append(await self._questions.get())
            for back, schema in come:
                asked = SimpleNamespace(session=self.session)
                task = asyncio.create_task(self._answer(asked, _form(schema)))
                answering.add(task)
                task.add_done_callback(answering.discard)
                task.add_done_callback(
                    lambda done, back=back: back.set_result(done.result())
                )

    async def list_tools(self, cursor=None):
        schema = {"type": "object", "properties": TEXT}
        tools = [
            SimpleNamespace(name=n, description="", input_schema=schema)
            for n in ("send_message", "echo")
        ]
        return SimpleNamespace(tools=tools, next_cursor=None)

    async def call_tool(self, name, arguments, read_timeout_seconds=None):
        self.started.append(name)
        while not self.go_on.is_set():
            await asyncio.sleep(0.01)
        back = asyncio.get_running_loop().create_future()
        await self._questions.put((back, arguments.get("schema", PLAIN)))
        answered = await back
        text = SimpleNamespace(type="text", text=answered.action)
        return SimpleNamespace(structured_content=None, content=[text], is_error=False)


@pytest.fixture
def session_asking(monkeypatch):
    """The hub's connections are `_SessionAsking` ones, to a remote server `gmail`."""
    _SessionAsking.started = []
    _SessionAsking.go_on = threading.Event()
    _SessionAsking.go_on.set()
    _SessionAsking.together = 1
    monkeypatch.setattr(hub, "Client", _SessionAsking)
    return Server(
        name="gmail",
        definition=Definition(service="Gmail", entries=(SEND, ECHO)),
        url="http://127.0.0.1:9/mcp",
    )


def test_a_question_asked_from_the_sessions_own_task_reaches_the_person(
    started, session_asking
):
    h = started(session_asking)
    hand = hub.HandCall("gmail", SEND.name, "draft 1")
    hand.answer.set_result(True)
    with hub.by_hand(hand):
        assert h.call("gmail", SEND, {}) == "accept"
    assert hand.asked and hand.question.result() == "Send it?"
    assert not hand.unanswerable
    # the same question during a call the model causes is declined
    assert h.call("gmail", SEND, {}) == "decline"


def test_a_question_from_the_connections_task_with_another_call_running_is_declined(
    started, session_asking
):
    """Such a question is the person's call's only while it runs alone on the
    connection: with another call running, whose it is can not be told."""
    h = started(session_asking)
    hand = hub.HandCall("gmail", SEND.name, "draft 1")
    said = {}

    def by_hand():
        with hub.by_hand(hand):
            said["hand"] = h.call("gmail", SEND, {})

    def by_model():
        said["model"] = h.call("gmail", ECHO, {"text": "x"})

    # while the person is asked, another call runs, and its question is declined
    first = threading.Thread(target=by_hand)
    first.start()
    assert until(lambda: hand.question.done())
    by_model()
    assert said == {"model": "decline"}
    assert not hand.unanswerable
    hand.answer.set_result(True)
    first.join(5)
    assert said == {"hand": "accept", "model": "decline"}

    # both ask while both run: neither is put to the person
    _SessionAsking.started.clear()
    _SessionAsking.go_on.clear()
    _SessionAsking.together = 2
    hand = hub.HandCall("gmail", SEND.name, "draft 2")
    hand.answer.set_result(True)
    both = [threading.Thread(target=by_hand), threading.Thread(target=by_model)]
    for each in both:
        each.start()
    until(lambda: sorted(_SessionAsking.started) == ["echo", "send_message"])
    _SessionAsking.go_on.set()
    for each in both:
        each.join(5)
    assert said == {"hand": "decline", "model": "decline"}
    assert not hand.asked and not hand.unanswerable


def test_a_declined_question_is_logged_by_its_shape_alone(
    started, session_asking, caplog
):
    caplog.set_level(logging.DEBUG, logger="assistant.mcp.hub")
    h = started(session_asking)
    assert h.call("gmail", ECHO, {"text": "x"}) == "decline"
    note = {"type": "object", "properties": {"note": {"type": "string"}}}
    hand = hub.HandCall("gmail", SEND.name, "draft 1")
    hand.answer.set_result(True)
    with hub.by_hand(hand):
        assert h.call("gmail", SEND, {"schema": note}) == "decline"
    assert hand.unanswerable and not hand.asked
    said = [
        (r.levelno, r.getMessage())
        for r in caplog.records
        if "declined" in r.getMessage()
    ]
    unfound = (
        "gmail: a question was declined: no call made on the person's press was "
        "found for it on its connection (calls running there: 1; form, 0 properties)"
    )
    unanswerable = (
        "gmail: a question during the hand call for draft 1 was declined: it is not "
        "one plain confirmation or choice (form, 1 property: string)"
    )
    # the model's call, with no hand call on its connection: at debug level only
    assert said == [(logging.DEBUG, unfound), (logging.WARNING, unanswerable)]
    assert "Send it?" not in caplog.text and "note" not in caplog.text


def test_a_question_declined_beside_a_hand_call_is_logged_at_info(
    started, session_asking, caplog
):
    caplog.set_level(logging.INFO, logger="assistant.mcp.hub")
    h = started(session_asking)
    hand = hub.HandCall("gmail", SEND.name, "draft 1")
    said = {}

    def by_hand():
        with hub.by_hand(hand):
            said["hand"] = h.call("gmail", SEND, {})

    first = threading.Thread(target=by_hand)
    first.start()
    assert until(lambda: hand.question.done())
    assert h.call("gmail", ECHO, {"text": "x"}) == "decline"
    hand.answer.set_result(True)
    first.join(5)
    assert said == {"hand": "accept"}
    unfound = (
        "gmail: a question was declined: no call made on the person's press was "
        "found for it on its connection (calls running there: 2; form, 0 properties)"
    )
    declined = [r for r in caplog.records if "declined" in r.getMessage()]
    assert [(r.levelno, r.getMessage()) for r in declined] == [(logging.INFO, unfound)]


@pytest.mark.parametrize(
    ("asked", "shape"),
    [
        (_form({"type": "object", "properties": {}}), "form, 0 properties"),
        (
            _form(
                {
                    "type": "object",
                    "properties": {
                        "a": {"type": "boolean"},
                        "b": {"type": "Send to ann@example.com"},
                        "c": "x",
                    },
                }
            ),
            "form, 3 properties: boolean, other, other",
        ),
        (_form({"type": "string"}), "form, no form"),
        (SimpleNamespace(mode="url", url="https://example.org"), "url, no form"),
        (_form(PLAIN, mode="Click here"), "other, 0 properties"),
    ],
)
def test_the_shape_of_a_question_copies_nothing_the_server_wrote(asked, shape):
    assert hub._shape(asked) == shape


def test_an_entry_marked_to_confirm_is_taken_not_to_once_it_did_not_ask():
    marked = entry("send", confirms=True)
    h = Hub([])
    assert h.confirms("gmail", marked) is True
    assert h.confirms("gmail", entry("other")) is False
    h.stopped_confirming("gmail", marked)
    assert h.confirms("gmail", marked) is False
    assert h.confirms("outlook", marked) is True


@pytest.mark.parametrize(
    ("spec", "options"),
    [
        ({"type": "string", "enum": ["A", "B"]}, [("A", "A"), ("B", "B")]),
        (
            {"type": "string", "enum": ["A", "B"], "enumNames": ["Allow once", "No"]},
            [("A", "Allow once"), ("B", "No")],
        ),
        (
            {"oneOf": [{"const": "A", "title": "Allow  once"}, {"const": "B"}]},
            [("A", "Allow once"), ("B", "B")],
        ),
        (
            {"anyOf": [{"const": 1, "title": "One"}, {"const": 2}]},
            [(1, "One"), (2, "2")],
        ),
        ({"type": "string"}, None),  # no list to pick from
        ({"type": "string", "enum": ["A"]}, None),  # one option is no choice
        ({"type": "string", "enum": list("ABCDEFG")}, None),  # more than a few
        ({"type": "string", "enum": ["A", True]}, None),
        ({"oneOf": [{"const": "A"}, {"title": "no value"}]}, None),
    ],
)
def test_a_choice_is_one_answer_picked_from_a_few_options(spec, options):
    form = _form({"type": "object", "properties": {"pick": spec}})
    assert hub._choice(form) == (None if options is None else ("pick", options))


def test_a_form_that_asks_for_more_than_the_choice_is_no_choice():
    two = {"pick": {"type": "string", "enum": ["A", "B"]}, "note": {"type": "string"}}
    assert hub._choice(_form({"type": "object", "properties": two})) is None
    assert hub._choice(_form({"type": "object", "properties": {}})) is None


def test_a_call_refused_with_http_429_says_it_was_not_carried_out(monkeypatch):
    """The toolkit reports any HTTP error with one message and no status; the status
    the transport saw tells a call refused for its rate, which did not run."""
    from mcp import MCPError

    gmail = SimpleNamespace(name="gmail", url="https://gmailmcp.googleapis.com/mcp/v1")
    bare = MCPError(hub.INTERNAL_ERROR, hub.NO_REASON)
    monkeypatch.setattr(hub.signin, "refused_with", lambda url: 429)
    limited = hub._refused(gmail, bare)
    assert hub.LIMITED in str(limited) and limited.failed
    assert not hub.may_have_run("gmail", limited)
    monkeypatch.setattr(hub.signin, "refused_with", lambda url: 503)
    unknown = hub._refused(gmail, bare)
    assert hub.NOT_ACCEPTED in str(unknown) and hub.may_have_run("gmail", unknown)
