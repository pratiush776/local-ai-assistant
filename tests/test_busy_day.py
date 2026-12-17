"""The visible opening, chat, user edits and project reports share one day."""

import json
from unittest.mock import Mock

import pytest
import test_jules_profile as jules
import test_morning_api as api

from assistant.today import (
    continuity,
    initiative_chat,
    investigation,
    morning,
    update_review,
)
from assistant.tools import store

owner = jules.owner


@pytest.fixture
def web(owner):
    c = api.client(owner)
    c.app.state.local_project = True
    return c


def ask(web, d, text, prior=None, key="project-exhibit"):
    item = next(f for f in d["findings"] if f["id"] == key)
    return web.post(
        api.PATH + "/ask",
        json={
            "id": key,
            "version": item["version"],
            "revision": d["revision"],
            "question": text,
            "prior_report": prior,
        },
    )


def change(web, d, **body):
    return web.post(api.PATH + "/morning", json={"revision": d["revision"], **body})


def test_each_clock_step_and_chat_uses_the_same_opening(owner, web):
    def chat(text):
        return initiative_chat.answer(owner, "thread", text)

    opening = api.get(web)
    assert "22 min" in chat("What can I do now?")
    answer = chat("Tell me about the cards")
    assert (
        answer.count("?") == 1
        and "Museum caption" in answer
        and "Supper place" in answer
    )
    assert "Kit" in chat("Tell me about museum caption cards")
    assert "blank museum" in chat("Tell me about Write six museum caption cards")
    short = api.post(web, opening, "advance")
    assert "7 min" in chat("What fits now?") and "15 minutes" in chat(
        "How much time do I have?"
    )
    assert "9:33 AM" in chat("What's next?") and "10:20 AM" in chat("Show me the brief")
    assert (
        change(
            web, opening, action="place", idea_id=jules.CAPTIONS, time="09:20"
        ).status_code
        == 409
    )
    assert (
        change(
            web, short, action="place", idea_id=jules.CAPTIONS, time="09:20"
        ).status_code
        == 409
    )
    restored = api.post(web, short, "reset")
    assert restored["items"] == opening["items"]


@pytest.mark.parametrize("after", [False, True])
def test_an_owner_edit_wins_over_an_incoming_change_and_rewind(web, owner, after):
    day = api.get(web)
    if after:
        day = api.post(web, day, "advance")
    visit = day["items"][0]
    edited = (
        change(
            web,
            day,
            action="edit_item",
            item_id=visit["item_id"],
            time="09:25",
            minutes=14,
        )
        .raise_for_status()
        .json()["morning"]
    )
    short = edited if after else api.post(web, edited, "advance")
    assert (
        short["minutes_free"] == 7 and not short["suggested_id"] and not short["nudge"]
    )
    assert "leave this gap open" in initiative_chat.answer(
        owner, "thread", "What fits now?"
    )
    assert not any(f["kind"] == "update" for f in short["findings"])
    reset = api.post(web, short, "reset")
    assert reset["items"][0]["start"].endswith("09:25:00")


@pytest.mark.parametrize(
    "report,kind,answer",
    [
        ("I finished the cards.", "which", "The museum ones."),
        ("We finished all the museum caption cards.", "who", "I did."),
    ],
)
def test_clarification_never_keeps_a_fragment_or_crosses_projects(
    web, owner, monkeypatch, report, kind, answer
):
    d = api.get(web)
    approved = Mock(return_value=True)
    monkeypatch.setattr(update_review, "eligible", approved)
    q = ask(web, d, report).raise_for_status().json()
    assert (
        q["clarify"] == kind and q["answer"].count("?") == 1 and "keep_token" not in q
    )
    if kind == "which":
        assert "finish" not in q["answer"]
    approved.assert_not_called()
    preview = ask(web, d, answer, report).raise_for_status().json()
    whole = report + " " + answer
    assert preview["reviewed_text"] == whole and api.get(web) == d
    target = next(f for f in d["findings"] if f["id"] == "project-exhibit")
    action = {
        "action": "keep_update",
        "finding_id": target["id"],
        "version": target["version"],
        "keep_token": preview["keep_token"],
    }
    assert change(web, d, update_text=answer, **action).status_code == 409
    saved = (
        change(web, d, update_text=whole, **action).raise_for_status().json()["morning"]
    )
    assert saved["suggested_id"] == jules.PLACES and saved["items"] == d["items"]
    assert ask(web, d, answer, report).status_code == 409
    tomorrow = api.post(web, saved, "next_day")
    assert tomorrow["suggested_id"] == jules.PLACES and not tomorrow["nudge"]
    assert whole in initiative_chat.answer(
        owner, "another", "Tell me about Museum caption cards"
    )
    assert whole not in initiative_chat.answer(
        owner, "another", "Tell me about Supper place cards"
    )
    assert {i["id"] for i in tomorrow["ideas"]} == {jules.PLACES}


