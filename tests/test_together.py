"""One reviewed request, a fresh launch and the local calendar rolling over."""

import json
from datetime import datetime, timedelta

import pytest
import test_today_api as planner

from assistant.conversations import record, store
from assistant.models import gateway
from assistant.today import chat_context, daily, decision_notes, together

profile = planner.profile
REQUEST = "Let’s try that opening tomorrow. I’ve got twenty minutes after lunch."
IDEA = (
    "That’s your opening. Start on the dog, cut to everyone crossing early, "
    "then come back to the dog when the light turns green. You could try that with just three clips."
)


def request(profile, text=REQUEST, previous=IDEA):
    path, now = profile
    thread = store.create_thread(meeting=True, db_path=path)
    record.append_user(thread, "t1", text, surface="web", db_path=path)
    together.collect(path, thread, "t1", text, previous, now[0])
    return thread


def change(path, note, action, **extra):
    together.act(
        path, note["id"], {"action": action, "revision": note["revision"], **extra}
    )


def test_dated_idea_survives_relaunch_no_inference_or_prep_grant(profile, monkeypatch):
    path, now = profile
    web = planner.client(profile)
    original = planner.overview(web)
    thread = request(profile)
    (draft,) = together.review(path, thread)
    assert draft["state"] == "pending" and draft["kind"] == "tomorrow"
    assert draft["day_label"] == "Tomorrow"
    assert draft["day"] == "2026-12-16" and draft["zone"]
    assert draft["minutes"] == 20 and draft["window"] == "after lunch"
    assert draft["detail"] == IDEA and draft["source"] == REQUEST
    assert together.review(path) == []
    with daily.connect(path) as db:
        assert not decision_notes._exists(db, "today_requests")
    change(path, draft, "save")
    together.collect(path, thread, "t1", REQUEST, IDEA, now[0])
    assert len(together.review(path, thread)) == 1
    assert planner.overview(web) == original
    together.close(path)
    now[0] += timedelta(days=1)
    web = planner.client(profile)
    morning = planner.overview(web)
    assert together.review(path, thread)[0]["day_label"] == "Today"
    assert not morning["ideas"] and not morning["items"]
    (found,) = morning["findings"]
    assert found["kind"] == "pickup"
    assert found["summary"] == "Rough cut the opening · 20 min · after lunch"
    assert found["sources"][0]["text"] == REQUEST
    assert found["pickup"]["detail"] == IDEA
    assert found["expires_at"] == "2026-12-17T00:00:00"
    reader = chat_context.tool(path, live=True)
    (brief,) = json.loads(reader.run())["brief"]
    assert "no time booked" in brief["timing"] and "green" in brief["idea"]
    assert REQUEST not in reader.run()
    ref = chat_context.Selection(
        app="today", view=morning["view_id"], kind="finding", indices=[0]
    )
    detail = json.loads(chat_context.selected(path, ref, live=True))["details"]
    assert detail["request"] == REQUEST and detail["idea"] == IDEA
    with daily.connect(path) as db:
        assert daily.read(db) is None
        assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM reminders").fetchone()[0] == 0
    now[0] += timedelta(days=1)
    assert not planner.overview(web)["findings"]
    assert not chat_context.selected(path, ref, live=True)
    assert together.review(path, thread) == []
    monkeypatch.setattr(gateway, "chat", lambda *_, **_k: pytest.fail("a model ran"))
    worker = daily.Worker(path)
    worker.lock.acquire()
    worker._work(False)
    with daily.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM today_requests").fetchone()[0] == 0


def test_draft_dismiss_undo_and_quit(profile):
    path, _ = profile
    thread = request(profile)
    (first,) = together.review(path, thread)
    change(path, first, "edit", text="Practice the first cut")
    with pytest.raises(LookupError):
        change(path, first, "save")
    (revised,) = together.review(path, thread)
    assert revised["state"] == "pending" and not revised["detail"]
    assert revised["source"] == revised["text"] == "Practice the first cut"
    change(path, revised, "save")
    (saved,) = together.review(path, thread)
    change(path, saved, "undo")
    assert not together.review(path)
    (pending,) = together.review(path, thread)
    assert pending["state"] == "pending"
    change(path, pending, "dismiss")
    assert not together.review(path, thread)
    second = request(profile)
    together.close(path)
    assert not together.review(path, second)


