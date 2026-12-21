"""Real desktop approval and re-review boundaries with deterministic inference."""

from datetime import timedelta

import pytest
import test_first_run as intro
from test_guided_intro import review, turn

from assistant.agent import getting_started
from assistant.owner import extract, portrait, reflection
from assistant.today import daily

launch, profile, start, names, ran = (
    intro.launch,
    intro.profile,
    intro.start,
    intro.names,
    intro.ran,
)


def draft(client):
    thread = intro.current(client)
    for text in [
        "Call me Quinn.",
        "I enjoy making pottery, and I'm looking for a teaching job.",
        "I usually work on weekends.",
        "I don't know. I'd like to talk through decisions in depth.",
    ]:
        turn(client, thread, text)
    guide = review(client, thread)["guide"]
    assert guide["synthesis"] and guide["next"] is None
    rev = guide["revision"]
    data = (
        client.post(f"/v0/meeting/{thread}/portrait", json={"revision": rev})
        .raise_for_status()
        .json()
    )
    return thread, rev, data


def pick(data, skip=(), *, link=True):
    return {
        "token": data["token"],
        "ideas": [
            {"id": n["id"], "text": n["text"]}
            for n in data["ideas"]
            if n["kind"] not in skip
        ],
        "spaces": [{"id": s["id"], "name": s["name"]} for s in data["spaces"] if link],
    }


def finish(client, thread, rev, selection, mode="skip"):
    return client.post(
        f"/v0/meeting/{thread}/finish",
        json={"revision": rev, "mode": mode, "selected": [], "portrait": selection},
    )


@pytest.fixture(autouse=True)
def inference(monkeypatch):
    calls = []

    def infer(items, *, background):
        calls.append((items, background))
        results = []
        for item in items:
            words = item["text"].lower()
            for key, kind, text, area in [
                ("pottery", "interest", "I enjoy pottery.", "Pottery"),
                ("teaching", "project", "I'm pursuing a teaching job.", "Teaching"),
                ("depth", "preference", "I prefer discussing decisions in depth.", ""),
                ("weekend", "routine", "I usually work weekends.", ""),
            ]:
                if key in words:
                    results.append(
                        {
                            "kind": kind,
                            "text": text,
                            "evidence": [item["id"]],
                            "space": area,
                        }
                    )
        return results

    monkeypatch.setattr(getting_started, "_tailor", lambda *_: None)
    monkeypatch.setattr(portrait, "_infer", infer)
    return calls


def test_only_approved_details_survive_restart(launch, inference):
    with launch() as c:
        t, rev, data = draft(c)
        assert {n["kind"] for n in data["ideas"]} == {
            "name",
            "interest",
            "project",
            "routine",
            "preference",
        }, data
        assert all(n["evidence"] for n in data["ideas"])
        assert "don't know" not in str(data)
        assert [s["name"] for s in data["spaces"]] == ["Teaching"]
        chosen = pick(data, ["interest"])
        assert finish(c, t, rev, {**chosen, "token": "fake"}).status_code == 409
        assert finish(c, t, rev, {**chosen, "ideas": []}).status_code == 422
        assert finish(c, t, rev, chosen).is_success
        assert c.get("/v0/profile").json()["name"] == "Quinn"
    with launch() as c:
        notes = c.get("/v0/owner").json()["notes"]
        assert len(notes) == 4
        goal = next(n for n in notes if n["kind"] == "project")
        assert len(goal["spaces"]) == 1 and "teaching" in str(goal["evidence"])
        plan = c.post("/v0/owner/rebuild", json={}).raise_for_status().json()
        assert not plan["spaces"]
        assert "pottery" not in str(inference[-1])
        assert notes == c.get("/v0/owner").json()["notes"]
        assert c.post(
            "/v0/owner/" + goal["id"],
            json={"action": "forget", "revision": goal["revision"]},
        ).is_success
        assert c.post("/v0/owner/rebuild/apply", json=pick(plan)).status_code == 409
        plan = c.post("/v0/owner/rebuild", json={}).json()
        assert "teaching" not in str(inference[-1])
        assert c.post("/v0/owner/rebuild/apply", json=pick(plan)).is_success
        assert c.post("/v0/owner/rebuild/apply", json=pick(plan)).status_code == 409
        assert c.delete("/v0/threads/" + t).is_success
        assert not any(n.get("evidence") for n in c.get("/v0/owner").json()["notes"])


@pytest.mark.parametrize("mode", ["overnight", "now"])
def test_reconciliation_only_proposes_new_evidence(
    launch, profile, monkeypatch, mode, inference
):
    original = portrait._infer

    def partial(items, *, background):
        return [
            r
            for r in original(items, background=background)
            if background or r["kind"] != "routine"
        ]

    monkeypatch.setattr(portrait, "_infer", partial)
    monkeypatch.setattr(reflection.control, "jobs_enabled", lambda: False)
    with launch() as c:
        t, rev, data = draft(c)
        assert finish(c, t, rev, pick(data, ["interest"], link=False), mode).is_success
        assert not c.get("/v0/owner").json().get("suggestions")
        worker = reflection.Worker(profile[0])
        monkeypatch.setattr(reflection.control, "jobs_enabled", lambda: True)
        when = reflection._now()
        monkeypatch.setattr(reflection, "_now", lambda: when + timedelta(days=1))
        worker.run()
        worker.run()
        assert reflection.status(profile[0], t)["state"] == "ready"
        result = c.get("/v0/owner").json()
        assert len(result["notes"]) == 3 and not any(
            n["spaces"] for n in result["notes"]
        )
        assert "pottery" not in str(inference[-1])
        (item,) = result["suggestions"]
        assert item["text"] == "I usually work weekends."
        route = "/v0/owner/" + item["id"]
        action = "save" if mode == "now" else "dismiss"
        assert c.post(route, json={"action": action, "revision": 1}).is_success
        assert c.post(route, json={"action": action, "revision": 1}).status_code == 409
        worker.choose(t, "skip")
        worker.choose(t, "overnight")
        monkeypatch.setattr(reflection, "_now", lambda: when + timedelta(days=3))
        worker.run()
        result = c.get("/v0/owner").json()
        assert not result.get("suggestions")
        assert len(result["notes"]) == 3 + (action == "save")
        with daily.connect(profile[0]) as db:
            assert not db.execute("SELECT 1 FROM portrait_pending").fetchall()


