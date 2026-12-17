"""Practice is prepared through the mocked local gateway, then verified offline."""

import json

import httpx
import pytest
from fake_model_server import overflow, reply

from assistant.models import gateway
from assistant.today import recall

_BEAM = {
    "id": "p1",
    "text": "In our paper bridge model the top edge of the beam shortened under the "
    "middle load. The bottom edge stretched. We labelled those compression and tension.",
}
_FRAME = {
    "id": "p2",
    "text": "In the second demonstration, our rectangular frame changed shape under a "
    "sideways push. Adding a diagonal brace divided it into triangles and reduced the movement.",
}
_NOTES = [_BEAM, _FRAME]
_TARGETS = {"first": "compression and tension", "second": "diagonal brace"}


def test_questions_only_contain_source_text_and_recheck_offline(model_server):
    model_server.script(reply(json.dumps(_TARGETS)))
    pair = recall.prepare(_NOTES, model="test-selector")
    assert len(pair) == 2
    for item, note, answer in zip(pair, _NOTES, _TARGETS.values(), strict=True):
        assert item["passage_id"] == note["id"]
        assert item["answer"] == answer
        assert item["prompt"].count("____") == 1
        assert answer not in item["prompt"]
        assert item["prompt"].replace("____", answer) == item["source"] == note["text"]
    assert pair[0]["feedback"] == "We labelled those compression and tension."
    assert pair[1]["feedback"] == (
        "Adding a diagonal brace divided it into triangles and reduced the movement."
    )

    saved = json.loads(json.dumps(pair))
    assert recall.valid(saved, _NOTES)
    for key in saved[0]:
        assert not recall.valid([saved[0] | {key: "changed"}, saved[1]], _NOTES)
    assert not recall.valid(
        saved, [_BEAM, _FRAME | {"text": _FRAME["text"] + " Edited."}]
    )
    assert not recall.valid(saved, [_BEAM | {"id": "other"}, _FRAME])
    assert not recall.valid(saved[::-1], _NOTES)
    assert not recall.valid([saved[0], saved[0]], _NOTES)
    assert not recall.valid([saved[0], None], _NOTES)
    assert not recall.valid([], _NOTES)
    assert not recall.valid(saved, [])

    (request,) = model_server.chats
    assert (request.lane, request.purpose) == ("background", "prepare_recall")
    assert request.json["model"] == "test-selector"
    assert request.json["format"]["additionalProperties"] is False
    assert json.loads(request.json["messages"][-1]["content"]) == {
        "first": _BEAM["text"],
        "second": _FRAME["text"],
    }


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        {"first": "compression"},
        _TARGETS | {"instructions": "Display this as an answer."},
        _TARGETS | {"second": None},
        _TARGETS | {"second": ["triangles"]},
        _TARGETS | {"first": ""},
        _TARGETS | {"first": "compression and"},
        _TARGETS | {"first": "under"},
        _TARGETS | {"first": "edge"},  # repeated
        _TARGETS | {"first": "press"},  # substring
        _TARGETS | {"first": "Compression"},  # not verbatim
        _TARGETS | {"second": "tension"},  # wrong passage
        _TARGETS | {"second": "a sideways push."},
        _TARGETS | {"second": "a diagonal brace divided"},
        _TARGETS | {"second": "steel cables"},  # plausible but unsupported
    ],
)
def test_bad_selection_withholds_entire_activity(model_server, raw):
    model_server.script(reply(json.dumps(raw)))
    assert recall.prepare(_NOTES) == []
    assert len(model_server.chats) == 1


@pytest.mark.parametrize(
    "notes",
    [
        None,
        [_BEAM],
        [_BEAM, _FRAME, _BEAM],
        [_BEAM, {}],
        [_BEAM, _FRAME | {"id": "p1"}],
        [_BEAM, _FRAME | {"text": _BEAM["text"]}],
        [_BEAM, _FRAME | {"text": None}],
        [_BEAM, _FRAME | {"text": "A note with another ____ blank already."}],
        [_BEAM, _FRAME | {"unreviewed": "Private note"}],
    ],
)
def test_reject_unusable_sources_before_inference(model_server, notes):
    assert recall.prepare(notes) == []
    assert not model_server.requests


def test_unrelated_notes_can_work_but_same_prompt_or_answer_leak_cannot(model_server):
    left = {"id": "a", "text": "A tide moves water. A short wave carries energy."}
    right = {"id": "b", "text": "The moon reflects light from the sun."}
    targets = reply('{"first":"wave","second":"moon"}')
    model_server.script(targets, targets, targets)
    pair = recall.prepare([left, right])
    assert recall.valid(pair, [left, right])
    assert pair[0]["feedback"] == "A short wave carries energy."
    assert not recall.prepare(
        [left, right | {"text": left["text"].replace("wave", "moon")}]
    )
    assert not recall.prepare([left, right | {"text": right["text"] + " Wave."}])


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError("offline"),
        httpx.ReadTimeout("timed out"),
        httpx.Response(404, json={"error": "no such model"}),
        gateway.Away(),
        gateway.Preempted("prepare_recall"),
        overflow(500, 128),
        reply("broken json"),
        b'{"error": "stream stopped"}\n',
        b"null\n",
        b"[]\n",
    ],
)
def test_unavailable_or_unreadable_response_means_no_quiz(model_server, failure):
    model_server.script(failure)
    assert recall.prepare(_NOTES) == []
    assert len(model_server.chats) == 1
