"""Labels on the double's own functions: the system labels and the user's, adding and
removing them on a whole conversation, what a search and an opened conversation then
see, and the errors Google was seen to give."""

import pytest
from double_mailboxes import OWNER, double, raw
from test_double_serving import _unnamed_keys

from gmail_double.mailbox import message_id
from gmail_double.tools import CONTRACT, SYSTEM_LABELS, Refused

FIRST = raw("first", timestamp="2024-05-01T09:00:00", thread="t", read=False)
ANSWER = raw(
    "answer",
    timestamp="2024-05-02T09:00:00",
    thread="t",
    sender=OWNER,
    recipients=("ann@example.com",),
    status="sent",
)
OTHER = raw(
    "other", timestamp="2024-05-03T09:00:00", subject="Sale", category="promotions"
)
THREAD = message_id("first")


@pytest.fixture
def d(tmp_path):
    return double(tmp_path, [FIRST, ANSWER, OTHER])


def labels(d, thread_id=THREAD) -> list[list[str]]:
    opened = d.get_thread({"threadId": thread_id, "messageFormat": "MINIMAL"})
    return [m["labelIds"] for m in opened["messages"]]


def found(d, query: str) -> list[str]:
    return [t["id"] for t in d.search_threads({"query": query}).get("threads", [])]


def test_the_system_labels_are_named_by_their_ids_and_counted(d):
    listed = {label["labelId"]: label for label in d.list_labels({})["labels"]}
    assert list(listed) == list(SYSTEM_LABELS)
    assert all(label["name"] == i for i, label in listed.items())
    assert {label["labelType"] for label in listed.values()} == {"SYSTEM"}
    assert listed["INBOX"]["messagesTotal"] == 2
    assert listed["INBOX"]["threadsTotal"] == 2
    assert listed["UNREAD"]["messagesUnread"] == 1
    assert listed["UNREAD"]["threadsUnread"] == 1
    assert listed["TRASH"]["messagesTotal"] == 0


def test_a_change_is_made_on_every_message_of_the_conversation(d):
    assert labels(d) == [["INBOX", "UNREAD"], ["SENT"]]

    assert d.label_thread({"threadId": THREAD, "labelIds": ["STARRED"]}) == {}
    assert labels(d) == [["INBOX", "UNREAD", "STARRED"], ["SENT", "STARRED"]]
    assert d.unlabel_thread({"threadId": THREAD, "labelIds": ["UNREAD", "INBOX"]}) == {}
    assert labels(d) == [["STARRED"], ["SENT", "STARRED"]]
    # the other conversation is untouched
    assert labels(d, message_id("other")) == [["INBOX", "CATEGORY_PROMOTIONS"]]


def test_a_search_sees_the_labels_as_they_are_now(d):
    assert found(d, "is:unread") == [THREAD]
    assert found(d, "in:inbox") == [message_id("other"), THREAD]
    assert found(d, "is:starred") == []

    d.unlabel_thread({"threadId": THREAD, "labelIds": ["UNREAD", "INBOX"]})
    d.label_thread({"threadId": message_id("other"), "labelIds": ["STARRED"]})

    assert found(d, "is:unread") == []
    assert found(d, "is:read") == [message_id("other"), THREAD]
    assert found(d, "in:inbox") == [message_id("other")]
    assert found(d, "is:starred") == [message_id("other")]
    assert found(d, "in:sent") == [THREAD]


def test_a_label_the_user_made_is_listed_put_on_and_searched_by_name(d):
    made = d.create_label({"displayName": "Tax Papers"})
    assert made == {
        "labelId": "Label_1",
        "name": "Tax Papers",
        "labelType": "USER",
        "messageListVisibility": "SHOW",
        "labelListVisibility": "LABEL_SHOW",
        "messagesTotal": 0,
        "messagesUnread": 0,
        "threadsTotal": 0,
        "threadsUnread": 0,
    }
    assert d.list_labels({})["labels"][-1] == made
    assert found(d, "label:tax-papers") == []

    d.label_thread({"threadId": THREAD, "labelIds": ["Label_1"]})

    assert found(d, "label:tax-papers") == [THREAD]
    assert found(d, 'label:"Tax Papers"') == [THREAD]
    assert found(d, "label:unknown") == []  # a name no label has finds nothing
    assert found(d, "label:unread") == [THREAD]  # a system label, by its name
    counted = d.list_labels({})["labels"][-1]
    assert (counted["messagesTotal"], counted["threadsTotal"]) == (2, 1)
    d.unlabel_thread({"threadId": THREAD, "labelIds": ["Label_1"]})
    assert found(d, "label:tax-papers") == []


