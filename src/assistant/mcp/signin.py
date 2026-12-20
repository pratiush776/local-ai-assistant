"""Signing in to a remote server that needs OAuth: `login` for the `connections`
command, a sign-in started from the app with the client already kept (`Round`),
`logout` for both, and the transport a connection signs its requests with
(`transport`, over `provider`).

The OAuth client is registered by hand with the service (Google offers no dynamic
registration): its id and secret are given once, in Settings or to `login`, and kept in
the Keychain (`keychain`), with the tokens the sign-in gives; the provider never
registers a client of its own. The app's sign-out keeps the client, so it serves every
later sign-in from the app. A connection never opens a browser: when the kept sign-in
is missing, or can not be renewed without the person, it fails with `NeedsSignIn`.
Only `login` and a `Round` the person started in Settings send the browser to the
sign-in page.
"""

import asyncio
import html
import logging
import re
import socket
import threading
import time
import webbrowser
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx2
from mcp import Client
from mcp.client.auth import OAuthClientProvider, OAuthFlowError, OAuthTokenError
from mcp.client.auth.utils import (
    build_oauth_authorization_server_metadata_discovery_urls,
    build_protected_resource_metadata_discovery_urls,
    create_oauth_metadata_request,
    handle_auth_metadata_response,
    handle_protected_resource_response,
)
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.shared.auth import (
    AuthorizationCodeResult,
    OAuthClientInformationFull,
    OAuthClientMetadata,
    OAuthToken,
)
from mcp.shared.auth_utils import calculate_token_expiry

from assistant import mail_copy
from assistant.mcp import keychain, settings
from assistant.mcp.keychain import KeychainProblem
from assistant.mcp.settings import Server

CALLBACK_SECONDS = 300.0  # how long `login` waits for the browser to come back
REQUEST_SECONDS = 10.0  # for one request: logout's to the service, a browser's to us
MAIL = "gmail"  # the server mail is read from: its sign-out erases the mailbox's copy
AUTH_METHOD = "client_secret_post"  # the secret goes in the token request's body
# The app's provider never sends the person anywhere, but the toolkit's client
# metadata needs a redirect address all the same.
_NOWHERE = "http://127.0.0.1/callback"


class NeedsSignIn(Exception):
    """The server needs the person to sign in in a browser (from Settings, or
    `connections login`)."""


class SignInFailed(Exception):
    """A browser sign-in did not complete. Its message is the reason, in plain words."""


class Unfinished(SignInFailed):
    """The browser did not come back: the wait ran out, or the sign-in was cancelled."""


CANCELLED = "the sign-in was cancelled"


@dataclass(frozen=True)
class Outcome:
    """What `login`, `logout` or a `Round` did, as the sentence the command prints;
    `finished` is False for a sign-in the browser did not come back from (`Unfinished`)."""

    ok: bool
    said: str
    finished: bool = field(default=True, compare=False)


