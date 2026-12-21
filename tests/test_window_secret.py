"""The per-launch secret in front of the app (`window.WindowOnly`), as the browser start
serves it (`api.__main__.guarded`): a request without the secret's cookie is refused,
the one way in hands the browser the cookie, and `ASSISTANT_API_OPEN=1` serves the app
without it. Through Starlette's test client at the address the page is served at, so
`LocalOnly` lets every request here through. No server is started, no browser opened."""

import secrets

import pytest
import test_api_app as web
from starlette.testclient import TestClient

from assistant.api import __main__ as served
from assistant.api import app as api
from assistant.api.window import COOKIE, WindowOnly

start, names, ran, db = web.start, web.names, web.ran, web.db
TOKEN = secrets.token_urlsafe(32)


@pytest.fixture
def app(db, start, model_server, names, ran, monkeypatch):
    monkeypatch.delenv(served.OPEN_ENV, raising=False)
    return api.create_app(db_path=db, web_dist=db.parent / "no-dist")


def client(asgi):
    return TestClient(asgi, base_url=web.HERE, follow_redirects=False)


def test_without_the_cookie_every_request_is_refused(app):
    with client(served.guarded(app, TOKEN)) as c:
        assert c.get("/v0/status").status_code == 403
        assert c.get("/").status_code == 403
        assert c.get("/today").status_code == 403
        c.cookies.set(COOKIE, "not-the-secret")
        assert c.get("/v0/status").status_code == 403


@pytest.mark.parametrize("given", ["wrong", "", TOKEN[:-1], TOKEN + "x"])
def test_the_way_in_with_another_key_is_refused_and_sets_nothing(app, given):
    with client(served.guarded(app, TOKEN)) as c:
        opened = c.get("/open", params={"k": given})
        assert opened.status_code == 403
        assert "set-cookie" not in opened.headers
        assert c.get("/open").status_code == 403  # no key at all
        assert c.get("/v0/status").status_code == 403


def test_the_way_in_hands_the_browser_the_cookie(app):
    with client(served.guarded(app, TOKEN)) as c:
        opened = c.get("/open", params={"k": TOKEN})
        assert opened.status_code == 303
        assert opened.headers["location"] == "/today"
        assert opened.headers["set-cookie"] == (
            f"{COOKIE}={TOKEN}; Path=/; HttpOnly; SameSite=Strict"
        )
        assert c.get("/v0/status").status_code == 200


def test_the_way_in_takes_a_get_only(app):
    with client(served.guarded(app, TOKEN)) as c:
        posted = c.post(f"/open?k={TOKEN}")
        assert posted.status_code == 403 and "set-cookie" not in posted.headers


def test_with_the_cookie_the_app_answers(app):
    with client(served.guarded(app, TOKEN)) as c:
        c.cookies.set(COOKIE, TOKEN)
        assert c.get("/v0/status").status_code == 200


def test_the_mac_apps_wrapper_has_no_way_in(app):
    with client(WindowOnly(app, TOKEN)) as c:
        opened = c.get("/open", params={"k": TOKEN})
        assert opened.status_code == 403 and "set-cookie" not in opened.headers
        c.cookies.set(COOKIE, TOKEN)
        assert c.get("/v0/status").status_code == 200


def test_the_open_switch_serves_without_the_secret(app, monkeypatch, capsys):
    monkeypatch.setenv(served.OPEN_ENV, "1")

    asgi = served.guarded(app, TOKEN)

    assert asgi is app
    assert capsys.readouterr().out == served.UNPROTECTED + "\n"
    with client(asgi) as c:
        assert c.get("/v0/status").status_code == 200


@pytest.mark.parametrize("value", ["0", "", "true", "yes"])
def test_only_the_value_1_opens_it(app, monkeypatch, value):
    monkeypatch.setenv(served.OPEN_ENV, value)
    assert isinstance(served.guarded(app, TOKEN), WindowOnly)