def test_create_label_makes_the_missing_parents_first(d):
    made = d.create_label(
        {"displayName": "Projects/Alpha", "colorPreset": "LABEL_COLOR_PRESET_RED"}
    )
    assert (made["labelId"], made["name"]) == ("Label_2", "Projects/Alpha")
    assert made["colorPreset"] == "LABEL_COLOR_PRESET_RED"
    users = [x for x in d.list_labels({})["labels"] if x["labelType"] == "USER"]
    assert [(x["labelId"], x["name"]) for x in users] == [
        ("Label_1", "Projects"),
        ("Label_2", "Projects/Alpha"),
    ]


def test_create_label_refusals(d):
    with pytest.raises(Refused, match="Unknown colorPreset"):
        d.create_label({"displayName": "A", "colorPreset": "RED"})
    with pytest.raises(Refused, match="exists or conflicts"):
        d.create_label({"displayName": "inbox"})
    d.create_label({"displayName": "Taxes"})
    with pytest.raises(Refused, match="exists or conflicts"):
        d.create_label({"displayName": "TAXES"})
    with pytest.raises(Refused, match="parent label Projects does not exist"):
        d.create_label(
            {"displayName": "Projects/Alpha", "autoCreateParentLabels": False}
        )
    with pytest.raises(Refused, match="displayName is required"):
        d.create_label({})


def test_a_category_label_replaces_the_category_a_message_had(d):
    other = message_id("other")
    d.label_thread({"threadId": other, "labelIds": ["CATEGORY_SOCIAL"]})
    assert labels(d, other) == [["INBOX", "CATEGORY_SOCIAL"]]
    assert found(d, "category:promotions") == []
    assert found(d, "category:social") == [other]


@pytest.mark.parametrize(
    ("call", "arguments", "said"),
    [
        ("label_thread", {"threadId": THREAD, "labelIds": ["Label_7"]}, "labelId not "),
        (
            "unlabel_thread",
            {"threadId": "0123456789abcdef", "labelIds": ["INBOX"]},
            "Requested entity was not found.",
        ),
        ("label_thread", {"threadId": THREAD, "labelIds": []}, "labelIds is required"),
        ("label_thread", {"labelIds": ["INBOX"]}, "threadId is required"),
        ("label_thread", {"threadId": THREAD, "labelIds": ["SENT"]}, "set by Gmail"),
        ("unlabel_thread", {"threadId": THREAD, "labelIds": ["DRAFT"]}, "set by Gmail"),
        ("unlabel_thread", {"threadId": THREAD, "labelIds": ["SPAM"]}, "not be remov"),
        ("list_labels", {"x": 1}, "Unknown argument: x."),
    ],
)
def test_a_change_that_can_not_be_made_is_an_error_and_changes_nothing(
    d, call, arguments, said
):
    before = labels(d)
    with pytest.raises(Refused) as refused:
        d.call(call, arguments)
    assert said in str(refused.value)
    assert labels(d) == before


def test_minimal_gives_the_labels_without_the_text(d):
    (first, _) = d.get_thread({"threadId": THREAD, "messageFormat": "MINIMAL"})[
        "messages"
    ]
    assert "plaintextBody" not in first
    assert {"sender", "subject", "labelIds", "addressDisplayNames"} <= set(first)


def test_label_calls_touch_no_conversation_so_nothing_is_held_back(d):
    for call in ("list_labels", "label_thread", "unlabel_thread", "create_label"):
        assert d.touched(call, {}) == []


def test_every_key_of_a_label_result_is_named_by_googles_output_format(d):
    d.create_label({"displayName": "Taxes", "colorPreset": "LABEL_COLOR_PRESET_RED"})
    for name, result in (
        ("list_labels", d.list_labels({})),
        ("create_label", d.create_label({"displayName": "Bills"})),
        ("label_thread", d.label_thread({"threadId": THREAD, "labelIds": ["INBOX"]})),
    ):
        schema = next(t for t in CONTRACT["tools"] if t["name"] == name)
        output = schema["outputSchema"]
        assert _unnamed_keys(result, output, output.get("$defs", {})) == []
