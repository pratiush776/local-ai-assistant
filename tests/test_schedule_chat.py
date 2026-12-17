"""Only the latest on-screen calendar can answer Today timing questions."""

import pytest
import test_continuity as trials
import test_morning_api as api

from assistant.today import initiative_chat as chat
from assistant.today import morning, week_reply
from assistant.today.findings import Finding, WebNote

demo = api.demo
ready = api.ready
trial = trials.trial


@pytest.fixture
def ask(demo):
    return lambda text: chat.answer(demo, "today", text)


def test_no_finding_required_for_date_scoped_read_only_calendar(ready, ask):
    before = trials.unchanged()
    answer = ask("What’s on my calendar today?")
    assert "Design studio" in answer and "10:00 AM" in answer
    assert "West Hall 210" in answer and "West Hall 204" not in answer
    assert "Renew the library book" in answer and "5:00 PM" in answer
    assert "Structures exam" not in answer
    assert "Bridge practice" not in answer
    assert "9:50 AM" in ask("What’s next?")
    assert "62 minutes" in ask("How much time do I have?")
    assert "5:00 PM" in ask("When is my reminder?")
    assert "60 minutes" in ask("How long does my design studio last?")
    assert "can’t make changes" in ask("Move my studio to 4")
    assert trials.unchanged() == before


def test_booking_change_and_removal_do_not_leave_stale_answers(ready, trial, ask):
    day = api.get(ready)
    placed = trials.post(ready, day, "place", idea_id="music", time="17:00", minutes=60)
    assert "60 minutes" in ask("How long is my Inside a chorus?")
    assert "5:00 PM" in ask("When is my chorus?")
    item = next(i for i in placed["items"] if i["idea_id"] == "music")
    edited = trials.post(
        ready,
        placed,
        "edit_item",
        item_id=item["item_id"],
        title="Guitar practice",
        time="09:10",
        minutes=32,
    )
    assert "Guitar practice" in ask("What's next?")
    assert "22 minutes" in ask("How much free time do I have?")
    assert "9:10 AM" in ask("When is my guitar practice?")
    assert "32 minutes" in ask("How long is guitar practice?")
    assert "Inside a chorus" not in ask("Show me my schedule")
    trials.post(ready, edited, "remove", idea_id="music")
    assert "can’t find" in ask("When is my guitar practice?")
    assert "Design studio" in ask("What is up next?")
    assert "62 minutes" in ask("How much time do I have before I leave?")


def test_overlap_name_and_shared_start_need_no_guess(ready, trial, ask):
    d = api.get(ready)
    placed = trials.post(ready, d, "place", idea_id="music", time="17:00")
    reminder = next(i for i in placed["items"] if i["kind"] == "reminder")
    trials.post(
        ready,
        placed,
        "edit_item",
        item_id=reminder["item_id"],
        title="Chorus tickets",
        time="17:00",
    )
    assert "Which calendar item" in ask("When is my chorus?")
    assert "Chorus tickets" not in ask("When is my Inside a chorus?")
    api.execute("DELETE FROM events WHERE id='studio'")
    both = ask("What's next?")
    assert "Chorus tickets" in both and "Inside a chorus" in both
    assert "tickets" not in ask("When is my next event?")


def test_recheck_includes_calendar_edits_that_do_not_advance_clock(
    ready, ask, monkeypatch
):
    read = morning.access

    def changing(path):
        snapshot = read(path)
        api.execute("UPDATE events SET title='Changed' WHERE id='studio'")
        return snapshot

    monkeypatch.setattr(morning, "access", changing)
    answer = ask("How long is my studio?")
    assert "schedule changed" in answer and "Design studio" not in answer


def test_unknown_time_and_empty_calendar(ready, ask):
    api.execute("DELETE FROM events")
    api.execute("DELETE FROM reminders")
    assert "can’t verify" in ask("How much time do I have?")
    assert "don’t see" in ask("What's next?")
    assert "don’t see" in ask("Show me my calendar today")


def test_web_note_is_current_and_separate_from_comparison(
    ready, trial, demo, ask, monkeypatch
):
    day = morning.access(demo)
    study = next(f for f in day.morning.findings if f.kind == "study")
    comparison = Finding(
        id="method",
        version="v1",
        kind="comparison",
        summary="Comparing practice methods",
        expires_at=study.expires_at,
        sources=[],
    )
    attached = study.model_copy(
        update={
            "web": WebNote(
                insight="An independent example.",
                next_step="Compare both examples.",
                limit="Course coverage unknown.",
                checked_on=day.date,
            )
        }
    )
    day.morning.findings[:] = [comparison, attached]
    monkeypatch.setattr(morning, "access", lambda _: day)

    def choose(f, q, **kw):
        assert f == attached
        return week_reply.Reply(answer=f.web.insight, sources=[])

    monkeypatch.setattr(week_reply, "answer", choose)
    assert "independent" in ask("What second method did you find online for my exam?")
    assert "independent" in ask("What did you find on the web?")
    assert chat._topics(day.morning.findings, "Which methods did we compare?") == [
        comparison
    ]
    day.morning.findings[:] = [comparison, study]
    assert "current finding" in ask("What did you find on the web?")
