"""The actual personal launcher locks every path until one explicit finish."""

from contextlib import contextmanager

import pytest
import test_api_app as webapp
import test_desktop_profile as desktop
from test_guided_intro import finish, review, texts, turn

from assistant.agent import getting_started
from assistant.conversations import store
from assistant.models import local

profile = desktop.profile
start = webapp.start
names = webapp.names
ran = webapp.ran


@pytest.fixture
def launch(profile, start, names, ran):
    @contextmanager
    def open_desktop():
        with webapp.serving(
            profile[0], desktop=True, require_onboarding=True
        ) as client:
            yield client

    return open_desktop


def current(client):
    state = client.get("/v0/profile").raise_for_status().json()
    assert not state["onboarded"]
    assert state["setup"]
    return state["setup"]


def test_dedicated_flow_survives_restarts_and_deletion(launch, monkeypatch):
    prompts = []

    def follow(focus, step, spoken):
        prompts.append((focus, step, spoken))
        return "When do you get to practice?"

    monkeypatch.setattr(getting_started, "_tailor", follow)
    with launch() as client:
        thread = current(client)
        for method, path in [
            ("POST", "threads"),
            ("GET", "threads"),
            ("GET", "threads/other"),
            ("POST", "meeting"),
            ("GET", "day"),
            ("GET", "owner"),
            ("POST", "private"),
            ("PUT", "profile"),
            ("DELETE", "threads/" + thread),
            ("GET", "apps"),
        ]:
            assert client.request(method, "/v0/" + path).status_code == 409
        assert "call you" in turn(client, thread, "Hey, how is it going?")
        assert "call you" in turn(client, thread, "Open a new chat")
        assert "call you" in turn(client, thread, "What's on my calendar today?")
        assert "call you" in turn(client, thread, "Finish setup")
        assert "Sam" in turn(client, thread, "I'm Sam.")
        draft = review(client, thread)["guide"]
        assert draft["next"] == "project"
        assert finish(client, thread, draft["revision"], ["name"]).status_code == 409
    with launch() as client:
        assert thread == current(client)
        assert "When do you get to practice" in turn(
            client, thread, "I study jazz piano."
        )
        assert prompts == [("I study jazz piano", "routine", False)]
        assert "kind of answer" in turn(client, thread, "Skip")
        turn(client, thread, "Short answers with examples.")
        draft = review(client, thread)["guide"]
        assert draft["next"] is None
        assert texts(draft["notes"])["name"] == "Sam"
        assert finish(client, thread, draft["revision"], ["name", "project"]).is_success
        assert client.get("/v0/profile").json() == {"name": "Sam", "onboarded": True}
        assert client.post("/v0/threads").is_success
        assert client.delete("/v0/threads/" + thread).is_success
        client.put("/v0/profile", json={"name": ""}).raise_for_status()
    with launch() as client:
        assert client.get("/v0/profile").json() == {"name": "", "onboarded": True}
        assert client.post("/v0/threads").is_success


def test_setup_switches_between_spoken_and_typed_turns(launch, monkeypatch):
    prompts = []
    questions = [
        "When do you practice piano?",
        "What kind of help would you prefer?",
    ]

    def follow(_model, messages, _schema, validate, **options):
        prompts.append(messages[0]["content"])
        return validate({"question": questions[len(prompts) - 1]})

    monkeypatch.setattr(local, "structured_output", follow)
    with launch() as client:
        thread = current(client)
        turn(client, thread, "I'm Sam.")
        for index, (text, microphone) in enumerate(
            [
                ("I study jazz piano.", True),
                ("I usually work in the evenings.", False),
            ]
        ):
            response = client.post(
                f"/v0/threads/{thread}/messages",
                json={
                    "text": text,
                    "client_id": f"setup-{index}",
                    "voice_input": microphone,
                    "speak": not microphone,
                },
            ).raise_for_status()
            assert questions[index] in webapp.glued(list(webapp.parse(response)))
        assert len(prompts) == 2
        assert "spoken turn" in prompts[0] and "typed turn" not in prompts[0]
        assert "typed turn" in prompts[1] and "spoken turn" not in prompts[1]
        assert review(client, thread)["guide"]["next"] == "preference"

    with launch() as client:
        assert current(client) == thread
        turns = webapp.read_thread(client, thread)["turns"]
        assert [turn["voice_input"] for turn in turns[-2:]] == [True, False]


