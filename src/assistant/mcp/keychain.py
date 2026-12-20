"""What a server's sign-in holds, kept in the macOS Keychain (through `keyring`).

One item per server: the service `SERVICE`, the account the server's name, and the
value one JSON text with the OAuth client (its id and secret), the tokens once signed
in, and the wall-clock time the access token expires. Nothing of it is ever written to
the settings, a log or a message.

`Storage` is the toolkit's token storage over one server's item. A Keychain that can not
be used raises `KeychainProblem`, its message the plain sentence.
"""

import asyncio
import json
import threading
from copy import deepcopy
from dataclasses import dataclass

import keyring
from keyring.errors import KeyringError, KeyringLocked, PasswordDeleteError
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from mcp.shared.auth_utils import calculate_token_expiry
from pydantic import ValidationError

DEFAULT_SERVICE = "assistant-connections"
SERVICE = DEFAULT_SERVICE
# A background token refresh must not overtake a sign-out or a new sign-in
# between checking the saved item and replacing it in this process.
_WRITING = threading.RLock()


class KeychainProblem(Exception):
    """The Keychain could not be used. Its message is the sentence, in plain words."""


@dataclass(frozen=True)
class SignIn:
    """One server's item: the client, and the tokens once signed in."""

    client: OAuthClientInformationFull
    tokens: OAuthToken | None = None
    expires_at: float | None = None  # when the access token expires, wall clock


def _problem(exc: KeyringError) -> KeychainProblem:
    if isinstance(exc, KeyringLocked):
        return KeychainProblem("the Keychain is locked")
    return KeychainProblem("the Keychain could not be used")


def read(name: str) -> SignIn | None:
    """The item of the server `name`, or None when there is none."""
    return _read(SERVICE, name)


def previous_client(name: str) -> tuple[str, str] | None:
    """A previous launcher's client, only at the user's request. Never reuse tokens."""
    if SERVICE == DEFAULT_SERVICE:
        return None
    kept = _read(DEFAULT_SERVICE, name)
    if kept and kept.client.client_id and kept.client.client_secret:
        return kept.client.client_id, kept.client.client_secret
    return None


def _read(service: str, name: str) -> SignIn | None:
    try:
        text = keyring.get_password(service, name)
    except KeyringError as exc:
        raise _problem(exc) from None
    if text is None:
        return None
    try:
        data = json.loads(text)
        tokens = data.get("tokens")
        return SignIn(
            client=OAuthClientInformationFull.model_validate(data["client"]),
            tokens=None if tokens is None else OAuthToken.model_validate(tokens),
            expires_at=data.get("expires_at"),
        )
    except (ValueError, KeyError, TypeError, AttributeError, ValidationError):
        raise KeychainProblem(
            f"the sign-in kept for {name} in the Keychain can not be read"
        ) from None


def write(name: str, sign_in: SignIn) -> None:
    """Keep `sign_in` as the item of the server `name`, in place of any earlier one."""
    tokens = sign_in.tokens
    text = json.dumps(
        {
            "client": sign_in.client.model_dump(mode="json", exclude_none=True),
            "tokens": None
            if tokens is None
            else tokens.model_dump(mode="json", exclude_none=True),
            "expires_at": sign_in.expires_at,
        }
    )
    try:
        with _WRITING:
            keyring.set_password(SERVICE, name, text)
    except KeyringError as exc:
        raise _problem(exc) from None


def delete(name: str) -> bool:
    """Remove the item of the server `name`; False when there was none."""
    try:
        with _WRITING:
            keyring.delete_password(SERVICE, name)
    except PasswordDeleteError:
        return False
    except KeyringError as exc:
        raise _problem(exc) from None
    return True


def signed_in(name: str) -> bool:
    """Whether the server `name` has a client and tokens kept."""
    found = read(name)
    return found is not None and found.tokens is not None


def granted(sign_in: SignIn | None) -> frozenset[str]:
    """The scopes the tokens of `sign_in` grant, as the token names them; empty when
    nothing is kept or the token names none."""
    if sign_in is None or sign_in.tokens is None or not sign_in.tokens.scope:
        return frozenset()
    return frozenset(sign_in.tokens.scope.split())


class Storage:
    """The toolkit's token storage (`TokenStorage`) over the item of one server. The
    Keychain is read and written off the event loop."""

    def __init__(self, name: str) -> None:
        self.name = name
        self._loaded = False
        self._expected: SignIn | None = None

    def _current(self) -> SignIn | None:
        # A provider belongs to one connection. A new connection gets new
        # storage. A late response to an old refresh cannot replace either
        # the new sign-in or the signed-out client.
        found = read(self.name)
        if self._loaded and found != self._expected:
            raise KeychainProblem("the sign-in changed")
        self._loaded = True
        self._expected = deepcopy(found)
        return found

    async def _read(self) -> SignIn | None:
        return await asyncio.to_thread(self._current)

    def _replace(self, kept: SignIn) -> None:
        with _WRITING:
            self._current()
            write(self.name, kept)
            self._expected = deepcopy(kept)

    async def get_tokens(self) -> OAuthToken | None:
        found = await self._read()
        return None if found is None else found.tokens

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        found = await self._read()
        return None if found is None else found.client

    async def expires_at(self) -> float | None:
        """When the kept access token expires (wall clock), or None when unknown."""
        found = await self._read()
        return None if found is None else found.expires_at

    async def set_tokens(self, tokens: OAuthToken) -> None:
        found = await self._read()
        if found is None:
            raise KeychainProblem(f"no client is kept for {self.name} in the Keychain")
        kept = SignIn(found.client, tokens, calculate_token_expiry(tokens.expires_in))
        await asyncio.to_thread(self._replace, kept)

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        found = await self._read()
        tokens = None if found is None else found.tokens
        expires_at = None if found is None else found.expires_at
        await asyncio.to_thread(self._replace, SignIn(client_info, tokens, expires_at))
