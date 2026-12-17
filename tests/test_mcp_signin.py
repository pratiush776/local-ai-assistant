"""Signing in to a remote server that needs OAuth (`assistant.mcp.signin`, the
Keychain item in `assistant.mcp.keychain`, and the hub's use of both). Every test runs
against a fake service and server on 127.0.0.1 (tests/mcp_servers/oauth_server.py), with
an in-memory Keychain, and a stand-in for the browser."""

import asyncio
import json
import logging
import socket
import threading
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from keyring.errors import KeyringLocked
from mcp_servers.oauth_server import OAuthServer

from assistant.mcp import cli, hub, keychain, settings, signin
from assistant.mcp.hub import Hub
from assistant.mcp.settings import Definition, Entry, Server

ECHO = Entry(
    name="echo",
    tool="echo",
    description="The echo tool.",
    parameters={
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "required": ["text"],
    },
    asks=False,
)
SCOPES = ("mail.read", "profile")


@pytest.fixture(autouse=True)
def _quick_retries(monkeypatch):
    monkeypatch.setattr(hub, "RETRY_FIRST_SECONDS", 0.05)
    monkeypatch.setattr(hub, "RETRY_MOST_SECONDS", 0.2)


@pytest.fixture
def service():
    fake = OAuthServer().start()
    yield fake
    fake.stop()


@pytest.fixture
def short_lived():
    """The service, with access tokens good for one second."""
    fake = OAuthServer(access_seconds=1).start()
    yield fake
    fake.stop()


def remote(service: OAuthServer) -> Server:
    return Server(
        name="remote",
        definition=Definition(service="Remote", entries=(ECHO,)),
        url=f"{service.url}/mcp",
        sign_in_scopes=SCOPES,
    )


class Browser:
    """Stands in for the person's browser: sent to the sign-in page, it visits it on a
    thread of its own and follows the redirect back. `back` may change the address it
    comes back to; with `away` it never visits."""

    def __init__(self) -> None:
        self.opened: list[str] = []
        self.pages: list[tuple[int, str]] = []
        self.back = None
        self.away = False
        self._threads: list[threading.Thread] = []

    def open(self, url: str) -> bool:
        self.opened.append(url)
        if not self.away:
            thread = threading.Thread(target=self._visit, args=(url,), name="browser")
            self._threads.append(thread)
            thread.start()
        return True

    def _visit(self, url: str) -> None:
        location = httpx.get(url).headers["location"]
        if self.back is not None:
            location = self.back(location)
        page = httpx.get(location)
        self.pages.append((page.status_code, page.text))

    def join(self) -> None:
        for thread in self._threads:
            thread.join(timeout=5)


@pytest.fixture
def browser(monkeypatch):
    stand_in = Browser()
    monkeypatch.setattr(signin.webbrowser, "open", stand_in.open)
    yield stand_in
    stand_in.join()


def refuse(url):
    raise AssertionError(f"a browser was opened at {url}")


@pytest.fixture
def no_browser(monkeypatch):
    """Fails the test if anything tries to open a browser."""
    monkeypatch.setattr(signin.webbrowser, "open", refuse)


@pytest.fixture
def started():
    hubs: list[Hub] = []

    def start(*servers) -> Hub:
        made = Hub(list(servers))
        hubs.append(made)
        made.start()
        return made

    yield start
    for made in hubs:
        made.stop()


