"""The door's settings (`assistant.mcp.settings`): what the connections file may say,
and that every fault is one plain sentence, never an exception."""

import json

import pytest

from assistant.mcp import settings
from assistant.mcp.settings import Definition, Entry, Server


def entry(**overrides) -> dict:
    return {
        "name": "unread_mail",
        "tool": "search_threads",
        "description": "The unread emails in the inbox.",
        "parameters": {"type": "object", "properties": {}},
        "constants": {"query": "is:unread in:inbox"},
        **overrides,
    }


def write(tmp_path, servers: dict, **top) -> object:
    path = tmp_path / "connections.json"
    path.write_text(json.dumps({"servers": servers, **top}))
    return path


def server(*entries, **overrides) -> dict:
    return {
        "command": "mail-double",
        "definition": {
            "service": "Gmail",
            "before": "draft_email",
            "entries": list(entries),
        },
        **overrides,
    }


def test_the_suite_reads_a_scratch_connections_file():
    assert "data" not in settings.CONNECTIONS_PATH.parts


def test_a_valid_file_gives_its_servers(tmp_path):
    path = write(
        tmp_path,
        {
            "gmail": server(
                entry(),
                entry(
                    name="draft_reply",
                    tool="create_draft",
                    description="Draft a reply.",
                    parameters={
                        "type": "object",
                        "properties": {"to": {"type": "string"}},
                        "required": ["to"],
                    },
                    constants={},
                    recipients=["to"],
                    outside_text=False,
                    reviewed="ab" * 32,
                ),
                args=["--mailbox", "demo"],
                env={"MAILBOX": "demo"},
                cwd="/tmp",
                call_seconds=5,
            ),
            "remote": {
                "url": "https://example.org/mcp",
                "definition": {"service": "Remote", "entries": []},
            },
        },
    )
    servers, problems = settings.load(path)
    assert problems == []
    gmail, remote = servers
    assert gmail == Server(
        name="gmail",
        definition=Definition(
            service="Gmail",
            before="draft_email",
            entries=(
                Entry(
                    name="unread_mail",
                    tool="search_threads",
                    description="The unread emails in the inbox.",
                    parameters={"type": "object", "properties": {}},
                    constants={"query": "is:unread in:inbox"},
                ),
                Entry(
                    name="draft_reply",
                    tool="create_draft",
                    description="Draft a reply.",
                    parameters={
                        "type": "object",
                        "properties": {"to": {"type": "string"}},
                        "required": ["to"],
                    },
                    recipients=("to",),
                    outside_text=False,
                    reviewed="ab" * 32,
                ),
            ),
        ),
        command="mail-double",
        args=("--mailbox", "demo"),
        env={"MAILBOX": "demo"},
        cwd="/tmp",
        call_seconds=5.0,
    )
    assert (remote.url, remote.command, remote.connect_seconds) == (
        "https://example.org/mcp",
        None,
        10.0,
    )


def test_the_labels_a_missing_setting_gives_are_the_cautious_ones():
    plain = Entry(name="x", tool="x", description="x", parameters={"type": "object"})
    assert plain.asks is True and plain.outside_text is True
    assert (plain.destroys, plain.trust_changing, plain.recipients) == (
        False,
        False,
        (),
    )


