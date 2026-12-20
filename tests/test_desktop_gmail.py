"""The Mac's first Gmail sign-in against loopback OAuth and in-memory Keychain."""

import asyncio
import importlib
import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import test_api_app as web
import test_mcp_signin as oauth

from assistant.mcp import keychain, settings, signin
from assistant.tools import registry

start = web.start
db = web.db
service = oauth.service
browser = oauth.browser
SIGN_IN = "/v0/connections/gmail/signin"
CLIENT = "123-splash.apps.googleusercontent.com"
SCOPE = "https://www.googleapis.com/auth/gmail.modify"


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    path = tmp_path / "connections.json"
    monkeypatch.setattr(settings, "CONNECTIONS_PATH", path)
    return path


def test_personal_mail_setup_is_explicit_and_never_overwrites_settings(
    fresh, db, start, model_server, door_of_its_own, memory_keychain
):
    body = {"client_id": CLIENT, "client_secret": "example"}
    with web.serving(db, desktop=False) as client:
        assert client.post(SIGN_IN, json=body).status_code == 404
        assert not fresh.exists()
    with web.serving(db, desktop=True) as client:
        assert client.post(SIGN_IN).status_code == 400
        invalid = {**body, "client_id": "not-a-google-client"}
        assert client.post(SIGN_IN, json=invalid).status_code == 400
        assert client.post(SIGN_IN, json={**body, "url": "x"}).status_code == 400
        assert not fresh.exists()
        assert not memory_keychain.items
        fresh.write_text('{"servers":{}}')
        assert client.post(SIGN_IN, json=body).status_code == 404
        with pytest.raises(FileExistsError):
            settings.install_personal_gmail()
        assert fresh.read_text() == '{"servers":{}}'


def test_desktop_sign_in_opens_browser_checks_callback_and_registers_mail_tools(
    db,
    fresh,
    start,
    model_server,
    door_of_its_own,
    memory_keychain,
    monkeypatch,
    service,
    browser,
):
    assert settings.GMAIL_URL == "https://gmailmcp.googleapis.com/mcp/v1"
    monkeypatch.setattr(settings, "GMAIL_URL", f"{service.url}/mcp")
    service.client_id = CLIENT
    service.advertised_scopes = [SCOPE]
    with web.serving(db, desktop=True) as client:

        def rows():
            return client.get("/v0/connections").json()["connections"]

        assert rows() == []
        assert registry.get("find_emails") is None
        body = {"client_id": CLIENT, "client_secret": service.client_secret}
        reply = client.post(SIGN_IN, json=body)
        assert reply.status_code == 202
        assert service.client_secret not in reply.text
        assert registry.get("find_emails") is not None
        assert json.loads(fresh.read_text()) == {
            "servers": {
                "gmail": {
                    "url": settings.GMAIL_URL,
                    "definition": "gmail",
                    "sign_in": {"scopes": [SCOPE]},
                }
            }
        }
        web.until(lambda: rows()[0]["state"] != "signing_in", "Google callback")
        assert rows()[0]["state"] == "connected", rows()
        assert service.client_secret not in str(rows())
        assert keychain.read("gmail").tokens.access_token in service.access_tokens
        query = parse_qs(urlsplit(browser.opened[0]).query)
        callback = urlsplit(query["redirect_uri"][0])
        assert callback.hostname == "127.0.0.1" and callback.port
        assert callback.path == "/"
        assert query["scope"] == [SCOPE]
        assert query["code_challenge_method"] == ["S256"]
        assert query["state"]
        assert client.post("/v0/connections/gmail/signout").status_code == 200
        assert rows()[0]["state"] == "signed_out"
        assert keychain.read("gmail").tokens is None
        assert client.post(SIGN_IN).status_code == 202
        web.until(lambda: rows()[0]["state"] == "connected", "repeat sign-in")
        assert len(browser.opened) == 2


def test_keychain_is_scoped_to_new_profiles_only(fresh, monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "macos"))
    monkeypatch.chdir(tmp_path)
    host = importlib.import_module("personal")
    original = keychain.SERVICE
    monkeypatch.setattr(keychain, "SERVICE", original)
    Path("data").mkdir()
    fresh.write_text('{"servers":{}}')
    host.profile_keychain()
    assert keychain.SERVICE == original  # legacy installations retain their accounts
    fresh.unlink()
    host.profile_keychain()
    first = keychain.SERVICE
    assert first != original
    settings.install_personal_gmail()
    host.profile_keychain()
    assert keychain.SERVICE == first
    Path("data/.connections-profile").unlink()
    fresh.unlink()
    host.profile_keychain()
    assert first != keychain.SERVICE != original


def test_reuse_client_requires_new_consent_and_never_imports_tokens(
    db,
    fresh,
    start,
    model_server,
    door_of_its_own,
    memory_keychain,
    monkeypatch,
    service,
    browser,
):
    monkeypatch.setattr(settings, "GMAIL_URL", f"{service.url}/mcp")
    service.client_id = CLIENT
    client = signin.registered(service.client_id, service.client_secret)
    prior = keychain.SignIn(client, web.TOKENS)
    keychain.write("gmail", prior)
    monkeypatch.setattr(keychain, "SERVICE", "test-personal")
    browser.away = True
    with web.serving(db, desktop=True) as app:
        assert app.get("/v0/connections").json()["connections"] == []
        assert keychain.read("gmail") is None
        assert not browser.opened
        reply = app.post(SIGN_IN)
        assert reply.status_code == 202
        assert service.client_secret not in reply.text
        assert web.TOKENS.access_token not in reply.text
        web.until(lambda: browser.opened, "re-consent")
        assert keychain.read("gmail") == keychain.SignIn(client)
        assert app.post(SIGN_IN + "/cancel").status_code == 200
    monkeypatch.setattr(keychain, "SERVICE", keychain.DEFAULT_SERVICE)
    assert keychain.read("gmail") == prior


def test_google_consent_asks_for_renewal_without_changing_the_challenge(browser):
    browser.away = True
    callback = signin._Callback(printed=False)
    try:
        asyncio.run(
            callback.open(
                "https://accounts.google.com/o/oauth2/v2/auth?state=sample&code_challenge=a%2Bb"
            )
        )
        assert parse_qs(urlsplit(browser.opened[0]).query) == {
            "state": ["sample"],
            "code_challenge": ["a+b"],
            "access_type": ["offline"],
            "prompt": ["consent"],
        }
    finally:
        callback.close()