def test_negative_reports_do_not_offer_to_keep_or_ask_again(web, monkeypatch):
    d = api.get(web)
    monkeypatch.setattr(update_review, "eligible", Mock(side_effect=AssertionError))
    for text in [
        "I wrote all four supper place cards.",
        "I still have two caption cards to write.",
        "I haven't finished the museum cards.",
    ]:
        response = ask(web, d, text).raise_for_status().json()
        assert "keep_token" not in response and "?" not in response["answer"]
    assert api.get(web) == d


def test_removing_one_goal_does_not_make_it_a_fallback_for_a_different_task(owner):
    with store.connect() as db:
        db.execute("DELETE FROM decision_notes WHERE id='guests'")
    d = morning.access(owner).morning
    assert [i.id for i in d.ideas] == [jules.CAPTIONS]
    assert all("Birthday plans" not in str(f) for f in d.findings)


@pytest.mark.parametrize(
    "report",
    [
        "Kit and I managed just one complete set of museum caption cards before closing.",
        "We ran out of ink. Between me and Kit only one set of museum captions got done.",
    ],
)
def test_a_single_shared_result_needs_an_actor(web, monkeypatch, report):
    d = api.get(web)
    monkeypatch.setattr(update_review, "eligible", Mock(side_effect=AssertionError))
    q = ask(web, d, report).raise_for_status().json()
    assert q["clarify"] == "who" and q["answer"].count("?") == 1
    assert "keep_token" not in q and api.get(web) == d


def test_answer_naming_other_project_cannot_be_offered_on_this_card(web, monkeypatch):
    d = api.get(web)
    monkeypatch.setattr(update_review, "eligible", Mock(side_effect=AssertionError))
    result = (
        ask(web, d, "The supper ones.", "I finished the cards.")
        .raise_for_status()
        .json()
    )
    assert "keep_token" not in result and api.get(web) == d


def test_missing_scope_cannot_borrow_the_other_projects_notes(owner):
    with store.connect() as db:
        db.execute("""UPDATE week_sources
            SET material=json_remove(material,'$.goals[1].series')
            WHERE kind IN ('investigation','personal')""")
        for check in (continuity, investigation):
            assert check._scopes(db, jules.OPENING) == []
        db.execute("""UPDATE week_sources
            SET material=json_set(material,'$.goals[0].approved',0)
            WHERE kind IN ('investigation','personal')""")
        for check in (continuity, investigation):
            assert check._scopes(db, jules.OPENING) == []


def test_later_does_not_trigger_another_invitation_at_the_same_time(owner, web):
    with store.connect() as db:
        data = json.loads(
            db.execute(
                "SELECT material FROM week_sources WHERE kind='personal'"
            ).fetchone()[0]
        )
        for goal in data["goals"]:
            goal["invite"] = True
            goal["text"] = goal["text"].replace(" No reminders.", "")
        db.execute(
            "UPDATE week_sources SET material=? WHERE kind='personal'",
            (json.dumps(data),),
        )
    continuity.prepare(owner, jules.OPENING)
    d = api.get(web)
    intact = (
        change(
            web, d, action="edit_item", item_id=d["items"][0]["item_id"], time="10:30"
        )
        .raise_for_status()
        .json()["morning"]
    )
    offered = api.post(web, intact, "advance")
    assert offered["nudge"] == jules.CAPTIONS
    deferred = api.post(web, offered, "later")
    assert deferred["nudge"] is None and deferred["suggested_id"] == jules.PLACES
    assert api.get(web) == deferred