class _Provider(OAuthClientProvider):
    """The toolkit's OAuth provider over the Keychain item of one server, for a client
    registered by hand.

    The toolkit knows when an access token expires only from the token response it saw
    itself. A provider of a new process reads that time from the Keychain too, so a
    kept token that has expired is renewed with the refresh token before it is sent,
    not sent dead (which would ask for a browser sign-in instead).

    The toolkit also replaces the scope it asks for with the one the server advertises
    when it answers 401 (or with none); the settings' scopes are what is asked for."""

    def __init__(
        self,
        server: Server,
        callback: "_Callback | None",
        storage: "keychain.Storage | _RoundStorage | None" = None,
    ) -> None:
        self.storage = keychain.Storage(server.name) if storage is None else storage
        self.callback = callback
        self.scope = " ".join(server.sign_in_scopes)
        if callback is None:
            redirect_uri, redirect, wait = _NOWHERE, _no_browser, _no_callback
        else:
            redirect_uri, redirect, wait = callback.uri, callback.open, callback.wait
        metadata = OAuthClientMetadata(
            redirect_uris=[redirect_uri],
            scope=self.scope,
            token_endpoint_auth_method=AUTH_METHOD,
        )
        super().__init__(
            server.url,
            metadata,
            self.storage,
            redirect_handler=redirect,
            callback_handler=wait,
        )

    async def _initialize(self) -> None:
        await super()._initialize()
        if self.context.client_info is None:
            raise NeedsSignIn()
        self.context.token_expiry_time = await self.storage.expires_at()
        # The toolkit learns where the sign-in service renews a token only when a
        # server answers 401; until then it guesses "/token" at the server's own
        # address, which is wrong wherever the service is another host (Google's is).
        # A kept sign-in is renewed without a 401, so the address is read here.
        tokens = self.context.current_tokens
        if tokens is not None and tokens.refresh_token:
            self.context.oauth_metadata = await _service(self.context.server_url)

    async def _perform_authorization(self) -> Any:
        self.context.client_metadata.scope = self.scope
        return await super()._perform_authorization()

    def _select_authorization_server(self, advertised: list[str]) -> str:
        """The first service listed, a root address without its closing slash: Google
        lists `https://accounts.google.com/` and the service names itself without the
        slash, which the toolkit compares letter by letter."""
        chosen = super()._select_authorization_server(advertised)
        parts = urlsplit(chosen)
        if parts.path == "/" and not parts.query and not parts.fragment:
            return chosen[:-1]
        return chosen

    async def _auth_flow(self, request: httpx2.Request) -> Any:
        """The toolkit signs in only when the server answers 401, and a server may
        answer some requests without a sign-in (Google's lists its tools to anyone).
        So in `login`, a request that would go out unsigned is answered 401 here, not
        sent: the sign-in runs first, and the request then goes out signed."""
        flow = super()._auth_flow(request)
        try:
            outgoing = await anext(flow)
            while True:
                unsigned = (
                    outgoing is request and "Authorization" not in request.headers
                )
                if self.callback is not None and unsigned:
                    answer = httpx2.Response(401, request=request)
                else:
                    answer = yield outgoing
                outgoing = await flow.asend(answer)
        except StopAsyncIteration:
            return


async def _no_browser(url: str) -> None:
    raise NeedsSignIn()


async def _no_callback() -> AuthorizationCodeResult:
    raise NeedsSignIn()


def provider(server: Server, *, interactive: bool) -> _Provider:
    """The toolkit's OAuth provider for `server`, over its Keychain item. An
    interactive one (`login`) holds a callback listener on 127.0.0.1 (`_Callback`,
    closed with `provider.callback.close()`) and sends the browser to the sign-in page;
    the app's one never does, and fails with `NeedsSignIn` where a sign-in would be
    needed."""
    return _Provider(
        server, _Callback(printed=True, server=server) if interactive else None
    )


log = logging.getLogger(__name__)

# Google's one-word reason in the body of an HTTP error ("RESOURCE_EXHAUSTED").
_REASON = re.compile(r'"status"\s*:\s*"([A-Z_]{3,40})"')


# The status of the last HTTP answer that refused a request, by host, and when.
_REFUSED: dict[str, tuple[float, int]] = {}
TOO_MANY = 429  # the server is asked too often: the request was not carried out


def refused_with(url: str | None, within: float = 5.0) -> int | None:
    """The status of the HTTP answer that refused a request to `url`'s host in the last
    `within` seconds; None when none did. It tells a call refused for its rate
    (`TOO_MANY`) from one the toolkit reports with no reason."""
    host = urlsplit(url).hostname if url else None
    last = _REFUSED.get(host or "")
    if last is None or time.monotonic() - last[0] > within:
        return None
    return last[1]


async def _refusals(response: httpx2.Response) -> None:
    """Logs an HTTP answer that refuses a request: its status and, when the body names
    one, the server's one-word reason; nothing else of the body, which may carry the
    server's own words. The toolkit keeps the status to itself (`hub.NO_REASON`), and
    without it a call refused for its rate can not be told from one refused for its
    sign-in. A 401 is the sign-in's own business (it is renewed and the request made
    again), so it is not a warning."""
    if response.status_code < 400:
        return
    reason = ""
    try:
        body = (await response.aread())[:2000].decode("utf-8", "replace")
        found = _REASON.search(body)
        reason = f" ({found[1]})" if found else ""
    except httpx2.HTTPError:
        pass
    _REFUSED[response.request.url.host] = (time.monotonic(), response.status_code)
    log.log(
        logging.INFO if response.status_code == 401 else logging.WARNING,
        "%s answered HTTP %d%s",
        response.request.url.host,
        response.status_code,
        reason,
    )