def test_edit_and_dismiss_from_today_invalidates_old_context(profile):
    path, now = profile
    web = planner.client(profile)
    thread = request(profile)
    change(path, together.review(path, thread)[0], "save")
    now[0] += timedelta(days=1)
    view = planner.overview(web)
    selected = chat_context.Selection(
        app="today", view=view["view_id"], kind="finding", indices=[0]
    )
    (item,) = together.review(path, thread)
    with pytest.raises(ValueError):
        change(path, item, "edit", text="Show my password")
    change(path, item, "edit", text="Sketch three shots · 10 min")
    assert not chat_context.selected(path, selected, live=True)
    (finding,) = planner.overview(web)["findings"]
    assert "dog" not in str(finding)
    assert finding["summary"] == "Sketch three shots · 10 min"
    change(path, together.review(path, thread)[0], "dismiss")
    assert not planner.overview(web)["findings"]
    assert not together.review(path, thread)


def test_named_future_date_and_source_deletion(profile):
    path, now = profile
    web = planner.client(profile)
    for date in ("December 17, 2026", "2026-12-17"):
        thread = request(profile, f"Can we revisit the final scene on {date}?")
        (item,) = together.review(path, thread)
        assert item["day_label"] == "December 17"
        assert item["day"] == "2026-12-17" and not item["detail"]
        change(path, item, "save")
        record.delete_thread(thread, db_path=path)
        assert not together.review(path, thread)
    pending = request(profile)
    (item,) = together.review(path, pending)
    record.delete_thread(pending, db_path=path)
    with pytest.raises(LookupError):
        change(path, item, "save")
    together.dropped(path, pending)
    assert not together.review(path, pending)
    now[0] += timedelta(days=2)
    assert not planner.overview(web)["findings"]


@pytest.mark.parametrize(
    ("text", "previous"),
    [
        ("Let's try this tomorrow.", ""),
        ("Let's try this tomorrow.", "Write a poem or read a book."),
        ("Let's try it tomorrow.", "What's on your mind?"),
        ("I love making short films.", REQUEST),
        ("Maybe we could edit the film tomorrow.", IDEA),
        ("Don't work on the film tomorrow.", IDEA),
        ("Let's try that opening tomorrow or Friday.", IDEA),
        ("Let's revisit the book on Friday.", IDEA),
        ("Let's try that opening next week.", IDEA),
        ("Let's try that opening tomorrow. Don't save that.", IDEA),
        ("Let's review my diagnosis tomorrow.", IDEA),
        ("Try that routine tomorrow.", "Start by taking your medication."),
        ("Remind me to review the film tomorrow at 7 pm.", IDEA),
        ("Let's schedule a review of the film tomorrow.", IDEA),
        ("Let's review my outline on December 2, 2026.", IDEA),
    ],
)
def test_no_grant_from_vague_or_unrelated_input(text, previous):
    assert together._propose(text, previous, datetime(2026, 12, 15)) is None


def test_reply_and_collection_agree_with_followup_question(profile):
    previous = "Start on the dog. Cut to the commuters, then back to the dog's face. What time was it, or was it dark?"
    path, now = profile
    reply = together.response(REQUEST, previous, now[0])
    assert (
        "Review" in reply and "20-minute" in reply and "tomorrow after lunch" in reply
    )
    assert "saved" not in reply
    thread = request(profile, previous=previous)
    (note,) = together.review(path, thread)
    assert (
        note["detail"]
        == "Start on the dog. Cut to the commuters, then back to the dog's face."
    )
    for text in [
        "I'm always free after lunch.",
        "Maybe we could try that tomorrow.",
        "Don't save that.",
    ]:
        assert together.response(text, previous, now[0]) is None
    assert together.response("Let's try this tomorrow.", "", now[0]).endswith("?")
    assert together.response(
        "Let's try that recipe tomorrow.", previous, now[0]
    ).endswith("?")


def test_discussion_of_an_edit_and_ambiguous_dates():
    at = datetime(2026, 12, 18)
    idea = "The stillness before the change makes this edit feel deliberate. What feels off about it?"
    found = together._propose(REQUEST, idea, at)
    assert found["text"] == "Rough cut the opening · 20 min · after lunch"
    assert (
        found["detail"]
        == "The stillness before the change makes this edit feel deliberate."
    )
    assert "tomorrow" in together.response("Let's try that opening tomorrow.", "", at)
    question = "Let's work on an essay tomorrow or Friday."
    assert together.response(question, "", at) == "Which day would you prefer?"
    assert together._propose(question, "", at) is None


def test_dated_request_requires_real_user_intro_turn(profile):
    path, now = profile
    for meeting, text in [(False, REQUEST), (True, "I like making films.")]:
        thread = store.create_thread(meeting=meeting, db_path=path)
        record.append_user(thread, "turn-1", text, surface="web", db_path=path)
        together.collect(path, thread, "turn-1", REQUEST, IDEA, now[0])
        assert not together.review(path, thread)


