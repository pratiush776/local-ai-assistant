"""The per-launch secret in front of the app: only a window given the secret is served.

Listening on the loopback address keeps other machines out, and `app.LocalOnly` keeps
other websites out; neither keeps out another program on this Mac. So each launch makes
a secret, and every request must carry it in the cookie `COOKIE`. The Mac app's window
is given the cookie by its shell. A start in the browser (`python -m assistant.api`)
opens `OPEN_PATH` with the secret in its address once, and gets the cookie there."""

import secrets
from urllib.parse import parse_qs

from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

COOKIE = "splash_window"
OPEN_PATH = "/open"
OPENED = "/today"  # where the browser goes once it holds the cookie


class WindowOnly:
    """Refuse (403) every request whose cookie `COOKIE` is not `token`. With `opens`
    (the browser start only), one way in: a GET of `OPEN_PATH` whose ``k`` is the
    token answers 303 to `OPENED` and sets the cookie (HttpOnly, SameSite=Strict, for
    the whole app); any other request there is refused."""

    def __init__(self, app: ASGIApp, token: str, *, opens: bool = False) -> None:
        self.app = app
        self.token = token
        self.opens = opens

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            if self.opens and scope["path"] == OPEN_PATH:
                await self._open(scope)(scope, receive, send)
                return
            if not self._holds(Request(scope).cookies.get(COOKIE, "")):
                await Response(status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)

    def _holds(self, value: str) -> bool:
        return secrets.compare_digest(value.encode(), self.token.encode())

    def _open(self, scope: Scope) -> Response:
        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        given = query.get("k", [""])
        if scope["method"] != "GET" or len(given) != 1 or not self._holds(given[0]):
            return Response(status_code=403)
        return Response(
            status_code=303,
            headers={
                "location": OPENED,
                "set-cookie": (
                    f"{COOKIE}={self.token}; Path=/; HttpOnly; SameSite=Strict"
                ),
            },
        )