def until(check, seconds=5.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = check()
        if found:
            return found
        time.sleep(0.02)
    raise AssertionError("it did not happen in time")


def signed_in(service, browser) -> Server:
    server = remote(service)
    outcome = signin.login(server, service.client_id, service.client_secret)
    assert outcome == signin.Outcome(True, "remote is signed in.")
    browser.join()
    return server


NEEDS = "needs sign-in: sign in under Connections in Settings"


# ---------- login ----------


def test_login_keeps_the_client_and_tokens_and_shows_no_secret(
    service, browser, memory_keychain, capsys, caplog
):
    caplog.set_level(logging.DEBUG)
    server = signed_in(service, browser)

    kept = keychain.read("remote")
    assert kept.client.client_id == service.client_id
    assert kept.client.client_secret == service.client_secret
    assert kept.client.token_endpoint_auth_method == "client_secret_post"
    assert kept.tokens.refresh_token in service.refresh_tokens
    assert kept.tokens.access_token in service.access_tokens
    assert kept.expires_at == pytest.approx(time.time() + 60, abs=5)
    [(status, page)] = browser.pages
    assert status == 200
    assert "Done here. Close this tab and go back to Splash." in page
    assert list(memory_keychain.items) == [("assistant-connections", "remote")]

    # what the sign-in page and the token address were sent
    [query] = service.authorize_queries
    assert sorted(query) == [
        "client_id",
        "code_challenge",
        "code_challenge_method",
        "redirect_uri",
        "resource",
        "response_type",
        "scope",
        "state",
    ]
    assert query["scope"] == "mail.read profile"  # the settings', not the advertised
    assert query["resource"] == server.url
    assert query["redirect_uri"].startswith("http://127.0.0.1:")
    assert query["redirect_uri"].endswith("/callback")
    [form] = service.token_forms
    assert sorted(form) == [
        "client_id",
        "client_secret",
        "code",
        "code_verifier",
        "grant_type",
        "redirect_uri",
        "resource",
    ]
    assert form["grant_type"] == "authorization_code"

    out, err = capsys.readouterr()
    # the stand-in browser's own requests are logged too: they are not the assistant's
    logged = [r.getMessage() for r in caplog.records if r.threadName != "browser"]
    shown = "\n".join([out, err, *logged])
    assert "/token" in shown  # the log was captured
    assert browser.opened[0] in out  # the address is printed, for no browser
    for secret in [service.client_secret, *service.issued]:
        assert secret not in shown


def test_login_signs_in_at_a_server_that_answers_unsigned_requests(
    service, browser, memory_keychain
):
    # Google's server lists its tools to anyone: no 401 ever starts the sign-in.
    service.open_unsigned = True
    service.slash = "/"  # and lists its sign-in service with a closing slash
    signed_in(service, browser)

    kept = keychain.read("remote")
    assert kept.tokens.access_token in service.access_tokens
    assert len(browser.pages) == 1


def test_declining_on_the_sign_in_page_keeps_the_client_and_no_tokens(
    service, browser, memory_keychain
):
    service.deny = True
    outcome = signin.login(remote(service), service.client_id, service.client_secret)
    assert outcome == signin.Outcome(
        False, "remote is not signed in: the sign-in was declined in the browser."
    )
    browser.join()
    [(status, page)] = browser.pages
    assert status == 400
    assert "Not signed in: the sign-in was declined in the browser." in page
    kept = keychain.read("remote")
    assert kept.client.client_id == service.client_id
    assert kept.tokens is None
    assert service.token_forms == []


def test_a_refused_token_request_keeps_the_client_and_no_tokens(
    service, browser, memory_keychain
):
    outcome = signin.login(remote(service), service.client_id, "not-the-secret")
    assert outcome == signin.Outcome(
        False, "remote is not signed in: the service did not give a token."
    )
    kept = keychain.read("remote")
    assert kept.client.client_secret == "not-the-secret"
    assert kept.tokens is None


def test_a_server_that_can_not_be_reached(memory_keychain, no_browser):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    gone = Server(
        name="remote",
        definition=Definition(service="Remote", entries=(ECHO,)),
        url=f"http://127.0.0.1:{port}/mcp",
        sign_in_scopes=SCOPES,
    )
    outcome = signin.login(gone, "id", "secret")
    assert outcome.ok is False
    assert outcome.said == "remote is not signed in: the sign-in failed (ConnectError)."


def test_a_callback_with_another_state_is_refused(service, browser, memory_keychain):
    browser.back = lambda location: location.replace("state=", "state=forged")
    outcome = signin.login(remote(service), service.client_id, service.client_secret)
    assert outcome == signin.Outcome(
        False,
        "remote is not signed in: the browser came back from a sign-in this login "
        "did not start.",
    )
    browser.join()
    assert browser.pages[0][0] == 400
    assert keychain.read("remote").tokens is None
    assert service.token_forms == []  # the code was never exchanged


def test_no_callback_before_the_deadline(
    service, browser, memory_keychain, monkeypatch
):
    monkeypatch.setattr(signin, "CALLBACK_SECONDS", 0.3)
    browser.away = True
    began = time.monotonic()
    outcome = signin.login(remote(service), service.client_id, service.client_secret)
    assert time.monotonic() - began < 5
    assert outcome == signin.Outcome(
        False,
        "remote is not signed in: the browser did not come back within 0.3 s.",
    )
    assert keychain.read("remote").tokens is None
    # the listener is closed
    [back] = parse_qs(urlsplit(browser.opened[0]).query)["redirect_uri"]
    with pytest.raises(httpx.ConnectError):
        httpx.get(f"{back}?code=x&state=y")


def test_the_callback_listener_answers_only_its_path(service, browser, memory_keychain):
    def first_elsewhere(location):
        assert httpx.get(location.replace("/callback", "/other")).status_code == 404
        assert httpx.get(location.split("?")[0]).status_code == 400  # no code
        return location

    browser.back = first_elsewhere
    signed_in(service, browser)
    assert browser.pages[0][0] == 200


def test_login_again_replaces_the_earlier_sign_in(service, browser, memory_keychain):
    signed_in(service, browser)
    first = keychain.read("remote").tokens
    signed_in(service, browser)
    assert keychain.read("remote").tokens.refresh_token != first.refresh_token
    assert len(browser.opened) == 2  # a second sign-in, not the kept tokens reused


# ---------- the hub ----------


def test_the_hub_connects_with_the_kept_sign_in(
    service, browser, memory_keychain, started, monkeypatch
):
    server = signed_in(service, browser)
    monkeypatch.setattr(signin.webbrowser, "open", refuse)  # the app never opens one
    h = started(server)
    assert h.call("remote", ECHO, {"text": "signed"}) == '{"result":"signed"}'
    assert h.status()[0].state == "ready"


def test_an_expired_token_is_renewed_in_a_new_process(
    short_lived, browser, memory_keychain, started, monkeypatch
):
    server = signed_in(short_lived, browser)
    monkeypatch.setattr(signin.webbrowser, "open", refuse)
    time.sleep(1.2)  # the access token has expired on both sides
    before = len(short_lived.token_forms)
    h = started(server)  # a new provider: nothing in memory but the Keychain
    assert h.call("remote", ECHO, {"text": "again"}) == '{"result":"again"}'
    [renewal] = short_lived.token_forms[before:]
    assert sorted(renewal) == [
        "client_id",
        "client_secret",
        "grant_type",
        "refresh_token",
        "resource",
    ]
    assert renewal["grant_type"] == "refresh_token"
    assert renewal["resource"] == server.url
    kept = keychain.read("remote")
    assert kept.tokens.access_token in short_lived.access_tokens
    assert kept.tokens.refresh_token in short_lived.refresh_tokens  # carried forward
    assert kept.expires_at == pytest.approx(time.time() + 1, abs=2)


def test_a_revoked_sign_in_is_down_and_needs_sign_in_without_a_browser(
    short_lived, browser, memory_keychain, started, monkeypatch
):
    server = signed_in(short_lived, browser)
    monkeypatch.setattr(signin.webbrowser, "open", refuse)
    short_lived.revoke_all()
    time.sleep(1.2)
    h = started(server)
    result = h.call("remote", ECHO, {"text": "x"})
    assert result == f"remote is not connected right now ({NEEDS}). Nothing was read."
    until(lambda: h.status()[0].state == "down")
    assert h.status()[0].reason == NEEDS
    assert keychain.read("remote").tokens is not None  # kept: renewal may work later


@pytest.mark.parametrize("client_kept", [False, True])
def test_no_kept_sign_in_is_down_without_a_request(
    service, memory_keychain, started, no_browser, client_kept
):
    if client_kept:  # a login that failed keeps the client, and no tokens
        client = keychain.OAuthClientInformationFull(client_id=service.client_id)
        keychain.write("remote", keychain.SignIn(client))
    h = started(remote(service))
    result = h.call("remote", ECHO, {"text": "x"})
    assert result == f"remote is not connected right now ({NEEDS}). Nothing was read."
    assert h.status()[0].reason == NEEDS
    time.sleep(0.5)  # several retries
    assert service.requests == []


def test_a_login_while_the_hub_runs_is_picked_up(
    service, browser, memory_keychain, started
):
    h = started(remote(service))
    until(lambda: h.status()[0].reason == NEEDS)
    signed_in(service, browser)
    until(lambda: h.status()[0].state == "ready")
    assert h.call("remote", ECHO, {"text": "now"}) == '{"result":"now"}'


def test_an_unusable_keychain_is_a_plain_reason(service, started):
    # the suite's Keychain fails every call
    h = started(remote(service))
    until(lambda: h.status()[0].state == "down")
    assert h.status()[0].reason == "the Keychain could not be used"
    assert service.requests == []


def test_a_server_without_sign_in_connects_by_its_address():
    plain = Server(
        name="plain",
        definition=Definition(service="Plain", entries=()),
        url="http://127.0.0.1:9/mcp",
    )
    assert hub._target(plain, None, None) == "http://127.0.0.1:9/mcp"


# ---------- a sign-in from the app ----------

WIDER = (*SCOPES, "mail.send")


def wider(service: OAuthServer, name: str = "remote") -> Server:
    """The server, its settings now asking for more than the kept sign-in grants."""
    return Server(
        name=name,
        definition=Definition(service="Remote", entries=(ECHO,)),
        url=f"{service.url}/mcp",
        sign_in_scopes=WIDER,
    )


def round_of(server: Server) -> signin.Round:
    return signin.Round(server, keychain.read(server.name).client)


def test_a_round_keeps_the_earlier_sign_in_until_the_new_one_is_granted(
    service, browser, memory_keychain, capsys
):
    signed_in(service, browser)
    earlier = keychain.read("remote")
    seen = []

    def meanwhile(location):  # the browser on its way back with the code
        seen.append(keychain.read("remote"))
        return location

    browser.back = meanwhile
    widening = round_of(wider(service))
    assert widening.run() == signin.Outcome(True, "remote is signed in.")
    browser.join()

    assert seen == [earlier]  # kept, untouched, while the browser was out
    kept = keychain.read("remote")
    assert kept.client == earlier.client
    assert kept.tokens.refresh_token != earlier.tokens.refresh_token
    assert keychain.granted(kept) == frozenset(WIDER)
    assert widening.changed
    assert service.authorize_queries[-1]["scope"] == "mail.read profile mail.send"
    assert len(browser.opened) == 2  # a browser round, not the kept tokens reused
    # the app's round prints nothing: the sign-in page's address names the client
    out, err = capsys.readouterr()
    assert browser.opened[0] in out  # the first sign-in was `login`'s
    assert browser.opened[1] not in out + err
    assert out.count(service.client_id) == 1


def test_a_declined_round_leaves_the_earlier_sign_in(service, browser, memory_keychain):
    signed_in(service, browser)
    earlier = keychain.read("remote")
    service.deny = True
    widening = round_of(wider(service))
    outcome = widening.run()
    assert outcome == signin.Outcome(
        False, "remote is not signed in: the sign-in was declined in the browser."
    )
    assert outcome.finished
    assert keychain.read("remote") == earlier
    assert not widening.changed


def test_a_round_the_browser_never_comes_back_from_is_unfinished(
    service, browser, memory_keychain, monkeypatch
):
    signed_in(service, browser)
    earlier = keychain.read("remote")
    monkeypatch.setattr(signin, "CALLBACK_SECONDS", 0.3)
    browser.away = True
    outcome = round_of(wider(service)).run()
    assert outcome.ok is False and outcome.finished is False
    assert outcome.said == (
        "remote is not signed in: the browser did not come back within 0.3 s."
    )
    assert keychain.read("remote") == earlier


def test_a_round_is_opened_again_and_cancelled_and_a_late_browser_is_not_taken(
    service, browser, memory_keychain
):
    signed_in(service, browser)
    earlier = keychain.read("remote")
    browser.away = True
    widening = round_of(wider(service))
    assert widening.reopen() is False  # not sent to a page yet
    outcomes = []
    running = threading.Thread(target=lambda: outcomes.append(widening.run()))
    running.start()
    until(lambda: len(browser.opened) == 2)

    assert widening.reopen() is True
    assert browser.opened[2] == browser.opened[1]  # the same page, the same wait

    began = time.monotonic()
    widening.cancel()
    running.join(5)
    assert time.monotonic() - began < 2
    [outcome] = outcomes
    assert outcome == signin.Outcome(
        False, "remote is not signed in: the sign-in was cancelled."
    )
    assert outcome.finished is False
    assert widening.reopen() is False
    # the browser coming back now finds nobody listening, and nothing is kept
    browser.away = False
    with pytest.raises(httpx.ConnectError):
        browser._visit(browser.opened[1])
    assert keychain.read("remote") == earlier
    assert not widening.changed


def test_tokens_given_after_the_cancel_are_not_kept(memory_keychain):
    stopped = threading.Event()
    storage = signin._RoundStorage(
        keychain.OAuthClientInformationFull(client_id="id"), stopped
    )
    stopped.set()
    token = keychain.OAuthToken(access_token="late", token_type="Bearer")
    with pytest.raises(signin.Unfinished):
        asyncio.run(storage.set_tokens(token))
    assert storage.tokens is None


@pytest.mark.parametrize("deny", [False, True])
def test_a_new_mail_sign_in_erases_the_copy_and_a_failed_one_does_not(
    service, browser, memory_keychain, monkeypatch, deny
):
    erased = []
    monkeypatch.setattr(signin.mail_copy, "erase", lambda: erased.append(True))
    gmail = Server(
        name=signin.MAIL,
        definition=Definition(service="Gmail", entries=(ECHO,)),
        url=f"{service.url}/mcp",
        sign_in_scopes=SCOPES,
    )
    assert signin.login(gmail, service.client_id, service.client_secret).ok
    browser.join()
    erased.clear()
    service.deny = deny
    # the new sign-in may be another account's: its copy is not read under it
    round_of(wider(service, signin.MAIL)).run()
    assert erased == ([] if deny else [True])


def test_the_hub_takes_up_a_wider_sign_in_without_a_restart(
    service, browser, memory_keychain, started, monkeypatch
):
    server = signed_in(service, browser)
    h = started(server)
    assert h.call("remote", ECHO, {"text": "before"}) == '{"result":"before"}'
    earlier = keychain.read("remote").tokens
    assert h.granted("remote") == frozenset(SCOPES)

    assert round_of(wider(service)).run().ok
    browser.join()
    monkeypatch.setattr(signin.webbrowser, "open", refuse)
    # The earlier sign-in stops working at the service: only the new one can call.
    service.access_tokens.pop(earlier.access_token)
    service.refresh_tokens.discard(earlier.refresh_token)
    assert h.granted("remote") == frozenset(WIDER)

    h.reconnect("remote")
    assert h.call("remote", ECHO, {"text": "after"}) == '{"result":"after"}'
    assert h.status()[0].state == "ready"


def test_a_reconnect_cuts_short_the_wait_after_a_failed_connect(
    service, browser, memory_keychain, started, monkeypatch
):
    monkeypatch.setattr(hub, "RETRY_FIRST_SECONDS", 60.0)
    monkeypatch.setattr(hub, "RETRY_MOST_SECONDS", 60.0)
    h = started(remote(service))
    until(lambda: h.status()[0].reason == NEEDS)
    signed_in(service, browser)
    h.reconnect("remote")
    until(lambda: h.status()[0].state == "ready")
    assert h.call("remote", ECHO, {"text": "now"}) == '{"result":"now"}'


def test_a_reconnect_after_a_sign_out_is_down_at_once(
    service, browser, memory_keychain, started
):
    server = signed_in(service, browser)
    h = started(server)
    assert h.call("remote", ECHO, {"text": "x"}) == '{"result":"x"}'
    signin.logout(server, keep_client=True)  # the client kept, no tokens
    h.reconnect("remote")
    until(lambda: h.status()[0].reason == NEEDS)
    result = h.call("remote", ECHO, {"text": "x"})
    assert result == f"remote is not connected right now ({NEEDS}). Nothing was read."


# ---------- logout ----------


def test_logout_revokes_and_removes(service, browser, memory_keychain):
    server = signed_in(service, browser)
    refresh = keychain.read("remote").tokens.refresh_token
    outcome = signin.logout(server, keep_client=False)
    assert outcome == signin.Outcome(
        True,
        "remote is signed out: its sign-in was removed from the Keychain; it was "
        "revoked at the service too.",
    )
    [form] = service.revoke_forms
    assert form["token"] == refresh
    assert form["token_type_hint"] == "refresh_token"
    assert refresh not in service.refresh_tokens
    assert memory_keychain.items == {}
    assert keychain.signed_in("remote") is False


def test_logout_removes_even_when_revoking_fails(service, browser, memory_keychain):
    server = signed_in(service, browser)
    service.revoke_fails = True
    outcome = signin.logout(server, keep_client=False)
    assert outcome == signin.Outcome(
        True,
        "remote is signed out: its sign-in was removed from the Keychain; revoking "
        "it at the service failed (status 503).",
    )
    assert memory_keychain.items == {}


def test_logout_removes_when_the_service_can_not_be_reached(
    service, browser, memory_keychain
):
    server = signed_in(service, browser)
    service.stop()
    outcome = signin.logout(server, keep_client=False)
    assert outcome == signin.Outcome(
        True,
        "remote is signed out: its sign-in was removed from the Keychain; revoking "
        "it at the service failed (it could not be reached).",
    )
    assert memory_keychain.items == {}


def test_logout_with_nothing_kept(service, memory_keychain):
    for keep_client in (False, True):
        assert signin.logout(remote(service), keep_client=keep_client) == (
            signin.Outcome(True, "remote has no sign-in to remove.")
        )


def test_the_apps_logout_keeps_the_client_and_a_round_signs_in_again(
    service, browser, memory_keychain
):
    server = signed_in(service, browser)
    earlier = keychain.read("remote")
    outcome = signin.logout(server, keep_client=True)
    assert outcome == signin.Outcome(
        True,
        "remote is signed out: its sign-in was removed from the Keychain, its client "
        "kept for the next sign-in; it was revoked at the service too.",
    )
    [form] = service.revoke_forms
    assert form["token"] == earlier.tokens.refresh_token
    assert keychain.read("remote") == keychain.SignIn(earlier.client)
    assert keychain.signed_in("remote") is False
    # signed out once more: nothing to remove, the client still kept
    again = signin.logout(server, keep_client=True)
    assert again == signin.Outcome(True, "remote has no sign-in to remove.")
    assert keychain.read("remote") == keychain.SignIn(earlier.client)

    # a sign-in from the app, with the kept client
    signing = round_of(server)
    assert signing.run() == signin.Outcome(True, "remote is signed in.")
    browser.join()
    kept = keychain.read("remote")
    assert kept.client == earlier.client
    assert kept.tokens is not None and kept.tokens != earlier.tokens
    assert keychain.granted(kept) == frozenset(SCOPES)


# ---------- the Keychain ----------


def test_an_unusable_keychain_is_a_plain_problem():
    with pytest.raises(keychain.KeychainProblem, match="^the Keychain could not be"):
        keychain.read("remote")
    with pytest.raises(keychain.KeychainProblem):
        keychain.signed_in("remote")


def test_a_locked_keychain_is_a_plain_problem(memory_keychain, monkeypatch):
    def locked(service, username):
        raise KeyringLocked("locked")

    monkeypatch.setattr(memory_keychain, "get_password", locked)
    with pytest.raises(keychain.KeychainProblem, match="^the Keychain is locked$"):
        keychain.read("remote")


def test_an_unreadable_item_is_a_plain_problem(memory_keychain):
    memory_keychain.items[("assistant-connections", "remote")] = "{not json"
    with pytest.raises(
        keychain.KeychainProblem,
        match="^the sign-in kept for remote in the Keychain can not be read$",
    ):
        keychain.read("remote")


# ---------- the command ----------


@pytest.fixture
def connections(service, tmp_path, monkeypatch):
    path = tmp_path / "connections.json"
    empty = {"service": "Remote", "entries": []}
    servers = {
        "remote": {
            "url": f"{service.url}/mcp",
            "sign_in": {"scopes": ["mail.read"]},
            "definition": empty,
        },
        "local": {"command": "x", "definition": empty},
    }
    path.write_text(json.dumps({"servers": servers}))
    monkeypatch.setattr(settings, "CONNECTIONS_PATH", path)
    return path


def test_the_command_asks_for_the_client_once(
    service, browser, memory_keychain, connections, monkeypatch, capsys
):
    asked = []
    monkeypatch.setattr(
        "builtins.input", lambda prompt: asked.append(prompt) or service.client_id
    )
    monkeypatch.setattr(
        cli.getpass,
        "getpass",
        lambda prompt: asked.append(prompt) or service.client_secret,
    )
    assert cli.main(["login", "remote"]) == 0
    assert asked == ["Client ID: ", "Client secret: "]
    assert capsys.readouterr().out.endswith("remote is signed in.\n")
    browser.join()

    assert cli.main(["login", "remote"]) == 0  # the kept client: not asked again
    assert asked == ["Client ID: ", "Client secret: "]
    browser.join()

    assert cli.main(["logout", "remote"]) == 0
    assert "remote is signed out" in capsys.readouterr().out
    assert memory_keychain.items == {}


@pytest.mark.parametrize(
    ("name", "said"),
    [
        ("nobody", "No server 'nobody' is in the settings."),
        ("local", "local has no sign-in: only a server with a url and sign_in"),
    ],
)
def test_the_command_refuses_a_server_without_sign_in(
    connections, memory_keychain, capsys, name, said
):
    assert cli.main(["login", name]) == 1
    assert said in capsys.readouterr().err
    assert cli.main(["logout", name]) == 1


def test_an_http_answer_that_refuses_is_logged_by_its_status_and_one_word_reason(
    caplog,
):
    """The toolkit hides the status of an HTTP error; the log keeps it, with Google's
    one-word reason and none of its sentence (which may name the account)."""
    import asyncio
    import logging

    import httpx2

    asked = httpx2.Request("POST", "https://gmailmcp.googleapis.com/mcp/v1")
    said = {
        "error": {
            "code": 429,
            "message": "Quota exceeded for mara@example.org",
            "status": "RESOURCE_EXHAUSTED",
        }
    }
    with caplog.at_level(logging.INFO, logger="assistant.mcp.signin"):
        asyncio.run(signin._refusals(httpx2.Response(429, request=asked, json=said)))
        asyncio.run(signin._refusals(httpx2.Response(503, request=asked, text="down")))
        asyncio.run(signin._refusals(httpx2.Response(401, request=asked)))
        asyncio.run(signin._refusals(httpx2.Response(200, request=asked, json={})))
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
        (
            logging.WARNING,
            "gmailmcp.googleapis.com answered HTTP 429 (RESOURCE_EXHAUSTED)",
        ),
        (logging.WARNING, "gmailmcp.googleapis.com answered HTTP 503"),
        (logging.INFO, "gmailmcp.googleapis.com answered HTTP 401"),
    ]
    assert "mara@example.org" not in caplog.text and "Quota exceeded" not in caplog.text


