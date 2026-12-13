"""The door's settings (`assistant.mcp.settings`): what the connections file may say,
and that every fault is one plain sentence, never an exception."""

import json

import pytest

from assistant.mcp import settings
from assistant.mcp.settings import Definition, Entry, Server, Step, Withheld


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
    assert gmail.shaper == "gmail"
    assert settings.menu_names(gmail) == ("find_emails", "read_email", "mark_emails")
    calls = (
        "search_threads",
        "get_thread",
        "list_labels",
        "label_thread",
        "unlabel_thread",
        "create_label",
        "send_message",
    )
    assert [(e.name, e.tool) for e in gmail.entries] == [(c, c) for c in calls]
    # the fingerprints of Google's tools as captured on 2026-12-04
    assert [e.reviewed for e in gmail.entries] == [
        "fe671ab8ef02ae26e81bbc6cd700c37db088efb7c7f6b8c2a48a20538822d272",
        "2665656c812ce3bf731625329f4ed7fa6fc8a379162ca40d671d19e18ff20c98",
        "dc1be955424f0bc78ba09ca4ba51b655d022da97679a624366fc35f08226eafe",
        "4b3e07fabde69389818fcad73de9fcc5a5a0084f67497d5e4f7ee673bb9ae56f",
        "c8d62524f4b0c8191fd9a507dcb07d55402f4cc7d140f1102020b1bb772f6b04",
        "3645792d8697f050e1c4fde8f874ea550948a9336836bb579c70e092c37fd7fc",
        "08720cf58e6b5480185218a11368fa90f1a1aa4df9cb4117444612d73f5a9659",
    ]
    # the reads take text written by others; the label calls and the send change, and
    # read none
    assert [(e.asks, e.outside_text, e.destroys) for e in gmail.entries] == [
        (False, True, False),
        (False, True, False),
        (False, False, False),
        (True, False, False),
        (True, False, False),
        (True, False, False),
        (True, False, False),
    ]
    for e in gmail.entries:
        assert (e.constants, e.omit) == ({}, ())
    with pytest.raises(ValueError, match="The definition 'nowhere' can not be used"):
        settings.definition("nowhere")


def test_the_gmail_definition_says_what_to_allow_and_where_mail_is_held_back():
    gmail = settings.definition("gmail")
    assert gmail.allow == (
        Step(
            "search_threads",
            arguments={
                "query": "in:inbox",
                "pageSize": 6,
                "view": "THREAD_VIEW_SUMMARY",
            },
        ),
        Step(
            "get_thread",
            arguments={"messageFormat": "PLAIN_TEXT"},
            from_previous={"threadId": "threads.id"},
        ),
    )
    assert gmail.withheld == Withheld(
        "omittedContent",
        "Some matching emails are held back by Google until the user allows this "
        'assistant to read them. Tell the user to run "connections allow gmail" in '
        "the terminal; do not say the mailbox is empty.",
    )


SEARCH = entry(
    name="search_mail",
    parameters={
        "type": "object",
        "properties": {"query": {"type": "string"}, "label": {"type": "string"}},
        "required": ["query"],
    },
    constants={},
)


def allowing(allow=None, withheld=None) -> dict:
    made = server(SEARCH)
    if allow is not None:
        made["definition"]["allow"] = allow
    if withheld is not None:
        made["definition"]["withheld"] = withheld
    return made


@pytest.mark.parametrize(
    ("broken", "said"),
    [
        (allowing(allow={"entry": "search_mail"}), "its definition's allow is not a"),
        (allowing(allow=["search_mail"]), "step 1 of its allow is not an object."),
        (allowing(allow=[{"query": "x"}]), "step 1 of its allow has an unknown key"),
        (allowing(allow=[{}]), "step 1 of its allow has no 'entry'."),
        (
            allowing(allow=[{"entry": "nowhere"}]),
            "step 1 of its allow names the entry 'nowhere', which the definition lacks",
        ),
        (
            allowing(allow=[{"entry": "search_mail", "arguments": ["x"]}]),
            "step 1 of its allow's arguments is not an object.",
        ),
        (
            allowing(allow=[{"entry": "search_mail", "arguments": {"page": 1}}]),
            "gives 'page', which is not a parameter of it.",
        ),
        (
            allowing(allow=[{"entry": "search_mail", "arguments": {"label": "x"}}]),
            "does not give 'query', which its entry requires.",
        ),
        (
            allowing(
                allow=[
                    {"entry": "search_mail", "arguments": {"query": "x"}},
                    {"entry": "search_mail", "from_previous": {"query": "a..b"}},
                ]
            ),
            "step 2 of its allow's from_previous holds a value that is not a field",
        ),
        (
            allowing(
                allow=[
                    {
                        "entry": "search_mail",
                        "arguments": {"query": "x"},
                        "from_previous": {"query": "threads.id"},
                    }
                ]
            ),
            "gives 'query' both in arguments and from_previous.",
        ),
        (allowing(withheld="omittedContent"), "its definition's withheld is not an"),
        (allowing(withheld={"field": "x"}), "its definition's withheld has no 'say'."),
        (
            allowing(withheld={"field": "x", "say": "y", "count": 1}),
            "its definition's withheld has an unknown key 'count'.",
        ),
        (
            allowing(withheld={"field": "a.b", "say": "y"}),
            "its definition's withheld field is not the name of one field.",
        ),
        (
            allowing(withheld={"field": "x", "say": " "}),
            "its definition's withheld say is empty.",
        ),
    ],
)
def test_an_allow_or_withheld_that_can_not_be_used_skips_the_server(
    tmp_path, broken, said
):
    path = write(tmp_path, {"broken": broken, "fine": server(entry(name="other"))})
    servers, [problem] = settings.load(path)
    assert [s.name for s in servers] == ["fine"]
    assert problem.startswith("The server 'broken' was skipped: ")
    assert said in problem


def test_a_definition_without_allow_or_withheld_has_neither(tmp_path):
    path = write(tmp_path, {"gmail": server(entry())})
    [gmail], problems = settings.load(path)
    assert problems == []
    assert (gmail.definition.allow, gmail.definition.withheld) == ((), None)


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
