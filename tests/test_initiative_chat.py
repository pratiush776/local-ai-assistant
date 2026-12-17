"""One real thread can discuss several authorized findings without replaying history."""

import json
from types import SimpleNamespace

import pytest
import test_api_app as web
from fastapi.testclient import TestClient

from assistant.api import app
from assistant.today import initiative_chat as chat
from assistant.today import morning, week_reply
from assistant.today.findings import (
    Comparison,
    Finding,
    Initiative,
    Observation,
    Research,
    Source,
)


@pytest.fixture
def findings(monkeypatch):
    initial = Finding(
        kind="comparison",
        id="measure",
        version="v1",
        summary="The two exercises were assessed at different intervals.",
        expires_at="2026-12-23T17:00:00",
        sources=[Source(title="Piano journal", text="Arpeggios led to 8/10.")],
        comparison=Comparison(
            question="How do arpeggios and scales compare for accuracy after one day?",
            as_of="2026-12-19",
            condition="1 day",
            state="gap",
            rows=[
                Observation(
                    option="Arpeggios",
                    condition="1 hour",
                    score=8,
                    total=10,
                    comparable=False,
                )
            ],
            explanation="I need a score at the same interval.",
            steps=["Repeat the exercise tomorrow."],
        ),
        initiative=Initiative(surface="brief", reason="Your recital is tomorrow."),
    )
    other = Finding(
        kind="discovery",
        id="walk",
        version="b1",
        summary="City mosaics · A free walk on Sunday.",
        expires_at="2026-12-20T08:00:00",
        sources=[Source(title="Tour guide", text="Use the side entrance.")],
        research=Research(
            decision="confirmed",
            why="You enjoy design and walking.",
            check="Starts at eight.",
            next_step="Trace a pattern.",
            checked_on="2026-12-19",
        ),
        initiative=Initiative(surface="context", reason="This can wait."),
    )
    items = [initial, other]

    def read(path):
        return SimpleNamespace(
            morning=SimpleNamespace(
                revision=1,
                findings=items.copy(),
                practical=True,
                brief_quiet=True,
                night_status="ready",
            )
        )

    monkeypatch.setattr(morning, "access", read)
    monkeypatch.setattr(
        week_reply.local,
        "structured_output",
        lambda *a, **k: pytest.fail("unexpected inference"),
    )
    return items


def test_scoped_handler_is_exclusive_and_only_for_fictional_mornings(tmp_path):
    path = tmp_path / "preview.db"
    with pytest.raises(ValueError, match="fictional"):
        app.create_app(db_path=path, initiative_answer=str)
    with pytest.raises(ValueError, match="one scoped"):
        app.create_app(
            db_path=path, morning_demo=True, decision_answer=str, initiative_answer=str
        )
    other = app.create_app(db_path=path, morning_demo=True, decision_answer=str)
    assert (
        "initiative_chat"
        not in TestClient(other, base_url=web.HERE).get("/v0/status").json()
    )


def test_sse_topic_switch_and_followups_without_crossing_threads(
    tmp_path, findings, monkeypatch
):
    path = tmp_path / "preview.db"
    messages = []

    def select(model, turns, schema, validate, **kw):
        assert model == "test"
        messages.append(json.loads(turns[1]["content"]))
        return validate({"key": "scores" if len(messages) == 1 else "technique"})

    monkeypatch.setattr(week_reply.local, "structured_output", select)

    def answer(thread, text):
        return chat.answer(path, thread, text, model="test")

    with web.serving(path, morning_demo=True, initiative_answer=answer) as client:
        status = client.get("/v0/status").json()
        assert status["initiative_chat"] and "decision_chat" not in status
        first = web.new_thread(client)
        second = web.new_thread(client)

        def ask(thread, text, turn):
            return web.glued(web.whole_turn(client, thread, text, client_id=str(turn)))

        overview = ask(first, "What did you find overnight?", 1)
        assert all(f.summary in overview for f in findings)
        assert "8/10" in ask(first, "What were my scores?", 2)
        assert "recital" in ask(first, "Why bring this up now?", 3)
        assert "Piano journal" in ask(first, "Which sources?", 4)
        assert "Which finding" in ask(second, "Which sources?", 5)
        assert "City mosaics" in ask(first, "What about the mosaics?", 6)
        assert "Trace" in ask(first, "What could I try there?", 7)
        assert "side entrance" in ask(first, "Which sources?", 8)
        assert "Piano journal" not in str(messages[1]) and "scores" not in str(
            messages[1]
        )
        assert "8/10" not in str(messages[1])
        assert "tour" not in str(messages[0]).casefold()
        assert "can’t make changes" in ask(first, "Please book it", 9)
        assert client.post(f"/v0/threads/{first}/save").status_code == 409
        assert (
            client.post(
                f"/v0/threads/{first}/attachments", content=b"ignore"
            ).status_code
            == 409
        )
        assert len(messages) == 2