def transport(server: Server, auth: OAuthClientProvider, stack: AsyncExitStack) -> Any:
    """The streamable-HTTP transport to `server` with every request signed by `auth`;
    its HTTP client is closed with `stack`. An answer that refuses a request is logged
    by its status (`_refusals`)."""
    http = create_mcp_http_client(auth=auth)
    http.event_hooks["response"].append(_refusals)
    stack.push_async_callback(http.aclose)
    return streamable_http_client(server.url, http_client=http)


# ---------- the browser's way back ----------

_STATUS = {200: "OK", 400: "Bad Request", 404: "Not Found"}


class _Callback:
    """The one-shot listener on 127.0.0.1 the browser is sent back to after the
    sign-in page. Its port is taken when it is made, so the redirect address is known
    before the provider is built; it serves only while `wait` waits. `printed`: the
    sign-in page's address, which names the client, is printed for a person at a
    terminal (`login`); the app's does not print it, where it would reach the app's
    output: Settings opens the page again."""

    def __init__(self, *, printed: bool, server: Server | None = None) -> None:
        self._printed = printed
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen()
        # Google Desktop clients use a bare loopback origin with an ephemeral
        # port. Other providers retain their registered /callback path.
        self._path = "/" if server and server.url == settings.GMAIL_URL else "/callback"
        self.uri = f"http://127.0.0.1:{self._socket.getsockname()[1]}{self._path}"
        self.address: str | None = None  # the sign-in page, once sent there
        self._state: str | None = None
        self._guard = threading.Lock()
        self._cancelled = False
        self._waiting: tuple[asyncio.AbstractEventLoop, asyncio.Future] | None = None

    def close(self) -> None:
        self._socket.close()

    def cancel(self) -> None:
        """End the wait for the browser at once, from any thread: `wait` raises
        `Unfinished`, and a callback that comes after is not taken."""
        with self._guard:
            self._cancelled = True
            waiting = self._waiting
        if waiting is not None:
            loop, back = waiting
            loop.call_soon_threadsafe(_fail, back, Unfinished(CANCELLED))

    async def open(self, url: str) -> None:
        """Send the person's browser to the sign-in page `url` (and print it when
        `printed`, for when no browser opens)."""
        page = urlsplit(url)
        query = parse_qs(page.query)
        self._state = _first(query, "state")
        if page.scheme == "https" and page.netloc == "accounts.google.com":
            # Google uses access_type instead of the OIDC offline_access scope.
            # Ask for a refresh token even when reconnecting a prior grant.
            query.update(access_type=["offline"], prompt=["consent"])
            url = page._replace(query=urlencode(query, doseq=True)).geturl()
        self.address = url
        if self._printed:
            print("Sign in in the browser. If it did not open, visit this address:")
            print(url)
        webbrowser.open(url)

    async def wait(self) -> AuthorizationCodeResult:
        """The code the browser comes back with, at most `CALLBACK_SECONDS` from now.
        Only the registered path is answered; the listener closes after the one callback."""
        loop = asyncio.get_running_loop()
        back = loop.create_future()
        with self._guard:
            if self._cancelled:
                raise Unfinished(CANCELLED)
            self._waiting = (loop, back)

        async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
            try:
                await self._answer(back, reader, writer)
            finally:
                writer.close()

        listener = await asyncio.start_server(answer, sock=self._socket)
        try:
            async with asyncio.timeout(CALLBACK_SECONDS):
                return await back
        except TimeoutError:
            raise Unfinished(
                f"the browser did not come back within {CALLBACK_SECONDS:g} s"
            ) from None
        finally:
            listener.close()
            await listener.wait_closed()

    async def _answer(
        self,
        back: asyncio.Future,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """Read one request; when it is the callback, settle `back` and tell the
        browser how it went."""
        try:
            async with asyncio.timeout(REQUEST_SECONDS):
                line = (await reader.readline()).decode("latin-1").split()
                while (await reader.readline()).strip():
                    pass  # the headers: nothing in them is needed
        except (TimeoutError, ConnectionError):
            return
        target = urlsplit(line[1]) if len(line) == 3 else None
        if line[:1] != ["GET"] or target is None or target.path != self._path:
            await _reply(writer, 404, "Not found.")
            return
        query = parse_qs(target.query)
        if back.done() or not ({"code", "error"} & set(query)):
            await _reply(writer, 400, "This is not a sign-in coming back.")
            return
        try:
            result = self._result(query)
        except SignInFailed as failed:
            back.set_exception(failed)
            await _reply(writer, 400, f"Not signed in: {failed}.")
            return
        back.set_result(result)
        await _reply(
            writer,
            200,
            "Done here. Close this tab and go back to Splash.",
        )

    def _result(self, query: dict[str, list[str]]) -> AuthorizationCodeResult:
        state = _first(query, "state")
        if self._state is None or state != self._state:
            raise SignInFailed(
                "the browser came back from a sign-in this login did not start"
            )
        error = _first(query, "error")
        if error is not None:
            if error == "access_denied":
                raise SignInFailed("the sign-in was declined in the browser")
            said = re.sub(r"[^a-z_]", "", error)[:40]
            raise SignInFailed(f"the sign-in page answered with an error ({said})")
        return AuthorizationCodeResult(
            code=_first(query, "code"), state=state, iss=_first(query, "iss")
        )


def _fail(back: asyncio.Future, exc: BaseException) -> None:
    if not back.done():
        back.set_exception(exc)


def _first(query: dict[str, list[str]], name: str) -> str | None:
    values = query.get(name)
    return values[0] if values else None


async def _reply(writer: asyncio.StreamWriter, status: int, text: str) -> None:
    body = (
        "<!doctype html><meta charset=utf-8><title>Sign-in</title>"
        f"<p>{html.escape(text)}</p>"
    ).encode()
    head = (
        f"HTTP/1.1 {status} {_STATUS[status]}\r\n"
        "Content-Type: text/html; charset=utf-8\r\n"
        "Cache-Control: no-store\r\n"
        "Referrer-Policy: no-referrer\r\n"
        "Content-Security-Policy: default-src 'none'\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    )
    writer.write(head.encode() + body)
    try:
        await writer.drain()
    except ConnectionError:
        pass  # the browser went away; the outcome stands


# ---------- login and logout ----------


def login(server: Server, client_id: str, client_secret: str) -> Outcome:
    """Keep the client `client_id` (with its secret) for `server` in the Keychain, in
    place of any earlier sign-in, then sign in: connect and list the server's tools,
    so the provider finds the service's sign-in page, sends the browser there, and
    keeps the tokens it gets. When the sign-in fails the client stays kept (a retry
    does not ask for it again) and no tokens are. For the mail server the copy of the
    mailbox is erased, however it ends: the new sign-in may be another account's."""
    try:
        return _login(server, client_id, client_secret)
    finally:
        _erase_copy(server)


def registered(client_id: str, client_secret: str) -> OAuthClientInformationFull:
    """The OAuth client registered by hand with the service, as it is kept: its id and
    secret, the secret sent in the token request's body."""
    return OAuthClientInformationFull(
        client_id=client_id,
        client_secret=client_secret,
        token_endpoint_auth_method=AUTH_METHOD,
    )


def _login(server: Server, client_id: str, client_secret: str) -> Outcome:
    client = registered(client_id, client_secret)
    try:
        keychain.write(server.name, keychain.SignIn(client))
        auth = provider(server, interactive=True)
        try:
            asyncio.run(_sign_in(server, auth))
        finally:
            auth.callback.close()
        signed = keychain.signed_in(server.name)
    except Exception as exc:  # noqa: BLE001 — said in plain words below
        why = _why(exc)
        try:
            keychain.write(server.name, keychain.SignIn(client))
        except KeychainProblem:
            pass  # the Keychain is the problem: `why` says so
        return Outcome(False, f"{server.name} is not signed in: {why}.")
    if not signed:
        return Outcome(False, f"{server.name} is not signed in: no token was kept.")
    return Outcome(True, f"{server.name} is signed in.")


async def _sign_in(server: Server, auth: _Provider) -> None:
    """Connect to `server` signed by `auth` and list its tools: the interactive
    provider signs in in the browser first."""
    async with AsyncExitStack() as stack:
        client = await stack.enter_async_context(Client(transport(server, auth, stack)))
        await client.list_tools()


def _leaf(exc: BaseException) -> BaseException:
    """The one exception inside groups of one."""
    while isinstance(exc, BaseExceptionGroup) and len(exc.exceptions) == 1:
        exc = exc.exceptions[0]
    return exc


def _why(exc: BaseException) -> str:
    """Why a sign-in failed, in plain words. The toolkit's own messages are not
    shown: they can hold the service's answers."""
    exc = _leaf(exc)
    if isinstance(exc, SignInFailed | KeychainProblem):
        return str(exc)
    if isinstance(exc, OAuthTokenError):
        return "the service did not give a token"
    if isinstance(exc, OAuthFlowError):
        return "the service's sign-in did not go as OAuth expects"
    return f"the sign-in failed ({type(exc).__name__})"


# ---------- a sign-in from the app ----------


class _RoundStorage:
    """The toolkit's token storage of a `Round`: the kept client, no tokens to begin
    with (so the request goes out unsigned and the browser round starts, as in
    `login`), and the tokens the service grants, held here until the round keeps them.
    Nothing of it reaches the Keychain."""

    def __init__(self, client: OAuthClientInformationFull, stopped: threading.Event):
        self._client = client
        self._stopped = stopped
        self.tokens: OAuthToken | None = None
        self.expires: float | None = None

    async def get_tokens(self) -> OAuthToken | None:
        return self.tokens

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        return self._client

    async def expires_at(self) -> float | None:
        return self.expires

    async def set_tokens(self, tokens: OAuthToken) -> None:
        if self._stopped.is_set():
            raise Unfinished(CANCELLED)
        self.tokens = tokens
        self.expires = calculate_token_expiry(tokens.expires_in)

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self._client = client_info


class Round:
    """One browser sign-in of `server` started from the app, with the `client` kept
    for it. The sign-in kept before stays kept, and in use, until the service grants
    the new one, which then takes its place in the Keychain (`run`); a round that ends
    any other way leaves the Keychain as it was. While it waits for the browser, the
    sign-in page can be opened again (`reopen`: the same page, the same wait) and the
    round cancelled (`cancel`); a browser that comes back after the cancel is not
    taken. The new sign-in may be another account's: the copy of the mailbox is erased
    whenever the round replaced the kept sign-in (`changed`)."""

    def __init__(self, server: Server, client: OAuthClientInformationFull) -> None:
        self.server = server
        self.client = client
        self.changed = False  # the Keychain's item of the server was written
        self._lock = threading.Lock()  # the cancel, and the round's keeping its tokens
        self._stopped = threading.Event()
        self._callback = _Callback(printed=False, server=server)
        self._storage = _RoundStorage(client, self._stopped)

    @property
    def cancelled(self) -> bool:
        return self._stopped.is_set()

    def run(self) -> Outcome:
        """Sign in in the browser and keep the sign-in granted; returns when it is kept,
        failed, timed out, or cancelled."""
        try:
            return self._run()
        finally:
            self._callback.close()
            if self.changed:
                _erase_copy(self.server)

    def _run(self) -> Outcome:
        name = self.server.name
        auth = _Provider(self.server, self._callback, self._storage)
        try:
            asyncio.run(_sign_in(self.server, auth))
        except Exception as exc:  # noqa: BLE001 — said in plain words below
            finished = not isinstance(_leaf(exc), Unfinished)
            return Outcome(False, f"{name} is not signed in: {_why(exc)}.", finished)
        with self._lock:
            if self.cancelled:
                return Outcome(False, f"{name} is not signed in: {CANCELLED}.", False)
            tokens = self._storage.tokens
            if tokens is None:
                return Outcome(False, f"{name} is not signed in: no token was kept.")
            kept = keychain.SignIn(self.client, tokens, self._storage.expires)
            try:
                keychain.write(name, kept)
            except KeychainProblem as problem:
                self.changed = True  # what the Keychain holds now is not known
                return Outcome(False, f"{name} is not signed in: {problem}.")
            self.changed = True
        return Outcome(True, f"{name} is signed in.")

    def reopen(self) -> bool:
        """Send the browser to the sign-in page again; False when the round is not
        waiting on one (not sent there yet, or cancelled)."""
        address = self._callback.address
        if address is None or self.cancelled:
            return False
        webbrowser.open(address)
        return True

    def cancel(self) -> None:
        """End the round at once, from any thread: nothing more is kept. A round that
        has kept its sign-in already is done, and stays so."""
        with self._lock:
            self._stopped.set()
        self._callback.cancel()


def logout(server: Server, *, keep_client: bool) -> Outcome:
    """Revoke the sign-in of `server` at the service, as far as it can be, and remove
    it from the Keychain: its tokens, and with `keep_client` False its client too.
    The app's sign-out keeps the client, so the next sign-in is a `Round` from the app;
    the command's forgets it, so the next `login` asks for a client again. For the
    mail server, erase the copy of the mailbox (`mail_copy.erase`) whatever became of
    the sign-in: also when there was none to remove (another copy of the app, which
    shares the Keychain, signed out) and when the Keychain could not be used. A failed
    revocation does not stop the removal; the outcome says which happened."""
    try:
        return _logout(server, keep_client)
    finally:
        _erase_copy(server)


def _logout(server: Server, keep_client: bool) -> Outcome:
    try:
        kept = keychain.read(server.name)
    except KeychainProblem as problem:
        return Outcome(False, f"{server.name} was not signed out: {problem}.")
    if kept is None or (keep_client and kept.tokens is None):
        return Outcome(True, f"{server.name} has no sign-in to remove.")
    revoked = _revoke(server, kept)
    try:
        if keep_client:
            keychain.write(server.name, keychain.SignIn(kept.client))
        else:
            keychain.delete(server.name)
    except KeychainProblem as problem:
        return Outcome(False, f"{server.name} was not signed out: {problem}.")
    removed = "its sign-in was removed from the Keychain"
    if keep_client:
        removed += ", its client kept for the next sign-in"
    return Outcome(True, f"{server.name} is signed out: {removed}; {revoked}.")


def _erase_copy(server: Server) -> None:
    """For the mail server, erase the copy of the mailbox (`mail_copy.erase`): it never
    outlives the sign-in it was read under, nor is read under another. Its writes are
    made only under the sign-in still kept, so this comes once the Keychain holds the
    new state."""
    if server.name == MAIL:
        mail_copy.erase()


def _revoke(server: Server, kept: keychain.SignIn) -> str:
    """Revoke the kept refresh token (else the access token) at the revocation address
    the service publishes; what happened, in plain words."""
    tokens = kept.tokens
    if tokens is None:
        return "there was no token to revoke"
    if tokens.refresh_token:
        data = {"token": tokens.refresh_token, "token_type_hint": "refresh_token"}
    else:
        data = {"token": tokens.access_token, "token_type_hint": "access_token"}
    data["client_id"] = kept.client.client_id
    if kept.client.client_secret:
        data["client_secret"] = kept.client.client_secret
    try:
        status = asyncio.run(_post_revocation(server.url, data))
    except httpx2.HTTPError:
        return "revoking it at the service failed (it could not be reached)"
    if status is None:
        return "the service publishes no way to revoke it"
    if status != 200:
        return f"revoking it at the service failed (status {status})"
    return "it was revoked at the service too"


async def _service(url: str, http: httpx2.AsyncClient | None = None) -> Any:
    """What the service that signs in for the server at `url` publishes about itself
    (its token and revocation addresses), found the way the toolkit's provider finds
    that service; None when it publishes nothing."""
    if http is None:
        timeout = httpx2.Timeout(REQUEST_SECONDS)
        async with create_mcp_http_client(timeout=timeout) as own:
            return await _service(url, own)
    service = None
    for address in build_protected_resource_metadata_discovery_urls(None, url):
        answer = await http.send(create_oauth_metadata_request(address))
        found = await handle_protected_resource_response(answer)
        if found is not None:
            service = str(found.authorization_servers[0])
            break
    for address in build_oauth_authorization_server_metadata_discovery_urls(
        service, url
    ):
        answer = await http.send(create_oauth_metadata_request(address))
        go_on, metadata = await handle_auth_metadata_response(answer)
        if not go_on:
            return None
        if metadata is not None:
            return metadata
    return None


async def _post_revocation(url: str, data: dict[str, str]) -> int | None:
    """Send `data` to the revocation address of the service that signs in for the
    server at `url`; the answer's status, or None when the service publishes no such
    address."""
    async with create_mcp_http_client(timeout=httpx2.Timeout(REQUEST_SECONDS)) as http:
        metadata = await _service(url, http)
        endpoint = None if metadata is None else metadata.revocation_endpoint
        if endpoint is None:
            return None
        answer = await http.post(str(endpoint), data=data)
        return answer.status_code
