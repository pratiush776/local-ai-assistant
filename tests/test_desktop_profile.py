"""The personal Mac profile: there from the first start, with an empty name."""

import pytest
import test_today_api as planner
from fastapi.testclient import TestClient

from assistant.api import app, private_chat

profile = planner.profile
PROFILE = "/v0/profile"
PREP = "/v0/preparation"
FRESH = {"name": "", "meeting": {"state": "new", "thread_id": None}}


def client(profile, *, desktop=True, **kw):
    # Omit the lifespan to keep background work, accounts and inference out of setup.
    api = app.create_app(db_path=profile[0], desktop=desktop, **kw)
    return TestClient(api, base_url=planner.HOST)


def test_clean_start_blank_name_restart_and_rename(profile):
    web = client(profile)
    result = web.get(PROFILE)
    assert result.headers["cache-control"] == "no-store" and result.json() == FRESH
    assert web.get(PREP).json()["state"] == "off"
    result = web.put(PROFILE, json={"name": " "})
    assert result.headers["cache-control"] == "no-store" and result.json() == FRESH
    restarted = client(profile)
    assert restarted.get(PROFILE).json() == result.json()
    assert restarted.get(PREP).json()["state"] == "off"
    morning = planner.overview(restarted)
    assert morning["live"] and not morning["name"]
    assert morning["items"] == morning["ideas"] == morning["findings"] == []
    assert restarted.get("/v0/threads").json()["threads"] == []
    restarted.put(PROFILE, json={"name": "  Zoë  "}).raise_for_status()
    assert planner.overview(restarted)["name"] == "Zoë"
    assert client(profile).get(PROFILE).json() == {**FRESH, "name": "Zoë"}
    restarted.put(PROFILE, json={"name": ""}).raise_for_status()
    assert restarted.get(PROFILE).json() == result.json()


@pytest.mark.parametrize(
    "bad",
    [
        {"name": "x" * 41},
        {"name": "A\nB"},
        {"name": "<b>"},
        {"name": "a\u202eb"},
        {"prepare": False},
        {"knowledge": True},
        {"topics": ["news"]},
    ],
)
def test_invalid_input_changes_nothing(profile, bad):
    web = client(profile)
    assert web.put(PROFILE, json={"name": "Jo", **bad}).status_code == 422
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
def test_other_launchers_have_no_profile(profile, mode):
    web = client(profile, **mode)
    assert web.get(PROFILE).status_code == 404
    assert web.put(PROFILE, json={"name": "Jo"}).status_code == 404


def test_no_cross_site_or_private_session_access(profile):
    web = client(profile)
    token = web.post("/v0/private").raise_for_status().json()["token"]
    headers = {private_chat.HEADER: token}
    for h in ({"origin": "https://unrelated.example"}, headers):
        assert web.get(PROFILE, headers=h).status_code == 403
        assert web.put(PROFILE, headers=h, json={"name": "Jo"}).status_code == 403
    web.delete("/v0/private", headers=headers).raise_for_status()
    assert web.get(PROFILE).json() == FRESH


def test_only_the_personal_app_marks_its_page(profile, tmp_path):
    root = tmp_path / "web"
    root.mkdir()
    (root / "index.html").write_text('<html lang="en"></html>')
    native = client(profile, web_dist=root)
    for path in ("/today", "/c/other", "/"):
        page = native.get(path)
        assert "data-splash-personal" in page.text
        assert page.headers["cache-control"] == "no-store"
    plain = client(profile, desktop=False, web_dist=root)
    assert "data-splash-personal" not in plain.get("/today").text