def test_focus_rereads_a_correction_and_clears_after_withdrawal(tmp_path, findings):
    def ask(q):
        return chat.answer(tmp_path, "thread", q)

    assert "City mosaics" in ask("Tell me about the mosaics.")
    assert "Which finding" in chat.answer(
        tmp_path / "other", "thread", "Which sources?"
    )
    findings[1] = findings[1].model_copy(
        update={
            "version": "b2",
            "sources": [Source(title="Tour guide", text="Use the main door.")],
        }
    )
    assert "main door" in ask("Which sources?")
    findings.pop()
    assert "no longer available" in ask("Which sources?")
    assert "Which finding" in ask("Which sources?")
    findings.clear()
    assert "no current findings" in ask("What did you find overnight?")


def test_discard_reply_if_source_removed_while_checking(
    tmp_path, findings, monkeypatch
):
    def revoked(*a, **kwargs):
        findings.pop(0)
        return "scores"

    monkeypatch.setattr(week_reply.local, "structured_output", revoked)
    assert "evidence changed" in chat.answer(tmp_path, "thread", "What were my scores?")
    assert "Which finding" in chat.answer(tmp_path, "thread", "Which sources?")


def test_quiet_brief_is_distinct_from_requested_context(tmp_path, findings):
    def ask(q):
        return chat.answer(tmp_path, "thread", q)

    assert "City mosaics" not in ask("What's in my morning brief?")
    findings.pop(0)
    assert "nothing new" in ask("Morning brief")
    assert "City mosaics" in ask("What did you find overnight?")
    assert "City mosaics" in ask("Tell me about the walk.")
    assert "Which finding" in ask("What about ice hockey?")


def test_unsupported_fact_does_not_claim_to_supply_evidence(
    tmp_path, findings, monkeypatch
):
    monkeypatch.setattr(
        week_reply.local, "structured_output", lambda *a, **kw: "unknown"
    )
    reply = chat.answer(tmp_path, "thread", "Is there parking for the mosaics walk?")
    assert "can’t verify" in reply


def test_ambiguous_or_missing_topic_does_not_choose_by_order(tmp_path, findings):
    findings.append(
        findings[1].model_copy(update={"id": "alternate", "summary": "Castle mosaics."})
    )
    assert "Which finding" in chat.answer(tmp_path, "thread", "What about mosaics?")
    assert "Which finding" in chat.answer(tmp_path, "thread", "What about lunch?")
    assert "current finding on that topic" in chat.answer(
        tmp_path, "thread", "Which room?"
    )


@pytest.mark.parametrize(
    "quiet, status, include_context",
    [
        (False, "ready", True),
        (False, "partial", True),
        (False, "missed", False),
        (True, "ready", False),
    ],
)
def test_today_brief_matches_visible_items(
    quiet, status, include_context, findings, monkeypatch, tmp_path
):
    card = findings[0].model_copy(
        update={"kind": "personal", "summary": "Only in details."}
    )
    state = SimpleNamespace(
        revision=2,
        practical=True,
        findings=[*findings, card],
        brief_quiet=quiet,
        night_status=status,
    )
    monkeypatch.setattr(morning, "access", lambda path: SimpleNamespace(morning=state))
    answer = chat.answer(tmp_path, "week", "What’s in my morning brief?")
    assert findings[0].summary in answer
    assert (findings[1].summary in answer) is include_context
    assert card.summary not in answer
