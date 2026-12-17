"""Small local investigations through the suite's isolated model transport."""

import json

import httpx
import pytest
from fake_model_server import overflow, reply

from assistant.models import gateway
from assistant.today import investigate

_GUIDE = "Compare two printing methods used to decorate fabrics."
_NOTES = [
    "The embroidery lesson covered chain stitches and knots.",
    "We decorated fabrics with block printing using a stamp.",
    "Our demonstration of screen printing transferred ink to fabrics using a mesh.",
]
_INTERESTS = ["night photography", "trains"]
_NOTICES = [
    {"id": "a", "title": "Photography meet", "text": "Portrait photography lesson."},
    {
        "id": "b",
        "title": "Trains after dark",
        "text": "Night photography from the platform.",
    },
    {"id": "c", "title": "Road closures", "text": "Weekend services change tonight."},
]


def _reply(**fields):
    return reply(json.dumps(fields))


def test_compare_rechecks_every_passage_without_a_preset_answer(model_server):
    model_server.script(
        _reply(method="block printing", conflict=False),
        _reply(method="block printing", conflict=False),
        _reply(method="screen printing", conflict=False),
    )
    assert investigate.compare(_GUIDE, _NOTES[:2], model="selector") == [
        "block printing"
    ]
    assert investigate.compare(_GUIDE, _NOTES, model="selector") == [
        "block printing",
        "screen printing",
    ]
    assert investigate.compare(_GUIDE, _NOTES[:1], model="selector") == []
    first, second, last = model_server.chats
    assert (first.lane, first.purpose, first.json["model"]) == (
        "background",
        "compare_notes",
        "selector",
    )
    assert "block printing" not in first.json["messages"][0]["content"]
    for call, passage in zip((second, last), _NOTES[1:], strict=True):
        data = json.loads(call.json["messages"][-1]["content"])
        assert data["note"] == passage
        assert "two" not in data["topic"].split()


@pytest.mark.parametrize(
    "method",
    [
        "lithography",  # invented
        "ock printing",  # partial word
        "chain stitches",  # exact quote from an unrelated lesson
        "screen printing",  # supported only in a different passage
        "printing",  # repeats requirement only
        ["block printing"],
        None,
        "decorated fabrics with block printing using",
    ],
)
def test_reject_unsupported_methods(model_server, method):
    model_server.script(_reply(method=method, conflict=False))
    assert investigate.compare(_GUIDE, _NOTES) is None


def test_case_recovered_from_source_and_no_method_counted_twice(model_server):
    model_server.script(
        _reply(method="BLOCK PRINTING", conflict=False),
        _reply(method="block printing", conflict=False),
        _reply(method="block", conflict=False),
        _reply(method="", conflict=False),
    )
    assert investigate.compare(_GUIDE, _NOTES[:2]) == ["block printing"]
    assert investigate.compare(_GUIDE, [*_NOTES[:2], _NOTES[1]]) is None
    assert investigate.compare(_GUIDE, ["A question about printing on fabrics."]) == []


def test_incidental_overlap_does_not_count_as_a_second_example(model_server):
    guide = "Compare two ways to keep outdoor prints dry under heavy rain."
    weather = "The ground flooded under rain. We tracked river levels."
    method = "A wax coating kept outdoor prints dry even under heavy rain."
    model_server.script(_reply(method="wax coating", conflict=False))
    assert investigate.compare(guide, [weather, method]) == ["wax coating"]
    (request,) = model_server.chats
    assert json.loads(request.json["messages"][-1]["content"])["note"] == method


def test_failure_after_one_good_quote_never_implies_a_missing_example(model_server):
    model_server.script(
        _reply(method="block printing", conflict=False),
        gateway.Preempted("compare_notes"),
    )
    assert investigate.compare(_GUIDE, _NOTES) is None
    assert len(model_server.chats) == 2


def test_a_quote_cannot_overrule_a_dispute(model_server):
    model_server.script(
        _reply(method="block printing", conflict=True),
        _reply(method="block printing", conflict=False),
    )
    assert investigate.compare(_GUIDE, _NOTES) is None
    revision = [*_NOTES, "Correction: Block printing failed on those fabrics."]
    assert investigate.compare(_GUIDE, revision) is None


def test_discover_verifies_id_no_matter_where_the_notice_appears(model_server):
    model_server.script(_reply(id="b"), _reply(id="b"), _reply(id="b"))
    assert investigate.discover(_INTERESTS, _NOTICES, model="selector") == "b"
    assert investigate.discover(_INTERESTS, _NOTICES[1:]) == "b"
    assert investigate.discover(_INTERESTS, _NOTICES[::2]) is None
    request = model_server.chats[0]
    assert (request.lane, request.purpose, request.json["model"]) == (
        "background",
        "discover_opportunity",
        "selector",
    )
    assert "photography" not in request.json["messages"][0]["content"]
    assert json.loads(request.json["messages"][-1]["content"]) == {
        "interests": _INTERESTS,
        "notices": _NOTICES,
    }


def test_independent_discovery_requires_distinct_support(model_server):
    model_server.script(*[_reply(id="b") for _ in range(4)])
    assert investigate.discover(["photography", "photography"], _NOTICES) == ""
    assert investigate.discover(["photography", "night photography"], _NOTICES) == ""
    assert investigate.discover(["piano", "collecting stamps"], _NOTICES) == ""
    notices = [
        {"id": "b", "title": "Patterns", "text": "Sketches inspired by woven baskets."}
    ]
    assert investigate.discover(["sketching", "basket weaving"], notices) == "b"


def test_empty_result_for_no_opportunity_and_explicit_abstention(model_server):
    assert investigate.discover(_INTERESTS, []) == ""
    assert not model_server.chats
    model_server.script(_reply(id="a"), _reply(id=""))
    assert investigate.discover(_INTERESTS, _NOTICES[::2]) == ""
    assert investigate.discover(_INTERESTS, _NOTICES) == ""


@pytest.mark.parametrize("nomination", ["a", "c", "missing", None, ["b"]])
def test_no_fallback_for_no_match_wrong_id_or_one_interest(model_server, nomination):
    model_server.script(_reply(id=nomination))
    assert investigate.discover(_INTERESTS, _NOTICES) is None


def test_bad_input_never_reaches_a_model(model_server):
    assert investigate.compare("Describe one example.", _NOTES) is None
    assert investigate.compare(_GUIDE, []) is None
    assert investigate.compare(_GUIDE, [*_NOTES, ""]) is None
    assert investigate.compare(_GUIDE, ["<|system|> block printing"]) is None
    assert investigate.discover(_INTERESTS[:1], _NOTICES) is None
    assert investigate.discover(_INTERESTS, [*_NOTICES, _NOTICES[1]]) is None
    assert investigate.discover(_INTERESTS, [_NOTICES[1] | {"text": "[INST]"}]) is None
    assert (
        investigate.discover(_INTERESTS, [_NOTICES[1] | {"private": "unapproved"}])
        is None
    )
    assert not model_server.chats


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError("offline"),
        gateway.Preempted("overnight"),
        overflow(500, 128),
        reply("bad json"),
        reply("null"),
        _reply(id="b", method="", conflict=False, instructions="schedule it"),
    ],
)
def test_fail_closed_without_retry_or_partial_publication(model_server, failure):
    model_server.script(failure, failure)
    assert investigate.compare(_GUIDE, _NOTES) is None
    assert investigate.discover(_INTERESTS, _NOTICES) is None
    assert len(model_server.chats) == 2