def test_failure_and_fabricated_evidence(launch, monkeypatch):
    def failure(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(portrait, "_infer", failure)
    with launch() as client:
        t, rev, data = draft(client)
        assert data["limited"] and [n["kind"] for n in data["ideas"]] == ["name"]
        assert finish(client, t, rev, pick(data)).is_success

        def unsafe(*args, **kwargs):
            return [
                {"kind": "project", "text": text, "evidence": refs, "space": "None"}
                for text, refs in [
                    ("I have 7 teaching jobs.", [2]),
                    ("I pilot a helicopter.", [1]),
                    ("I don't know.", [3]),
                    ("I enjoy pottery.", [1000]),
                ]
            ]

        monkeypatch.setattr(portrait, "_infer", unsafe)
        plan = client.post("/v0/owner/rebuild", json={}).json()
        assert plan["limited"] and not plan["ideas"] and not plan["spaces"]


@pytest.mark.parametrize(
    "text",
    [
        "Um, well, I don’t know…",
        "I don't know.",
        "I don’t know, I guess.",
        "Probably... yeah.",
        "No idea!",
    ],
)
def test_hesitations(text):
    assert extract.empty_thought(text)
    assert not list(portrait._fragments(0, text))
    assert not extract.empty_thought("I'm unsure whether to change careers")


def test_non_answers_and_uncertain_facts():
    for text in [
        "I'd rather not say",
        "Next",
        "Anytime",
        "Please pass",
        "Good morning",
    ]:
        assert not portrait.valid(text)
        assert not list(portrait._fragments(0, text))
    source = portrait.Source("I want to learn violin", "project")
    assert not portrait.supported("I am a professional violin teacher.", [source])
    assert not portrait.supported(
        "I play violin.", [source, portrait.Source("I like math", "interest")]
    )
    s = portrait.Source("I am undecided about studying languages", "interest")
    assert not portrait.supported("I study languages.", [s])
    assert portrait.supported("I am undecided about studying languages.", [s])
    assert list(
        portrait._fragments(0, "I normally send applications on Saturday mornings.")
    )
    assert not list(portrait._fragments(0, "I sent applications on Saturday."))


def test_rebuild_respects_processed_repeated_and_sensitive_answers(launch, profile):
    with launch() as c:
        t = intro.current(c)
        for line in [
            "Call me Taylor.",
            "I like pottery. I am seeking a teaching job.",
            "I like pottery.",
            "I usually work on weekends.",
            "I prefer explanations in depth.",
            "My password is purple.foxglove",
        ]:
            turn(c, t, line)
        rev = review(c, t)["guide"]["revision"]
        with daily.connect(profile[0], write=True) as db:
            rows = db.execute(
                """SELECT id,turn_id FROM thread_entries WHERE thread_id=? AND kind='user' ORDER BY id""",
                (t,),
            ).fetchall()
            db.execute(
                "CREATE TABLE IF NOT EXISTS owner_processed(thread_id TEXT,turn_id TEXT,PRIMARY KEY(thread_id,turn_id))"
            )
            db.execute(
                "INSERT INTO owner_processed VALUES(?,?)", (t, rows[4]["turn_id"])
            )
            reflection.exclude(db, t, rows[2]["id"], 0, len("I like pottery."))
            ctx = portrait.context(db, t, rev)
            assert "foxglove" not in str(ctx.sources) and "depth" not in str(
                ctx.sources
            )
            assert "pottery" not in str(ctx.sources)
            assert "teaching job" in str(ctx.sources)


def test_overlap_and_legacy_rebuild(launch, profile):
    from assistant.owner import reconcile

    shared = portrait.Source("I enjoy hiking and kayaking", "interest", 1, 0, "turn")
    combined = reconcile._independent(
        [
            ("interest", "I enjoy hiking.", [shared], ""),
            ("interest", "I enjoy kayaking.", [shared], ""),
        ]
    )
    assert (
        len(combined) == 1
        and "hiking" in combined[0][1]
        and "kayaking" in combined[0][1]
    )
    with launch() as c:
        t, rev, _ = draft(c)
        assert c.post(
            f"/v0/meeting/{t}/finish",
            json={
                "revision": rev,
                "selected": ["name", "project", "routine", "preference"],
                "mode": "skip",
            },
        ).is_success
        before = c.get("/v0/owner").json()["notes"]
        plan = c.post("/v0/owner/rebuild", json={}).raise_for_status().json()
        assert "teaching" in str(plan) and "pottery" in str(plan)
        project = next(n for n in plan["ideas"] if n["kind"] == "project")
        assert project.get("previous")
        first = next(n for n in before if n["kind"] == "project")
        assert c.get("/v0/owner").json()["notes"] == before
        assert c.post("/v0/owner/rebuild/apply", json=pick(plan)).is_success
        after = c.get("/v0/owner").json()["notes"]
        second = next(n for n in after if n["kind"] == "project")
        assert (
            second["id"] == first["id"]
            and second["memory_id"] == first["memory_id"]
            and second["spaces"]
        )
        assert len(after) == 5 and len({n["text"] for n in after}) == 5
