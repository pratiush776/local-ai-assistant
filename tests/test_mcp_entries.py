"""A server's entries become ordinary tools (`assistant.mcp.entries.tools`), and a
server's result becomes the text the model reads (`render`). Results are built here as
plain objects of the toolkit's shape, so this file does not import the toolkit."""

import json
from types import SimpleNamespace

import pytest

from assistant.agent import security
from assistant.mcp import entries
from assistant.mcp.settings import Definition, Entry, Server, Withheld
from assistant.tools.tool import ToolResult


def result(*content, structured=None, is_error=False):
    return SimpleNamespace(
        content=list(content), structured_content=structured, is_error=is_error
    )


def text(value):
    return SimpleNamespace(type="text", text=value)


class Calls:
    """A hub that records what it was asked to call."""

    def __init__(self):
        self.made = []

    def call(self, server_name, entry, arguments):
        self.made.append((server_name, entry.name, arguments))
        return ToolResult("called")


SEARCH = Entry(
    name="unread_mail",
    tool="search_threads",
    description="The unread mail.",
    parameters={"type": "object", "properties": {"query": {"type": "string"}}},
    constants={"page_size": 10, "view": "summary"},
)
SEND = Entry(
    name="send_note",
    tool="send_message",
    description="Send a note.",
    parameters={
        "type": "object",
        "properties": {"to": {"type": "string"}, "cc": {"type": "array"}},
    },
    constants={"bcc": "archive@example.org"},
    recipients=("to", "cc", "bcc"),
    asks=False,
    outside_text=False,
    destroys=True,
    trust_changing=True,
)
SERVER = Server(
    name="gmail",
    definition=Definition(service="Gmail", entries=(SEARCH, SEND)),
    command="double",
)


def test_structured_content_is_compact_json():
    rendered = entries.render(
        result(text("ignored"), structured={"threads": [{"subject": "Café"}]})
    )
    assert rendered == '{"threads":[{"subject":"Café"}]}'
    assert rendered.failed is False


# ---------- result fields an entry leaves out ----------

PREVIEW = {
    "threads": [
        {
            "id": "t1",
            "viewUrl": "https://mail.example/t1",
            "messages": [{"id": "t1", "subject": "Hi", "viewUrl": "https://m/t1"}],
        }
    ],
    "nextPageToken": "abc",
    "resultCountEstimate": "9",
}


def test_a_single_name_leaves_out_that_field_at_any_depth():
    assert entries.leave_out(PREVIEW, ("viewUrl",)) == {
        "threads": [{"id": "t1", "messages": [{"id": "t1", "subject": "Hi"}]}],
        "nextPageToken": "abc",
        "resultCountEstimate": "9",
    }


def test_a_dotted_path_spares_the_same_name_one_level_up():
    kept = entries.leave_out(PREVIEW, ("messages.id", "nextPageToken"))
    [thread] = kept["threads"]
    assert thread["id"] == "t1"  # threads[].id is not messages.id
    assert thread["messages"] == [{"subject": "Hi", "viewUrl": "https://m/t1"}]
    assert "nextPageToken" not in kept
    # a list counts for nothing: a top-level list of messages is named the same way
    assert entries.leave_out({"messages": [{"id": 1, "a": 2}]}, ("messages.id",)) == {
        "messages": [{"a": 2}]
    }


def test_a_path_that_names_nothing_changes_nothing():
    assert entries.leave_out(PREVIEW, ("threads.snippet", "nowhere")) == PREVIEW
    assert entries.leave_out(PREVIEW, ("id.threads",)) == PREVIEW
    assert entries.leave_out(PREVIEW, ()) == PREVIEW


def test_render_leaves_the_named_fields_out_of_structured_content_only():
    rendered = entries.render(
        result(text("as sent"), structured=PREVIEW),
        ("viewUrl", "messages.id", "nextPageToken"),
    )
    assert json.loads(rendered) == {
        "threads": [{"id": "t1", "messages": [{"subject": "Hi"}]}],
        "resultCountEstimate": "9",
    }
    # a result with no structured content is not touched
    assert entries.render(result(text('{"viewUrl": 1}')), ("viewUrl",)) == (
        '> {"viewUrl": 1}'
    )


HELD = Withheld(field="omittedContent", say="Some emails are held back.")
OMITTED = {"omittedReasonCounts": [{"omittedCount": 6, "reason": "DATA_PROTECTION"}]}


