"""The personal Mac profile starts empty and persists consent separately from a name."""

import sqlite3

import pytest
import test_today_api as planner
from fastapi.testclient import TestClient

from assistant.api import app, private_chat
from assistant.today import daily

profile = planner.profile
PROFILE = "/v0/profile"
PREP = "/v0/preparation"
FRESH = {"name": "", "onboarded": False}


def client(profile, *, desktop=True, **kw):
    # Omit the lifespan to keep background work, accounts and inference out of setup.
    api = app.create_app(db_path=profile[0], desktop=desktop, **kw)
    return TestClient(api, base_url=planner.HOST)


def test_clean_start_blank_name_restart_and_rename(profile):
    web = client(profile)
    result = web.get(PROFILE)
    assert result.headers["cache-control"] == "no-store" and result.json() == FRESH
    assert web.get(PREP).json()["state"] == "off"
    assert web.put(PROFILE, json={"name": "Rename"}).status_code == 409
    result = web.put(PROFILE, json={"name": " ", "prepare": False})
    assert result.headers["cache-control"] == "no-store"
    assert result.json() == {"name": "", "onboarded": True}
    restarted = client(profile)
    assert restarted.get(PROFILE).json() == result.json()
    assert restarted.get(PREP).json()["state"] == "off"
    morning = planner.overview(restarted)
    assert morning["live"] and not morning["name"]
    assert morning["items"] == morning["ideas"] == morning["findings"] == []
    assert restarted.get("/v0/threads").json()["threads"] == []
    restarted.put(PROFILE, json={"name": "  Zoë  "}).raise_for_status()
    assert planner.overview(restarted)["name"] == "Zoë"
    assert client(profile).get(PROFILE).json() == {"name": "Zoë", "onboarded": True}
    restarted.put(PROFILE, json={"name": ""}).raise_for_status()
    assert restarted.get(PROFILE).json() == result.json()


def test_local_only_consent_and_replayed_setup_cannot_restore_it(profile):
    web = client(profile)
    initial = {"name": "Jo", "prepare": True}
    web.put(PROFILE, json=initial).raise_for_status()
    status = client(profile).get(PREP).json()
    assert status["enabled"] and not status["knowledge"] and not status["topics"]
    changed = web.put(PREP, json={"enabled": False, "hour": 8}).raise_for_status()
    updated = web.put(PROFILE, json={"name": "Jay"}).raise_for_status()
    assert web.put(PROFILE, json=initial).json() == updated.json()
    assert planner.overview(web)["name"] == "Jay"
    assert web.get(PREP).json() == changed.json()


def test_consent_write_and_profile_marker_roll_back_together(profile, monkeypatch):
    web = client(profile)
    with monkeypatch.context() as patch:

        def fail(db, prefs):
            raise sqlite3.OperationalError("storage unavailable")

        patch.setattr(daily, "configure", fail)
        assert web.put(PROFILE, json={"name": "", "prepare": True}).status_code == 503
    assert web.get(PROFILE).json() == FRESH
    assert web.get(PREP).json()["state"] == "off"
    web.put(PROFILE, json={"name": "", "prepare": True}).raise_for_status()
    assert web.get(PREP).json()["enabled"]


@pytest.mark.parametrize(
    "bad",
    [
        {"name": "x" * 41},
        {"name": "A\nB"},
        {"name": "<b>"},
        {"name": "a\u202eb"},
        {"prepare": "yes"},
        {"prepare": None},
        {"knowledge": True},
        {"topics": ["news"]},
    ],
)
def test_invalid_input_never_completes_setup(profile, bad):
    web = client(profile)
    payload = {"name": "", "prepare": True, **bad}
    assert web.put(PROFILE, json=payload).status_code == 422
    assert web.get(PROFILE).json() == FRESH
    assert web.get(PREP).json()["state"] == "off"


@pytest.mark.parametrize(
    "mode",
    [
        {"desktop": False},
        {"morning_demo": True},
        {"morning_demo": True, "product_demo": True},
    ],
)
def test_other_launchers_have_no_setup_routes(profile, mode):
    web = client(profile, **mode)
    assert web.get(PROFILE).status_code == 404
    assert web.put(PROFILE, json={"name": "", "prepare": True}).status_code == 404


def test_no_cross_site_or_private_session_access(profile):
    web = client(profile)
    token = web.post("/v0/private").raise_for_status().json()["token"]
    headers = {private_chat.HEADER: token}
    for h in ({"origin": "https://unrelated.example"}, headers):
        assert web.get(PROFILE, headers=h).status_code == 403
        assert (
            web.put(PROFILE, headers=h, json={"name": "", "prepare": True}).status_code
            == 403
        )
    web.delete("/v0/private", headers=headers).raise_for_status()
    assert web.get(PROFILE).json() == FRESH