def test_stalled_first_visit_is_preserved_without_bringing_its_chat_back(
    launch, profile
):
    path = profile[0]
    old = store.create_thread(db_path=path, meeting=True, guided=True)
    with store.connect(path) as db:
        db.execute("UPDATE intro_guide SET waiting=0")
    with launch() as client:
        thread = current(client)
        assert thread != old
        assert client.get("/v0/threads/" + old).status_code == 409
        assert not review(client, thread)["guide"]["notes"]
        assert "starting point" in turn(
            client,
            thread,
            "Call me Jo. I study art. I work in the evenings. Keep replies short.",
        )
        draft = review(client, thread)["guide"]
        assert not draft["next"] and draft["revision"]
        assert finish(client, thread, draft["revision"], ["name"]).is_success
        assert client.get("/v0/threads/" + old).is_success
    with launch() as client:
        assert client.get("/v0/profile").json() == {"name": "Jo", "onboarded": True}


def test_no_profile_notes_is_explicit_and_only_finishes_once(launch):
    with launch() as client:
        thread = current(client)
        turn(client, thread, "Don't take notes.")
        assert review(client, thread)["guide"]["state"] == "declined"
        assert thread == current(client)
        assert finish(client, thread, 0, [], mode="now").status_code == 409
        assert finish(client, thread, 0, []).is_success
    with launch() as client:
        assert client.get("/v0/profile").json() == {"name": "", "onboarded": True}
        assert client.get("/v0/owner").json()["notes"] == []


def test_named_profile_bootstraps_once(launch, profile):
    client = desktop.client(profile)
    client.put(
        "/v0/profile", json={"name": "Robin", "prepare": False}
    ).raise_for_status()
    with launch() as client:
        assert client.get("/v0/profile").json() == {"name": "Robin", "onboarded": True}
        assert not client.get("/v0/threads").json()["threads"]


def test_only_the_personal_build_marks_its_web_entry(profile, tmp_path):
    root = tmp_path / "web"
    root.mkdir()
    (root / "index.html").write_text('<html lang="en"></html>')
    native = desktop.client(profile, web_dist=root, require_onboarding=True)
    for path in ("/today", "/c/other", "/"):
        assert "data-splash-personal" in native.get(path).text
    plain = desktop.client(profile, desktop=False, web_dist=root)
    assert "data-splash-personal" not in plain.get("/today").text


def test_partial_legacy_setup_resumes_only_its_own_question(profile, launch):
    with webapp.serving(profile[0], desktop=True) as old:
        thread = store.create_thread(db_path=profile[0], meeting=True, guided=True)
        turn(old, thread, "My name is Alex.")
    with store.connect(profile[0]) as db:
        db.execute("UPDATE intro_guide SET waiting=0")
    with launch() as client:
        assert current(client) == thread
        guide = review(client, thread)["guide"]
        assert guide["next"] == "project" and "taking up" in guide["prompt"]
        assert texts(guide["notes"]) == {"name": "Alex"}
        assert "taking up" in turn(client, thread, "What’s my name?")
        for _ in range(3):
            turn(client, thread, "Skip")
        turn(client, thread, "Actually, I prefer short replies.")
        guide = review(client, thread)["guide"]
        assert guide["next"] is None
        assert "short replies" in texts(guide["notes"])["preference"]


def test_completed_profile_with_optional_draft_is_not_locked(profile, launch):
    with webapp.serving(profile[0], desktop=True) as old:
        first = store.create_thread(db_path=profile[0], meeting=True, guided=True)
        getting_started.finish(profile[0], first)
        later = store.create_thread(db_path=profile[0], meeting=True, guided=True)
        turn(old, later, "Call me Alex")
    with launch() as client:
        assert client.get("/v0/profile").json() == {"name": "", "onboarded": True}
        assert review(client, later)["guide"]["next"] == "project"
        assert client.post("/v0/threads").is_success


def test_only_confirmed_answers_are_kept_after_model_failure(launch, monkeypatch):
    def unavailable(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(local, "structured_output", unavailable)
    with launch() as client:
        thread = current(client)
        turn(client, thread, "Call me Lee.")
        reply = turn(client, thread, "I study biology.")
        assert (
            "quiet time" in reply and reply == review(client, thread)["guide"]["prompt"]
        )
        turn(client, thread, "Skip.")
        turn(client, thread, "Skip.")
        guide = review(client, thread)["guide"]
        assert finish(client, thread, guide["revision"], []).is_success
    with launch() as client:
        assert client.get("/v0/profile").json()["onboarded"]
        assert client.get("/v0/owner").json()["notes"] == []
