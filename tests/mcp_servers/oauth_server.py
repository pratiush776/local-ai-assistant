"""A remote server behind an OAuth sign-in, for the door's sign-in tests.

It serves the tools of `tools_server` over Streamable HTTP at `/mcp`, but only to a
request with a bearer token it issued and that has not expired; any other gets 401 with
the address of its protected-resource metadata. It is its own sign-in service too, the
way Google's is for its servers: metadata, a sign-in page (`/authorize`, which a test
visits in place of a browser), a token address that checks the client secret and PKCE
and gives short-lived access tokens and a refresh token, and a revocation address.

It runs in the test's process on 127.0.0.1 (`start`, `stop`), so a test reads what it
was sent and changes what it holds.
"""

import base64
import hashlib
import secrets
import socket
import threading
import time
from urllib.parse import urlencode

import uvicorn
from mcp_servers.tools_server import server as tools
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


class OAuthServer:
    def __init__(self, *, access_seconds: int = 60) -> None:
        self.client_id = "assistant-test.apps.example"
        self.client_secret = "client-secret-" + secrets.token_urlsafe(16)
        self.access_seconds = access_seconds
        self.advertised_scopes = ["mail.read", "mail.send"]
        self.deny = False  # the person declines on the sign-in page
        self.open_unsigned = False  # a request with no sign-in at all is served
        self.slash = ""  # "/": the service is listed with a closing slash
        self.revoke_fails = False
        self.requests: list[tuple[str, str]] = []  # (method, path) of each request
        self.authorize_queries: list[dict] = []
        self.token_forms: list[dict] = []
        self.revoke_forms: list[dict] = []
        self.codes: dict[str, dict] = {}  # every code issued, used or not
        self.access_tokens: dict[str, float] = {}  # token: when it expires
        self.refresh_tokens: set[str] = set()  # the ones still good
        self.issued: list[str] = []  # every token and code given out
        self._mcp = tools.streamable_http_app()
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self.url = ""

    # ---------- running ----------

    def start(self) -> "OAuthServer":
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        config = uvicorn.Config(
            self, log_level="warning", access_log=False, timeout_graceful_shutdown=1
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(
            target=self._server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        self._thread.start()
        deadline = time.monotonic() + 10
        while not self._server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("the OAuth test server did not start")
            time.sleep(0.01)
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
            self._thread.join(timeout=5)

    def revoke_all(self) -> None:
        """Make every refresh token issued so far useless (as a person revoking access
        in their account would)."""
        self.refresh_tokens.clear()

    def mcp_requests(self) -> list[tuple[str, str]]:
        return [r for r in self.requests if r[1].startswith("/mcp")]

    # ---------- answering ----------

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self._mcp(scope, receive, send)  # the MCP app's lifespan
            return
        request = Request(scope, receive)
        path = request.url.path
        self.requests.append((request.method, path))
        if path.startswith("/mcp"):
            unsigned = "authorization" not in request.headers
            if self._bearer_ok(request) or (self.open_unsigned and unsigned):
                await self._mcp(scope, receive, send)
                return
            metadata = f"{self.url}/.well-known/oauth-protected-resource/mcp"
            response = Response(
                status_code=401,
                headers={"WWW-Authenticate": f'Bearer resource_metadata="{metadata}"'},
            )
        else:
            response = await self._service(request, path)
        await response(scope, receive, send)

    def _bearer_ok(self, request: Request) -> bool:
        given = request.headers.get("authorization", "")
        if not given.startswith("Bearer "):
            return False
        expires = self.access_tokens.get(given.removeprefix("Bearer "))
        return expires is not None and time.time() < expires

    async def _service(self, request: Request, path: str) -> Response:
        if path == "/.well-known/oauth-protected-resource/mcp":
            return JSONResponse(
                {
                    "resource": f"{self.url}/mcp",
                    "authorization_servers": [self.url + self.slash],
                    "scopes_supported": self.advertised_scopes,
                }
            )
        if path == "/.well-known/oauth-authorization-server":
            return JSONResponse(
                {
                    "issuer": self.url,
                    "authorization_endpoint": f"{self.url}/authorize",
                    "token_endpoint": f"{self.url}/signin/token",
                    "revocation_endpoint": f"{self.url}/revoke",
                    "response_types_supported": ["code"],
                    "code_challenge_methods_supported": ["S256"],
                    "token_endpoint_auth_methods_supported": ["client_secret_post"],
                    "authorization_response_iss_parameter_supported": True,
                }
            )
        if path == "/authorize" and request.method == "GET":
            return self._authorize(dict(request.query_params))
        # Not at "/token": a client that guesses the address instead of reading it from
        # the metadata finds nothing, as at Google, whose service is on another host.
        if path == "/signin/token" and request.method == "POST":
            return self._token(dict(await request.form()))
        if path == "/revoke" and request.method == "POST":
            return self._revoke(dict(await request.form()))
        return Response(status_code=404)

    def _authorize(self, query: dict) -> Response:
        self.authorize_queries.append(query)
        fits = (
            query.get("client_id") == self.client_id
            and query.get("response_type") == "code"
            and query.get("code_challenge_method") == "S256"
            and query.get("redirect_uri", "").startswith("http://127.0.0.1:")
        )
        if not fits:
            return Response("bad sign-in request", status_code=400)
        if self.deny:
            back = {"error": "access_denied", "state": query.get("state", "")}
        else:
            code = secrets.token_urlsafe(24)
            self.issued.append(code)
            self.codes[code] = {
                "challenge": query["code_challenge"],
                "redirect_uri": query["redirect_uri"],
                "scope": query.get("scope"),
            }
            back = {"code": code, "state": query.get("state", ""), "iss": self.url}
        return RedirectResponse(
            f"{query['redirect_uri']}?{urlencode(back)}", status_code=302
        )

    def _token(self, form: dict) -> Response:
        self.token_forms.append(form)
        known = (
            form.get("client_id") == self.client_id
            and form.get("client_secret") == self.client_secret
        )
        if not known:
            return JSONResponse({"error": "invalid_client"}, status_code=401)
        if form.get("grant_type") == "authorization_code":
            given = self.codes.pop(form.get("code", ""), None)
            good = (
                given is not None
                and form.get("redirect_uri") == given["redirect_uri"]
                and _challenge(form.get("code_verifier", "")) == given["challenge"]
            )
            if not good:
                return JSONResponse({"error": "invalid_grant"}, status_code=400)
            refresh = secrets.token_urlsafe(24)
            self.issued.append(refresh)
            self.refresh_tokens.add(refresh)
            return JSONResponse({**self._access(), "refresh_token": refresh})
        if form.get("grant_type") == "refresh_token":
            if form.get("refresh_token") not in self.refresh_tokens:
                return JSONResponse({"error": "invalid_grant"}, status_code=400)
            return JSONResponse(self._access())  # no new refresh token, as Google
        return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)

    def _access(self) -> dict:
        token = secrets.token_urlsafe(24)
        self.issued.append(token)
        self.access_tokens[token] = time.time() + self.access_seconds
        return {
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": self.access_seconds,
        }

    def _revoke(self, form: dict) -> Response:
        self.revoke_forms.append(form)
        if self.revoke_fails:
            return Response(status_code=503)
        self.refresh_tokens.discard(form.get("token"))
        self.access_tokens.pop(form.get("token"), None)
        return Response(status_code=200)