@pytest.mark.parametrize("replacement", ["signed_out", "reconnected"])
def test_late_token_refresh_cannot_restore_a_replaced_sign_in(
    memory_keychain, replacement
):
    name = "gmail"
    client = signin.registered("example-client", "example-secret")
    old = keychain.OAuthToken(
        access_token="first", token_type="Bearer", refresh_token="old-refresh"
    )
    keychain.write(name, keychain.SignIn(client, old))
    pending = keychain.Storage(name)
    assert asyncio.run(pending.get_tokens()) == old

    next_token = (
        None
        if replacement == "signed_out"
        else old.model_copy(
            update={"access_token": "second", "refresh_token": "new-refresh"}
        )
    )
    current = keychain.SignIn(client, next_token)
    keychain.write(name, current)
    late = old.model_copy(update={"access_token": "late-refresh"})
    with pytest.raises(keychain.KeychainProblem, match="sign-in changed"):
        asyncio.run(pending.set_tokens(late))
    assert keychain.read(name) == current


def test_repeated_refresh_under_the_same_sign_in_can_rotate_tokens(memory_keychain):
    name = "gmail"
    client = signin.registered("example-client", "example-secret")
    original = keychain.OAuthToken(
        access_token="first", token_type="Bearer", refresh_token="old-refresh"
    )
    keychain.write(name, keychain.SignIn(client, original))
    active = keychain.Storage(name)
    assert asyncio.run(active.get_tokens()) == original
    for value in ["second", "third"]:
        fresh = original.model_copy(
            update={"access_token": value, "refresh_token": f"refresh-{value}"}
        )
        asyncio.run(active.set_tokens(fresh))
        assert keychain.read(name).tokens == fresh
