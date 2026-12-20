"""Fresh desktop conversations through the same HTTP and SSE routes as the UI."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest
import test_api_app as webapp
import test_desktop_profile as desktop

from assistant import owner
from assistant.conversations import record, store

profile = desktop.profile
start = webapp.start
names = webapp.names
ran = webapp.ran


@pytest.fixture
def web(profile, start, names, ran):
    with webapp.serving(profile[0], desktop=True) as client:
        yield client


def begin(client):
    response = client.post("/v0/meeting", json={"guided": True})
    assert response.status_code == 201
    return response.json()["thread_id"]


def turn(client, thread, text):
    events = webapp.whole_turn(client, thread, text, uuid4().hex)
    assert any(e.get("event") == "done" for e in events), events
    reply = webapp.glued(events)
    assert reply, events
    return reply


def review(client, thread):
    response = client.get(f"/v0/meeting/{thread}")
    assert response.headers["cache-control"] == "no-store"
    return response.raise_for_status().json()


def finish(client, thread, revision, selected, mode="skip"):
    return client.post(
        f"/v0/meeting/{thread}/finish",
        json={"revision": revision, "mode": mode, "selected": selected},
    )


def texts(notes):
    return {n["kind"]: n["text"] for n in notes}


def test_name_correction_stale_finish_subset_and_new_chat(
    profile, start, names, ran, model_server
):
    path, _ = profile
    with webapp.serving(path, desktop=True) as first:
        assert first.get("/v0/profile").json() == desktop.FRESH
        thread = begin(first)
        assert "call you" in turn(first, thread, "Hi Splash!").lower()
        assert "Rory" in turn(first, thread, "Rory")
        assert "Rory" in turn(first, thread, "What's my name?")
        before = review(first, thread)["guide"]
        assert before["next"] == "project" and texts(before["notes"]) == {
            "name": "Rory"
        }
        assert first.get("/v0/owner").json() == {"notes": []}
    with webapp.serving(path, desktop=True) as second:
        status = second.get("/v0/profile").json()
        assert (
            status["resume"] == thread
            and not status["onboarded"]
            and not status["name"]
        )
        assert "Sam" in turn(second, thread, "Actually call me Sam.")
        assert finish(second, thread, before["revision"], ["name"]).status_code == 409
        assert "Sam" in turn(second, thread, "What’s my name?")
        turn(second, thread, "I make ceramic lamps. I usually work in the evenings.")
        assert review(second, thread)["guide"]["next"] == "preference"
        turn(second, thread, "Keep replies short.")
        state = review(second, thread)
        guide = state["guide"]
        assert guide["next"] is None and not state["notes"]
        assert texts(guide["notes"]) == {
            "name": "Sam",
            "project": "I make ceramic lamps",
            "routine": "I usually work in the evenings",
            "preference": "Keep replies short",
        }
        assert not owner.context(path)
        selected = ["name", "preference"]
        response = finish(second, thread, guide["revision"], selected)
        assert response.raise_for_status().json()["state"] == "skipped"
        assert finish(second, thread, guide["revision"], selected).status_code == 409
        assert review(second, thread)["guide"] == {"state": "finished"}
        assert second.get("/v0/preparation").json()["state"] == "off"
    with webapp.serving(path, desktop=True) as third:
        assert third.get("/v0/profile").json() == {"name": "Sam", "onboarded": True}
        assert texts(third.get("/v0/owner").json()["notes"]) == {
            "name": "Sam",
            "preference": "Keep replies short",
        }
        chat = webapp.new_thread(third)
        assert "Sam" in turn(third, chat, "What’s my name?")
        answer = "Dawn reached the pier before the ferry did."
        model_server.script(webapp.reply(answer))
        assert (
            turn(third, chat, "Can you suggest a first line for a postcard?") == answer
        )
        prompt = str(model_server.chats[-1].json["messages"])
        assert "Keep replies short" in prompt and "ceramic lamps" not in prompt
        assert "Rory" not in prompt and "evenings" not in prompt


def test_interruptions_and_skip_are_respected(web, model_server):
    thread = begin(web)
    turn(web, thread, "My name is Lina.")
    answer = "Dawn reached the pier before the ferry did."
    model_server.script(webapp.reply(answer))
    assert turn(web, thread, "Can you suggest a first line for a postcard?") == answer
    draft = review(web, thread)["guide"]
    assert draft["next"] == "project" and not draft["waiting"]
    assert texts(draft["notes"]) == {"name": "Lina"}
    turn(web, thread, "Resume setup")
    turn(web, thread, "Skip")
    assert review(web, thread)["guide"]["next"] == "routine"
    turn(web, thread, "Skip the rest")
    guide = review(web, thread)["guide"]
    assert guide["next"] is None
    assert (
        finish(web, thread, guide["revision"], ["name", "project"]).status_code == 422
    )
    assert finish(web, thread, guide["revision"], []).is_success
    assert web.get("/v0/owner").json() == {"notes": []}


def test_migration_reoffers_an_unfinished_legacy_intro_once(profile):
    path, _ = profile
    first = desktop.client(profile)
    thread = first.post("/v0/meeting").json()["thread_id"]
    record.append_user(thread, "one", "Hello", surface="web", db_path=path)
    owner.collect(path, thread, "one", "Hello")
    ordinary = store.create_thread(db_path=path)
    record.append_user(
        ordinary, "two", "A normal question.", surface="web", db_path=path
    )
    owner.close(path)
    restarted = desktop.client(profile)
    status = restarted.get("/v0/profile").json()
    assert status["welcome"] and not status["onboarded"]
    assert restarted.put("/v0/profile", json={"name": "", "prepare": False}).is_success
    final = desktop.client(profile)
    assert final.get("/v0/profile").json() == {"name": "", "onboarded": True}
    assert webapp.user_messages(path, ordinary) == ["A normal question."]
    assert webapp.user_messages(path, thread) == ["Hello"]


def test_sensitive_details_and_declining_drop_drafts(web, profile):
    thread = begin(web)
    turn(web, thread, "Call me June.")
    turn(web, thread, "I have a therapy appointment on Wednesday.")
    guide = review(web, thread)["guide"]
    assert texts(guide["notes"]) == {"name": "June"}
    turn(web, thread, "Please stop taking notes.")
    assert review(web, thread)["guide"] == {"state": "declined"}
    assert finish(web, thread, guide["revision"], ["name"], "now").status_code == 409
    assert (
        web.post(f"/v0/meeting/{thread}/review", json={"mode": "now"}).status_code
        == 409
    )
    restarted = desktop.client(profile)
    assert restarted.get("/v0/profile").json() == {"name": "", "onboarded": True}
    assert restarted.get("/v0/owner").json() == {"notes": []}
    assert owner.declined(profile[0], thread)


def test_overnight_catchup_and_separate_approval(
    profile, start, names, ran, model_server
):
    path, now = profile
    with webapp.serving(path, desktop=True) as first:
        thread = begin(first)
        turn(first, thread, "Call me Vida.")
        turn(first, thread, "I study engineering. I collect paper maps.")
        turn(first, thread, "I usually work in the mornings.")
        turn(first, thread, "Skip the rest.")
        guide = review(first, thread)["guide"]
        assert texts(guide["notes"])["project"] == "I study engineering"
        response = finish(
            first, thread, guide["revision"], ["name", "project"], "overnight"
        )
        assert response.raise_for_status().json()["state"] == "queued"
        assert "suggestions" not in first.get("/v0/owner").json()
    now[0] += timedelta(days=1)

    def classify(request):
        labels = {"labels": ["interest"]}
        if request.json.get("tools"):
            return webapp.reply(tool_calls=[webapp.tool_call("choose_notes", labels)])
        return webapp.reply(json.dumps(labels))

    model_server.script(classify)
    with webapp.serving(path, desktop=True) as second:
        webapp.until(
            lambda: review(second, thread)["reflection"]["state"] == "ready",
            "a missed overnight review",
        )
        (call,) = [r for r in model_server.chats if r.purpose == "owner_notes"]
        assert call.lane == "background"
        assert json.loads(call.json["messages"][-1]["content"]) == [
            "I collect paper maps"
        ]
        assert texts(owner.context(path)) == {
            "name": "Vida",
            "project": "I study engineering",
        }
    new = desktop.client(profile)
    (draft,) = new.get("/v0/owner").json()["suggestions"]
    assert draft["text"] == "I collect paper maps"
    assert new.post(
        "/v0/owner/" + draft["id"],
        json={"action": "save", "revision": draft["revision"]},
    ).is_success
    assert "suggestions" not in new.get("/v0/owner").json()
    assert texts(owner.context(path))["interest"] == "I collect paper maps"


def test_live_turn_blocks_finish_then_allows_retry(web, model_server):
    thread = begin(web)
    turn(web, thread, "My name is Lucy.")
    answer = "Dawn reached the pier before the ferry did."
    paused = webapp.Stalled(after=webapp.reply(answer))
    model_server.script(paused)
    with ThreadPoolExecutor(max_workers=1) as pool:
        reply = pool.submit(
            turn, web, thread, "Can you suggest a first line for a postcard?"
        )
        try:
            assert paused.stalled.wait(5)
            guide = review(web, thread)["guide"]
            assert finish(web, thread, guide["revision"], ["name"]).status_code == 409
            assert web.get("/v0/owner").json() == {"notes": []}
        finally:
            paused.finish()
        assert reply.result(timeout=5) == answer
    assert finish(web, thread, guide["revision"], ["name"]).is_success


def test_corrected_name_not_reoffered_if_person_skips_saving_it(web):
    thread = begin(web)
    turn(web, thread, "Call me River.")
    turn(web, thread, "Actually call me Sam.")
    guide = review(web, thread)["guide"]
    assert texts(guide["notes"]) == {"name": "Sam"}
    assert finish(web, thread, guide["revision"], [], mode="now").is_success
    webapp.until(
        lambda: review(web, thread)["reflection"]["state"] == "ready",
        "additional note review",
    )
    assert web.get("/v0/owner").json() == {"notes": []}


def test_volunteered_fields_and_routine_do_not_overwrite_the_project(web):
    thread = begin(web)
    turn(web, thread, "Hi, I'm Jo and I build apps and I prefer short replies.")
    guide = review(web, thread)["guide"]
    assert guide["next"] == "routine"
    turn(web, thread, "I work from nine to five.")
    guide = review(web, thread)["guide"]
    assert guide["next"] is None
    assert texts(guide["notes"]) == {
        "name": "Jo",
        "project": "I build apps",
        "routine": "I work from nine to five",
        "preference": "I prefer short replies",
    }


def test_a_pause_stays_a_pause_and_a_correction_can_remove_a_name(web, model_server):
    thread = begin(web)
    turn(web, thread, "Please call me Alex.")
    assert "call you" in turn(web, thread, "That’s not my name.")
    assert not review(web, thread)["guide"]["notes"]
    turn(web, thread, "My name is Hope.")
    model_server.script(webapp.reply("A break could help."), webapp.reply("I see."))
    turn(web, thread, "What can I do about a tiring day?")
    turn(web, thread, "I work on weekends.")
    guide = review(web, thread)["guide"]
    assert not guide["waiting"]
    assert texts(guide["notes"]) == {"name": "Hope"}


def test_guided_chat_keeps_explicit_tomorrow_requests_separate(web):
    thread = begin(web)
    turn(web, thread, "Call me Jo.")
    text = turn(web, thread, "Let's edit the film tomorrow.")
    assert "Review" in text
    latest = review(web, thread)
    assert [n["kind"] for n in latest["notes"]] == ["tomorrow"]
    assert texts(latest["guide"]["notes"]) == {"name": "Jo"}


def test_preferred_name_wins_in_a_single_natural_introduction(web):
    thread = begin(web)
    assert "Nice to meet you, Jo." in turn(
        web, thread, "Hi, I'm Joanna, but you can call me Jo. I study art."
    )
    guide = review(web, thread)["guide"]
    assert texts(guide["notes"]) == {"name": "Jo", "project": "I study art"}
    assert guide["next"] == "routine"
