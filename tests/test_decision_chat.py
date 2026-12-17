"""The opt-in fictional decision is a real, text-only web conversation."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
import test_api_app as web
from fastapi.testclient import TestClient

from assistant.agent import engine
from assistant.api import app
from assistant.conversations import harvest, titles
from assistant.models import gateway
from assistant.trace import recorder


@pytest.fixture
def trial(tmp_path, monkeypatch):
    """Fail on any attempt to warm or consult a second model, even after done."""
    unexpected = []

    def outside(*args, **kwargs):
        unexpected.append(True)
        raise AssertionError("outside the study decision")

    for module, name in (
        (app, "_read_ahead"),
        (app, "_open_door"),
        (app, "_sweeps"),
        (engine, "run_turn"),
        (engine, "_after_turn"),
        (engine, "read_ahead"),
        (harvest, "harvest_chat"),
        (titles, "name"),
        (gateway, "keep_loaded"),
        (gateway, "warm"),
        (gateway, "describe_models"),
        (recorder, "capture"),
    ):
        monkeypatch.setattr(module, name, outside)

    def client(callback):
        api = app.create_app(
            db_path=tmp_path / "decision.db",
            morning_demo=True,
            decision_answer=callback,
        )
        return TestClient(api, base_url=web.HERE)

    yield client
    assert not unexpected


def test_opt_in_is_limited_to_the_morning_preview(tmp_path):
    db_path = tmp_path / "app.db"
    with pytest.raises(ValueError, match="fictional morning"):
        app.create_app(db_path=db_path, decision_answer=str)
    for preview in (False, True):
        api = app.create_app(db_path=db_path, morning_demo=preview)
        client = TestClient(api, base_url=web.HERE)
        assert "decision_chat" not in client.get("/v0/status").json()


def test_current_evidence_only_with_real_stream_and_history(trial):
    seen = []
    answer = "Different delays make the scores hard to compare."

    def respond(question):
        seen.append(question)
        return answer

    with trial(respond) as client:
        assert client.get("/v0/status").json()["decision_chat"] is True
        switch = client.put("/v0/models/current", json={"model": "other"})
        assert switch.status_code == 409
        assert client.post("/v0/prepare").status_code == 204
        thread = web.new_thread(client)
        first = web.whole_turn(client, thread, "Compare my scores.")
        assert [event["event"] for event in first] == ["turn", "delta", "done"]
        assert web.glued(first) == answer
        assert first[-1]["data"] == {"stopped": None}
        assert not web.read_thread(client, thread)["naming"]
        assert web.whole_turn(client, thread, "Compare my scores.") == first
        answer = "That evidence is no longer available."
        second = web.whole_turn(client, thread, "What about now?", client_id="c2")
        assert web.glued(second) == answer

    # Reopening history never reruns the handler or supplies it with earlier turns.
    with trial(respond) as client:
        history = web.read_thread(client, thread)
        assert [web.text_of(turn) for turn in history["turns"]] == [
            web.glued(first),
            answer,
        ]
        assert seen == ["Compare my scores.", "What about now?"]
        assert [turn["user"] for turn in history["turns"]] == seen


@pytest.mark.parametrize("issue", ["model_error", "empty"])
def test_failure_is_terminal_and_recoverable(trial, issue):
    def handler(text):
        if text == "Again":
            return "Fresh check."
        if issue == "empty":
            return " "
        raise ValueError("internal details")

    with trial(handler) as client:
        thread = web.new_thread(client)
        first = web.whole_turn(client, thread, "Compare.")
        assert first[-1]["data"] == {"stopped": issue}
        assert not web.glued(first)
        assert web.read_thread(client, thread)["turns"][0]["stopped"] == issue
        assert (
            web.glued(web.whole_turn(client, thread, "Again", "new")) == "Fresh check."
        )


def test_stop_during_check_discards_late_answer(trial):
    started = threading.Event()
    resume = threading.Event()

    def delayed(text):
        started.set()
        assert resume.wait(5)
        return "This must never appear."

    with trial(delayed) as client, ThreadPoolExecutor(max_workers=1) as pool:
        thread = web.new_thread(client)
        pending = pool.submit(web.whole_turn, client, thread, "What changed?")
        try:
            assert started.wait(5)
            assert client.post(f"/v0/threads/{thread}/stop").json() == {"stopped": True}
        finally:
            resume.set()
        messages = pending.result(timeout=5)
        assert messages[-1]["data"] == {"stopped": "cancelled"}
        assert not web.glued(messages)
        [turn] = web.read_thread(client, thread)["turns"]
        assert turn["stopped"] == "cancelled" and not web.text_of(turn)


def test_cannot_harvest_attach_or_authorize_actions(trial):
    with trial(lambda text: "Study result.") as client:
        thread = web.new_thread(client)
        web.whole_turn(client, thread, "Question")
        path = f"/v0/threads/{thread}"
        assert client.post(path + "/save").status_code == 409
        assert client.delete(path + "?unsaved=save").status_code == 409
        assert client.post(path + "/attachments", content=b"other").status_code == 409
        result = client.post(
            path + "/messages",
            json={"text": "Should not run", "client_id": "x", "attachments": ["a"]},
        )
        assert result.status_code == 422
        assert (
            client.post(path + "/decisions/old", json={"answer": "yes"}).status_code
            == 409
        )
        assert client.delete(path + "?unsaved=discard").status_code == 204