def test_a_definition_can_be_a_file_by_name(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DEFINITIONS_DIR", tmp_path)
    (tmp_path / "gmail.json").write_text(
        json.dumps({"service": "Gmail", "entries": [entry()]})
    )
    path = write(tmp_path, {"gmail": {"command": "x", "definition": "gmail"}})
    [gmail], problems = settings.load(path)
    assert problems == []
    assert [e.name for e in gmail.definition.entries] == ["unread_mail"]


def test_a_missing_file_is_no_servers_and_no_problem(tmp_path):
    assert settings.load(tmp_path / "none.json") == ([], [])


def test_unreadable_json_is_one_problem(tmp_path):
    path = tmp_path / "connections.json"
    path.write_text("{not json")
    servers, [problem] = settings.load(path)
    assert servers == []
    assert "is not valid JSON" in problem


@pytest.mark.parametrize(
    ("broken", "said"),
    [
        (server(entry(), colour="blue"), "its settings has an unknown key 'colour'"),
        (server(entry(page=3)), "the entry 'unread_mail' has an unknown key 'page'"),
        ({"command": "x"}, "its settings has no 'definition'"),
        (server(entry(), url="https://x.example"), 'either a "command" or a "url"'),
        ({"definition": {"service": "S", "entries": []}}, 'either a "command"'),
        (server(entry(name="Get-Mail")), "lower-case letters"),
        (server(entry(description="  ")), "has an empty description"),
        (server(entry(parameters={"type": "string"})), "not the schema of an object"),
        (
            server(
                entry(
                    parameters={"type": "object", "properties": {"query": {}}},
                )
            ),
            "'query' both as a parameter and as a constant",
        ),
        (
            server(entry(recipients=["cc"])),
            "the recipient 'cc', which is neither a parameter nor a constant",
        ),
        (server(entry(omit="viewUrl")), "s omit is not a list of field paths"),
        (server(entry(omit=["messages..id"])), "s omit is not a list of field"),
        (server(entry(omit=[".id"])), "s omit is not a list of field paths"),
        (server(entry(omit=[""])), "s omit is not a list of field paths"),
        (server(entry(omit=[3])), "s omit is not a list of field paths"),
    ],
)
def test_a_structural_fault_skips_the_whole_server(tmp_path, broken, said):
    path = write(tmp_path, {"broken": broken, "fine": server(entry(name="other"))})
    servers, [problem] = settings.load(path)
    assert [s.name for s in servers] == ["fine"]
    assert problem.startswith("The server 'broken' was skipped: ")
    assert said in problem


def test_an_unknown_key_at_the_top_skips_the_file(tmp_path):
    path = write(tmp_path, {"fine": server(entry())}, extra=1)
    servers, [problem] = settings.load(path)
    assert servers == []
    assert "unknown key 'extra'" in problem


def test_a_clash_with_a_built_in_tool_drops_that_entry_alone(tmp_path):
    path = write(tmp_path, {"gmail": server(entry(name="draft_email"), entry())})
    [gmail], [problem] = settings.load(path)
    assert [e.name for e in gmail.definition.entries] == ["unread_mail"]
    assert problem == (
        "The entry 'draft_email' of the server 'gmail' was dropped: its name is taken "
        "by a built-in tool."
    )


def test_an_entry_names_the_result_fields_it_leaves_out(tmp_path):
    path = write(
        tmp_path,
        {"gmail": server(entry(omit=["viewUrl", "messages.id"]), entry(name="other"))},
    )
    [gmail], problems = settings.load(path)
    assert problems == []
    assert [e.omit for e in gmail.definition.entries] == [
        ("viewUrl", "messages.id"),
        (),
    ]


def test_the_gmail_definition_loads_by_name():
    gmail = settings.definition("gmail")
    assert gmail.service == "Gmail" and gmail.before == "draft_email"
    assert [(e.name, e.tool) for e in gmail.entries] == [
        ("search_emails", "search_threads"),
        ("get_unread_emails", "search_threads"),
        ("get_email", "get_thread"),
    ]
    for e in gmail.entries:
        assert (e.asks, e.outside_text) == (False, True)
        assert e.omit == ("viewUrl", "messages.id", "nextPageToken")
        assert e.reviewed is not None
    with pytest.raises(ValueError, match="The definition 'nowhere' can not be used"):
        settings.definition("nowhere")


def test_a_clash_between_two_servers_drops_the_later_entry(tmp_path):
    path = write(
        tmp_path,
        {"first": server(entry()), "second": server(entry(), entry(name="other"))},
    )
    (first, second), [problem] = settings.load(path)
    assert [e.name for e in first.definition.entries] == ["unread_mail"]
    assert [e.name for e in second.definition.entries] == ["other"]
    assert "taken by the server 'first'" in problem


def remote(**overrides) -> dict:
    return {
        "url": "https://mail.example/mcp",
        "definition": {"service": "Remote", "entries": []},
        **overrides,
    }


def test_a_remote_server_may_need_a_sign_in(tmp_path):
    path = write(
        tmp_path,
        {
            "signed": remote(sign_in={"scopes": ["mail.read", "openid"]}),
            "open": remote(),
        },
    )
    (signed, unsigned), problems = settings.load(path)
    assert problems == []
    assert signed.sign_in_scopes == ("mail.read", "openid")
    assert unsigned.sign_in_scopes == ()


@pytest.mark.parametrize(
    ("broken", "said"),
    [
        (
            server(entry(), sign_in={"scopes": ["mail.read"]}),
            'its "sign_in" is only for a server with a "url".',
        ),
        (remote(sign_in={"scopes": []}), "its sign_in scopes are not a list of one"),
        (remote(sign_in={"scopes": "mail.read"}), "its sign_in scopes are not a list"),
        (remote(sign_in={"scopes": ["mail.read", 3]}), "its sign_in scopes are not"),
        (remote(sign_in={"scopes": ["mail read"]}), "its sign_in scopes are not"),
        (remote(sign_in={"scopes": [""]}), "its sign_in scopes are not"),
        (remote(sign_in={}), "its sign_in has no 'scopes'."),
        (
            remote(sign_in={"scopes": ["a"], "client_id": "x"}),
            "its sign_in has an unknown key 'client_id'.",
        ),
        (remote(sign_in=["mail.read"]), "its sign_in is not an object."),
    ],
)
def test_a_sign_in_that_can_not_be_used_skips_the_server(tmp_path, broken, said):
    path = write(tmp_path, {"broken": broken, "fine": remote()})
    servers, [problem] = settings.load(path)
    assert [s.name for s in servers] == ["fine"]
    assert problem.startswith("The server 'broken' was skipped: ")
    assert said in problem