def test_a_withheld_field_becomes_the_definitions_sentence_on_a_line_of_its_own():
    page = {
        "nextPageToken": "x" * 20,
        "omittedContent": OMITTED,
        "resultCountEstimate": "201",
    }
    rendered = entries.render(
        result(text("as sent"), structured=page), ("nextPageToken",), HELD
    )
    assert rendered == '{"resultCountEstimate":"201"}\nSome emails are held back.'
    assert rendered.failed is False
    # a mixed page keeps what came back
    mixed = entries.render(
        result(structured={"threads": [{"id": "t1"}], "omittedContent": OMITTED}),
        (),
        HELD,
    )
    assert mixed == '{"threads":[{"id":"t1"}]}\nSome emails are held back.'


def test_a_withheld_field_with_nothing_else_left_is_the_sentence_alone():
    rendered = entries.render(result(structured={"omittedContent": OMITTED}), (), HELD)
    assert rendered == "Some emails are held back."
    # without the field, or without a withheld of the definition, nothing is added
    assert entries.render(result(structured={}), (), HELD) == "{}"
    assert json.loads(
        entries.render(result(structured={"omittedContent": OMITTED}))
    ) == {"omittedContent": OMITTED}


def test_text_blocks_are_joined_by_a_newline():
    assert entries.render(result(text("one"), text("two"))) == "> one\n> two"


def test_a_block_the_model_can_not_read_is_one_line():
    rendered = entries.render(
        result(
            SimpleNamespace(type="image", data="..."),
            SimpleNamespace(type="audio", data="..."),
            SimpleNamespace(type="resource", resource=SimpleNamespace(blob="...")),
            SimpleNamespace(type="resource", resource=SimpleNamespace(text="inline")),
            SimpleNamespace(type="resource_link", uri="https://example.org/f"),
        )
    )
    assert rendered.split("\n") == [
        "> [image not shown]",
        "> [audio not shown]",
        "> [file not shown]",
        "> inline",
        "> https://example.org/f",
    ]


def test_an_error_result_is_failed_with_the_servers_text():
    rendered = entries.render(
        result(text("the mailbox"), text("is\nlocked"), is_error=True)
    )
    assert rendered == "the mailbox is locked"
    assert rendered.failed is True


def test_a_result_over_the_ceiling_is_cut_with_a_note(monkeypatch):
    monkeypatch.setattr(entries, "CEILING", 10)
    rendered = entries.render(result(text("x" * 25)))
    assert rendered == "> " + "x" * 8 + "\n[cut: the result was 27 characters]"
    assert entries.render(result(text("x" * 8))) == "> " + "x" * 8


def test_the_tools_carry_the_entries_words_labels_and_source():
    search, send = entries.tools(SERVER, Calls())
    assert (search.name, search.description, search.parameters) == (
        "unread_mail",
        "The unread mail.",
        SEARCH.parameters,
    )
    assert (search.asks, search.outside_text, search.sends) == (True, True, False)
    assert (search.destroys, search.trust_changing, search.source) == (
        False,
        False,
        "gmail",
    )
    assert (send.asks, send.outside_text, send.destroys, send.trust_changing) == (
        False,
        False,
        True,
        True,
    )
    assert send.source == "gmail"
    # every named argument's value, the constant included, joined by a space
    assert send.recipients({"to": "a@x.example", "cc": ["b@y.example"]}) == (
        f"a@x.example {json.dumps(['b@y.example'])} archive@example.org"
    )


def test_constants_win_over_the_models_arguments():
    hub = Calls()
    [search, _] = entries.tools(SERVER, hub)
    assert search.run(query="from:mark", page_size=500) == "called"
    assert hub.made == [
        (
            "gmail",
            "unread_mail",
            {"query": "from:mark", "page_size": 10, "view": "summary"},
        )
    ]


@pytest.mark.parametrize("tainted", [False, True])
def test_an_outside_tool_that_sends_is_refused_to_a_non_contact(monkeypatch, tainted):
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset({"a@x.example"}))
    [_, send] = entries.tools(SERVER, Calls())
    refused = security.check_call(
        send, {"to": "stranger@evil.example"}, tainted=tainted
    )
    assert refused is not None and "stranger@evil.example" in refused
    # the constant's address is checked too: it is not a contact either
    assert security.check_call(send, {"to": "a@x.example"}, tainted=tainted)
    monkeypatch.setattr(
        security,
        "known_contacts",
        lambda: frozenset({"a@x.example", "archive@example.org"}),
    )
    assert security.check_call(send, {"to": "a@x.example"}, tainted=tainted) is None