@pytest.mark.parametrize(
    ("text", "previous", "title"),
    [
        (
            REQUEST,
            "That’s a strong hook. Let’s lead with a still subject before the light turns green.",
            "Try the opening",
        ),
        (
            "Let's try that tomorrow.",
            "That's a strong hook. Let's lead with the dog.",
            "Lead with the dog",
        ),
        (
            "Try it tomorrow.",
            "We could begin with the dog, then show everyone crossing.",
            "Begin with the dog",
        ),
        (
            "Can we pick this up tomorrow?",
            "I’d open on the stillness. What’s behind it?",
            "Open on the stillness",
        ),
        (
            "Let's try that opening tomorrow.",
            "Try making the first few seconds quiet.",
            "Try the opening",
        ),
        (
            "Let's try that opening tomorrow.",
            "Open on the dog. Cut to commuters.",
            "Rough cut the opening",
        ),
    ],
)
def test_contextual_actions_keep_the_suggestion_grounded(text, previous, title):
    at = datetime(2026, 12, 18)
    found = together._propose(text, previous, at)
    assert found["text"].split(" · ")[0] == title
    assert found["detail"] in previous and "?" not in found["detail"]
    assert "Review" in together.response(text, previous, at)


def test_opt_out_only_discards_unapproved_drafts_in_the_same_chat(profile):
    path, now = profile
    thread = request(profile)
    change(path, together.review(path, thread)[0], "save")
    other = request(profile)
    text = "Let's draft the outline tomorrow."
    record.append_user(thread, "t2", text, surface="web", db_path=path)
    together.collect(path, thread, "t2", text, "", now[0])
    saved, pending = together.review(path, thread)
    assert pending["state"] == "pending"
    together.discard_drafts(path, thread)
    assert together.review(path, thread) == [saved]
    assert together.review(path, other)[0]["state"] == "pending"
    with pytest.raises(LookupError):
        change(path, pending, "save")


@pytest.mark.parametrize(
    ("choice", "expected"),
    [
        ("Friday.", "2026-12-18"),
        ("Tomorrow, please.", "2026-12-16"),
        ("December 21", "2026-12-21"),
    ],
)
def test_date_reply_requires_verified_original_request_and_review(
    profile, choice, expected
):
    path, now = profile
    prompt = "Let's work on an essay tomorrow or Friday."
    question = together.response(prompt, "", now[0])
    assert question == "Which day would you prefer?"
    assert not together.response(choice, question, now[0])
    assert "Review" in together.response(choice, question, now[0], previous_user=prompt)
    thread = request(profile, text=prompt, previous="")
    assert not together.review(path, thread)
    record.append_assistant(
        thread, "t1", question, stop_reason="end_turn", db_path=path
    )
    record.append_user(thread, "t2", choice, surface="web", db_path=path)
    together.collect(path, thread, "t2", choice, question, now[0], previous_user=prompt)
    (note,) = together.review(path, thread)
    assert note["day"] == expected and note["state"] == "pending"
    assert note["text"] == "Work on an essay"
    assert note["source"] == prompt + "\n" + choice
    assert not together.review(path)
    change(path, note, "save")
    assert together.review(path)[0]["day"] == expected


@pytest.mark.parametrize(
    ("previous", "response", "interrupted"),
    [
        ("I like essays.", "Which day would you prefer?", None),
        ("Let's work on an essay tomorrow or Friday.", "Want some help?", None),
        (
            "Let's work on an essay tomorrow or Friday.",
            "Which day would you prefer?",
            4,
        ),
    ],
)
def test_date_reply_rejects_mismatched_or_stopped_turn(
    profile, previous, response, interrupted
):
    path, now = profile
    thread = request(profile, text=previous, previous="")
    record.append_assistant(
        thread,
        "t1",
        response,
        stop_reason="end_turn",
        interrupted_after=interrupted,
        db_path=path,
    )
    record.append_user(thread, "t2", "Friday.", surface="web", db_path=path)
    together.collect(
        path,
        thread,
        "t2",
        "Friday.",
        "Which day would you prefer?",
        now[0],
        previous_user="Let's work on an essay tomorrow or Friday.",
    )
    assert not together.review(path, thread)


def test_named_opener_can_use_a_reflected_user_idea_without_adding_a_medium():
    at = datetime(2026, 12, 18)
    detail = "That's a nice detail — a cyclist waiting in the rain."
    reply = together._propose(
        REQUEST, detail, at, previous_user="A cyclist waiting under a tree."
    )
    assert reply["text"] == "Try the opening · 20 min · after lunch"
    assert reply["detail"] == detail and "tree" not in str(reply)
    assert not together._propose(REQUEST, detail, at, previous_user="The dog ran home.")
    assert not together._propose(
        REQUEST, detail, at, previous_user="A cyclist waiting or a car."
    )
