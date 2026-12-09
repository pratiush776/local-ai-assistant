"""Background work follows the model chosen in Settings, read when each model call is
made: the distiller's report and each memory write decision, a document's title and its
date. A model passed on purpose (the memory eval's `--writer-model`) still wins. The
model server is a scripted fake behind the gateway, so each test reads back the model
each request named."""

import json
from datetime import UTC, datetime

import numpy as np
import pytest
from fake_model_server import reply

from assistant.conversations import distiller
from assistant.conversations.store import Message, Thread
from assistant.ingest import dating, titling
from assistant.memory import store as memory
from assistant.models import gateway

A, B = "model-a:4b", "model-b:4b"
REPORT = {
    "takeaways": [
        {
            "essence": "The user prefers tea",
            "evidence": "I prefer tea",
            "subject": "user",
        }
    ],
    "reference": None,
}


@pytest.fixture
def db(tmp_path, monkeypatch):
    """A database whose memory already holds one fact, so a takeaway needs a write
    decision from the model."""
    vector = np.ones(768, dtype="float32")
    monkeypatch.setattr(
        memory, "embed", lambda texts, prefix, **_: np.array([vector for _ in texts])
    )
    path = tmp_path / "app.db"
    memory.consolidate(
        "The user drinks coffee",
        observed_at=datetime(2026, 11, 1, tzinfo=UTC),
        source_trace_id="t0",
        path=path,
    )  # nothing stored yet: added without a model call
    return path


def _thread() -> Thread:
    return Thread(
        thread_id="th1",
        title="tea",
        status="retired",
        pinned=False,
        extracted_at=None,
        created_at="2026-12-01T10:00:00+00:00",
        last_message_at="2026-12-01T10:00:00+00:00",
        retired_at="2026-12-01T10:00:00+00:00",
    )


def _messages() -> list[Message]:
    return [Message(1, "th1", "user", "I prefer tea", "t")]


def _report_then_switch_to(model: str):
    """The distiller's report; the person switches to `model` while it is written."""

    def answer(seen):
        gateway.set_primary_model(model)
        return reply(json.dumps(REPORT))

    return answer


def test_a_switch_during_a_harvest_sends_the_next_write_decision_to_the_new_model(
    db, model_server
):
    gateway.set_primary_model(A)
    model_server.script(_report_then_switch_to(B), reply('{"action": "NOOP"}'))

    distiller.distill_thread(_thread(), _messages(), path=db)

    sent = [(c.purpose, c.json["model"]) for c in model_server.chats]
    assert sent == [("distill", A), ("memory_decision", B)]


def test_a_retry_after_a_switch_goes_to_the_new_model(db, model_server):
    def malformed_then_switch(seen):
        gateway.set_primary_model(B)
        return reply("not json")

    gateway.set_primary_model(A)
    model_server.script(
        malformed_then_switch, reply(json.dumps(REPORT)), reply('{"action": "NOOP"}')
    )

    distiller.distill_thread(_thread(), _messages(), path=db)

    sent = [(c.purpose, c.json["model"]) for c in model_server.chats]
    assert sent == [("distill", A), ("distill", B), ("memory_decision", B)]


def test_a_model_passed_on_purpose_makes_every_call_of_the_harvest(db, model_server):
    gateway.set_primary_model(A)
    model_server.script(_report_then_switch_to(B), reply('{"action": "NOOP"}'))

    distiller.distill_thread(_thread(), _messages(), model="writer:9b", path=db)

    sent = [(c.purpose, c.json["model"]) for c in model_server.chats]
    assert sent == [("distill", "writer:9b"), ("memory_decision", "writer:9b")]


def test_a_documents_title_and_date_go_to_the_model_chosen_as_of_each_call(
    model_server,
):
    gateway.set_primary_model(A)
    model_server.script(reply("A tea menu"), reply("2026-12-01"))
    titling.make_title("tea menu")
    dating.extract_date("tea menu, 1 December 2026")

    gateway.set_primary_model(B)
    model_server.script(reply("A tea menu"), reply("2026-12-01"))
    titling.make_title("tea menu")
    dating.extract_date("tea menu, 1 December 2026")

    sent = [(c.purpose, c.json["model"]) for c in model_server.chats]
    assert sent == [
        ("ingest_title", A),
        ("ingest_date", A),
        ("ingest_title", B),
        ("ingest_date", B),
    ]
