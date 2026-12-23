"""Web search + page reading: the assistant's window on the public web.

Two READ-ONLY tools the research agent reaches for when an answer is public or current
and NOT about the user's own files:
  web_search(query) -> ranked hits (title, url, snippet)
  web_fetch(url)    -> one page's main text, cleaned and length-capped

Both pull STRANGER-WRITTEN text into context, so they declare `outside_text`: a read
taints the run (every later sensitive action then carries the taint warning) and
the result is fenced as data at the model boundary. No new security machinery — the
email and knowledge channels already proved that boundary holds; the web is the same
shape, louder.

The PROVIDER sits behind one seam — `_provider_search` / `_provider_fetch` — built on the
free, no-account `ddgs` + `httpx` path for practice. Swapping to a production search API
that returns cleaner content (Tavily, Brave) is those two functions, not a refactor; a
paid provider is gated on the user's say-so (cost first), so nothing here reaches a paid
endpoint today.

Two guards live here, both content-blind:
  PRIVACY — `security.query_has_personal` refuses a query that carries an email address.
            In a chat, a request that would send something of the person's they did not
            say there asks them first (`security.web_warning`, in the turn loop).
  SSRF    — `_validated_get` resolves, validates AND PINS every hop (initial URL and each
            redirect): it dials the exact public IP it just checked (carrying the real Host
            header + TLS SNI), so a poisoned "read this URL" — or a public page that redirects
            inward, or a DNS-rebinding domain that flips its record between check and connect —
            cannot reach localhost or a cloud metadata endpoint. (`_safe_url` is a fast
            advisory pre-check for a clean error message; the pin is the real boundary.)
A tool body that can not do what was asked fails (`Failure`) with an "Error: ..."
message, which is exactly what the model needs to correct itself.
"""

import ipaddress
import os
import socket
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from typing import ClassVar
from urllib.parse import urljoin, urlparse

import httpx

from assistant import volatile
from assistant.agent import security
from assistant.app_view import quoted
from assistant.knowledge.evidence import Evidence
from assistant.tools.tool import Failure, Tool, ToolResult, numbering, tag, turn

_MAX_RESULTS = 5  # hits returned by one web_search
_ASKED_RESULTS = 10  # hits asked of the provider, so hits with a page address can fill
# The address line of a hit shown without a page address (the provider gave a bare path
# or nothing), in place of the link: the model can not open it.
NO_ADDRESS = "(no page address: this result cannot be opened)"
_MAX_FAILED_FETCHES = 3  # failed web_fetch calls in one turn before the next is refused
STOP_FETCHING = (
    "Not fetched: three pages already failed to load in this turn. Answer from what "
    "you have, or say which pages could not be loaded."
)
_FETCH_TIMEOUT = 15  # seconds for one page fetch
_MAX_REDIRECTS = 5  # redirect hops we follow (each re-validated against the SSRF guard)
_MAX_PAGE_BYTES = 2_000_000  # stop reading a page past this (a research page is small)
_MAX_TEXT_CHARS = 6000  # cap for the whole-page read when no focus query is given
_SOURCE_CHARS = (
    24000  # main text kept as material for focusing (ranked down to _FOCUS_CHARS)
)
_FOCUS_CHARS = 2400  # budget for the query-focused excerpt returned to the model
# A GENERIC client name — never the user's details (privacy): the server learns nothing
# personal from the header. Some sites refuse an empty UA, so we send a plain one.
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; assistant-bot/1.0)"}


# --- provider seam (free practice path; prod swaps these two functions) -------
# Some DDGS backends return only opaque /go paths. A research run requires
# actual URLs, and may not follow an intermediary to discover the destination.
_DIRECT_LINKS: ContextVar[bool] = ContextVar("direct_link_search", default=False)


def _provider_search(query: str, k: int) -> list[dict]:
    """Return up to `k` hits as normalised {title, url, snippet} dicts, each link as the
    engine gave it (which can be a bare path, not a page address). The free,
    no-account provider (`ddgs`, DuckDuckGo-backed). Lazy import so this module loads
    with no network and tests that patch this seam never touch `ddgs`."""
    from ddgs import DDGS

    with DDGS() as ddgs:
        backends = "duckduckgo,brave,bing,yahoo" if _DIRECT_LINKS.get() else "auto"
        if not _DIRECT_LINKS.get() and query.endswith(" news today"):
            # Broad text results tend to be section fronts without a date.
            # Use the provider's news index and check the returned timestamps.
            raw = ddgs.news(
                query.removesuffix(" news today"), max_results=k, timelimit="d"
            )
            return _recent_articles(raw, datetime.now(UTC))
        raw = ddgs.text(query, max_results=k, backend=backends)
    return [
        {
            "title": (r.get("title") or "").strip(),
            "url": (r.get("href") or r.get("url") or r.get("link") or "").strip(),
            "snippet": (r.get("body") or r.get("snippet") or "").strip(),
        }
        for r in raw
    ]


def _recent_articles(hits: list[dict], now: datetime) -> list[dict]:
    articles = []
    for hit in hits:
        try:
            published = datetime.fromisoformat(hit.get("date") or "")
        except (TypeError, ValueError):
            continue
        if published.tzinfo is None or not now - timedelta(days=1) <= published <= now:
            continue
        title = (hit.get("title") or "").strip()
        body = (hit.get("body") or "").strip()
        url = (hit.get("url") or "").strip()
        if title and body and _has_address(url):
            articles.append(
                {"title": title, "snippet": f"{published.date()} · {body}", "url": url}
            )
    return articles


_fetch_checks: ContextVar[tuple[Callable[[str], bool], ...]] = ContextVar(
    "fetch_checks", default=()
)


@contextmanager
def restrict_fetch(allowed: Callable[[str], bool]) -> Iterator[None]:
    """Narrow a synchronous page read to the caller's current permission.

    Kept out of the model's arguments. Each check stays local to this task
    and applies to the initial request and every resolved redirect target.
    """
    token = _fetch_checks.set((*_fetch_checks.get(), allowed))
    try:
        yield
    finally:
        _fetch_checks.reset(token)


def _validated_get(url: str, client: httpx.Client) -> bytes:
    """GET `url`, re-vetting and PINNING every hop: each request is dialed to a freshly
    validated public IP (carrying the original Host header, and TLS SNI for https), and
    redirects are followed MANUALLY so a public page cannot bounce the fetch to an internal
    address (localhost, a cloud metadata endpoint). Because we connect to the IP we just
    validated rather than re-resolving the hostname, there is no resolve-then-connect
    rebinding window. Returns the body bytes (capped); raises ValueError on an unsafe hop or
    too many hops. `client` must have follow_redirects=False."""
    for hop in range(_MAX_REDIRECTS + 1):
        # Check the full destination before resolving even its host.
        for allowed in _fetch_checks.get():
            if not allowed(url):
                raise ValueError("page outside the current research scope")
        pin, reason = _resolve_pin(url)
        if pin is None:
            # hop 0 is the initial URL (web_fetch already messaged it); hop > 0 is a redirect
            # target we refuse to follow inward.
            raise ValueError(reason if hop == 0 else f"unsafe redirect ({reason})")
        pinned = urlparse(url)._replace(netloc=_ip_netloc(pin.ip, pin.port)).geturl()
        headers = {"Host": pin.netloc}  # present the real host, not the dialed IP
        ext = {"sni_hostname": pin.host} if pin.scheme == "https" else {}
        with client.stream("GET", pinned, headers=headers, extensions=ext) as r:
            if r.is_redirect:
                # resolve the redirect against the HOSTNAME url (not the pinned IP url), so a
                # relative Location lands on the right site.
                url = urljoin(url, r.headers.get("location", ""))
                continue
            r.raise_for_status()
            chunks: list[bytes] = []
            total = 0
            for chunk in r.iter_bytes():
                chunks.append(chunk)
                total += len(chunk)
                if total >= _MAX_PAGE_BYTES:
                    break
            return b"".join(chunks)
    raise ValueError("too many redirects")


def _provider_fetch(url: str) -> str:
    """Fetch one page and return its MAIN text, cleaned and length-capped. The free path:
    `httpx` to fetch (redirects validated hop-by-hop, see `_validated_get`) + `trafilatura`
    to extract the article (dropping nav/ads/footers), with a dependency-free tag-strip as
    the fallback. A production provider (Tavily/Jina) returns the same clean content
    server-side; that is the provider swap."""
    with httpx.Client(
        headers=_HEADERS, timeout=_FETCH_TIMEOUT, follow_redirects=False
    ) as client:
        body = _validated_get(url, client)
    return _extract_text(body.decode("utf-8", errors="replace"))[:_SOURCE_CHARS]


def _relevant(text: str, query: str) -> str:
    """Reduce a fetched page to the passages most relevant to `query`, reusing the shared
    embedding model so only the answer-bearing part enters the model's context. Best-effort:
    if focusing is unavailable (e.g. the embedder is down), fall back to the page head."""
    try:
        from assistant.knowledge import rag  # lazy: don't load rag at module import

        focused = rag.focus(query, text, budget_chars=_FOCUS_CHARS)
    except Exception:  # noqa: BLE001 — focusing is best-effort; degrade to truncation
        return text[:_MAX_TEXT_CHARS]
    return focused or text[:_MAX_TEXT_CHARS]


# --- HTML -> text ------------------------------------------------------------
def _extract_text(html: str) -> str:
    """Main-content extraction: trafilatura drops site chrome (nav/ads/footers) and returns
    the article as markdown — the standard 'web page -> clean text for an LLM', and the
    reason we do NOT use docling here (docling is a document converter; it keeps the web
    chrome). trafilatura returns nothing for a page with no identifiable article (a search
    page, a stub), so there we fall back to the dependency-free tag strip below. Lazy import
    keeps module load (and startup) cheap — it only pays the cost when a fetch happens."""
    import trafilatura

    extracted = trafilatura.extract(html, output_format="markdown", include_links=False)
    return extracted or _html_to_text(html)


class _TextExtractor(HTMLParser):
    """Collect visible text, dropping script/style/etc. and breaking blocks onto lines."""

    # The FALLBACK strip (used only when trafilatura finds no article). script/style never
    # render; nav/header/footer/aside/form are site chrome — dropping them keeps the capped
    # text closer to real content than a raw tag strip would.
    _DROP: ClassVar[set[str]] = {
        "script", "style", "noscript", "template", "svg", "head",
        "nav", "header", "footer", "aside", "form", "button",
    }  # fmt: skip
    _BLOCK: ClassVar[set[str]] = {
        "p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section",
    }  # fmt: skip

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._drop = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in self._DROP:
            self._drop += 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._DROP and self._drop:
            self._drop -= 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._drop:
            self.parts.append(data)


def _html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    text = "".join(parser.parts)
    # collapse runs of blank space/lines so the capped text carries real content
    lines = [ln.strip() for ln in text.splitlines()]
    out: list[str] = []
    for ln in lines:
        if ln or (out and out[-1]):
            out.append(ln)
    return "\n".join(out).strip()


# --- SSRF guard --------------------------------------------------------------
@dataclass(frozen=True)
class _Pin:
    """A vetted connection target: the host to present (Host header + TLS SNI) and the exact
    public IP we validated and will dial. Connecting to `ip` (not re-resolving `host`) is what
    makes the address we CHECKED the address we CONNECT to."""

    host: str
    ip: str
    port: int | None
    scheme: str
    netloc: str


def _resolve_pin(url: str) -> tuple[_Pin | None, str]:
    """Allow only a PUBLIC http(s) address, and return the exact IP to connect to. Resolves
    the host and refuses if ANY resolved address is non-global (loopback, private, link-local
    — which includes the cloud metadata endpoint). Returning the validated IP lets the caller
    dial THAT address, closing the resolve-then-connect (DNS-rebinding) gap a hostname handed
    to the HTTP client would reopen."""
    try:
        p = urlparse(url)
    except ValueError:
        return None, "malformed URL"
    if p.scheme not in ("http", "https"):
        return None, "only public http(s) URLs can be fetched"
    host = p.hostname
    if not host:
        return None, "URL has no host"
    port = p.port or (443 if p.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except OSError as e:
        return None, f"could not resolve host ({e})"
    ips = [info[4][0] for info in infos]
    for ip in ips:
        if not ipaddress.ip_address(ip).is_global:
            return None, "refusing to fetch a non-public (internal) address"
    return _Pin(host=host, ip=ips[0], port=p.port, scheme=p.scheme, netloc=p.netloc), ""


def _safe_url(url: str) -> tuple[bool, str]:
    """Fast, advisory pre-check for web_fetch's early, clear error message. The AUTHORITATIVE
    SSRF boundary is the per-hop resolve-and-pin in `_validated_get`, which dials the exact IP
    it validated; this just rejects an obviously-bad URL before a client is even opened."""
    pin, reason = _resolve_pin(url)
    return pin is not None, reason


def _ip_netloc(ip: str, port: int | None) -> str:
    """Build a netloc that dials `ip` directly (bracketing IPv6), keeping any explicit port."""
    host = f"[{ip}]" if ":" in ip else ip
    return f"{host}:{port}" if port else host


def _has_address(url: str) -> bool:
    """A usable provider link, without credentials or a local address.

    Check syntax without opening the link or resolving a host. An actual
    web_fetch still performs its own per-hop validation.
    """
    if (
        not isinstance(url, str)
        or not url.isprintable()
        or any(c.isspace() or c in '<>"\\\\' for c in url)
    ):
        return False
    try:
        p = urlparse(url)
        host = (p.hostname or "").rstrip(".")
        if (
            p.scheme not in ("http", "https")
            or p.username is not None
            or not host
            or host == "localhost"
            or host.endswith((".localhost", ".local"))
            or p.port == 0
        ):
            return False
    except ValueError:
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return True  # A domain name, not a literal address.


# Failed web_fetch calls of each chat's latest turn that had one, as {thread_id:
# (turn_id, failed fetches)}: one entry per chat, replaced by a later turn's first.
_failed_fetches: dict[str, tuple[str, int]] = {}


def _failures() -> dict[str, tuple[str, int]]:
    private = volatile.current.get()
    return private.failed_fetches if private else _failed_fetches


def _failed_in_turn(place: tuple[str, str]) -> int:
    """How many web_fetch calls have failed in the turn `place` (``(thread_id,
    turn_id)``)."""
    thread_id, turn_id = place
    seen = _failures().get(thread_id)
    return seen[1] if seen is not None and seen[0] == turn_id else 0


def _ask_provider(query: str, k: int) -> tuple[list[dict], Exception | None]:
    """One `_provider_search` call: its hits, or no hits and the error it raised."""
    try:
        return _provider_search(query, k), None
    except Exception as e:  # noqa: BLE001 — kept and raised by _web_search if no hits
        return [], e


def _distinct(hits: list[dict]) -> list[dict]:
    """`hits` in order, each kept once: a hit with an address is the same as an earlier
    one with that address, a hit without one the same as an earlier one without one
    under that title."""
    seen: set[tuple[bool, str]] = set()
    kept = []
    for h in hits:
        url = h.get("url") or ""
        key = (True, url) if _has_address(url) else (False, h.get("title") or "")
        if key not in seen:
            seen.add(key)
            kept.append(h)
    return kept


# --- tool bodies -------------------------------------------------------------
def _require_web() -> None:
    # Some search providers use a native client outside Python's socket hooks.
    if os.environ.get("ASSISTANT_OFFLINE") == "1":
        raise Failure("Error: live web access is off in this session.")


def _web_search(query: str, k: int = _MAX_RESULTS) -> ToolResult:
    return _search(query, k, allowed=lambda: True)


def search_if_allowed(query: str, *, allowed: Callable[[], bool]) -> ToolResult:
    """Bounded research uses only backends returning direct links."""
    token = _DIRECT_LINKS.set(True)
    try:
        return _search(query, _MAX_RESULTS, allowed=allowed)
    finally:
        _DIRECT_LINKS.reset(token)


def _search(query: str, k: int, allowed: Callable[[], bool]) -> ToolResult:
    """Search the public web; return up to `k` ranked hits as text, plus their URLs as
    citable evidence on the `.data` channel (same shape as search_knowledge). Hits with
    a page address come first, in the provider's order, each after its page's source tag
    (`tag`); a hit without one only fills up to `k`, with no tag, its address line
    `NO_ADDRESS`, and is not evidence. Outside a turn every hit is after its place in
    the list (``[3]``).

    A provider call that fails, finds nothing, or finds no hit with an address is
    followed by one more call with the same query (the provider picks its engines per
    call, so a second call often brings other hits): the second call's hits come after
    the first's, and each hit of the two calls is shown once (same address, or same
    title for a hit without one). With no hits at all, the failure is the last call's
    error; with no hits and no error, "No web results"."""
    _require_web()
    q = (query or "").strip()
    if not q:
        raise Failure("Error: empty search query")
    if security.query_has_personal(q):
        raise Failure(
            "Error: the search query contains a personal identifier (e.g. an email "
            "address). Rephrase it without personal details — a query is sent to an "
            "outside search engine, so nothing personal may go in it."
        )
    asked = max(k, _ASKED_RESULTS)
    # A scheduled search can lose its grant between provider attempts.
    if not allowed():
        raise Failure("Error: search permission changed.")
    hits, error = _ask_provider(q, asked)
    if not any(_has_address(h.get("url") or "") for h in hits):
        if not allowed():
            raise Failure("Error: search permission changed.")
        more, more_error = _ask_provider(q, asked)
        error = more_error or error
        hits = _distinct([*hits, *more])
    if not hits:
        if error is not None:
            raise Failure(f"Error: web search failed ({error}).") from error
        return ToolResult(f"No web results for {q!r}.")
    addressed = [h for h in hits if _has_address(h.get("url") or "")]
    unaddressed = [h for h in hits if not _has_address(h.get("url") or "")]
    numbered = numbering()
    lines, ev = [], []
    for i, h in enumerate([*addressed, *unaddressed][:k]):
        title = h.get("title") or "(untitled)"
        url = h.get("url") or ""
        snippet = h.get("snippet") or ""
        if not _has_address(url):
            head = "" if numbered else f"[{i + 1}]\n"
            lines.append(f"{head}{quoted(title)}\n{NO_ADDRESS}\n{quoted(snippet)}")
            continue
        head = tag(url) or f"[{i + 1}]"
        lines.append(f"{head}\n{quoted(title)}\n{url}\n{quoted(snippet)}")
        ev.append(
            Evidence(
                id=url,
                text=f"{title} — {snippet}",
                score=round(1.0 - i * 0.05, 3),
                source="web",
                title=title,
            )
        )
    return ToolResult("\n\n".join(lines), data={"evidence": ev})


def _web_fetch(url: str, query: str = "") -> ToolResult:
    """Read one page's main text by URL (e.g. a web_search result) when the snippet is not
    enough. `query` (what you want from the page) focuses the result on the most relevant
    passages, keeping the model's context small; omit it to read the page head. The URL
    becomes citable evidence on the `.data` channel, and the text starts with the page's
    source tag (`tag`; none outside a turn).

    In a turn (`turn`), once `_MAX_FAILED_FETCHES` fetches have failed (`Failure`) in
    it, a further fetch is not tried: it fails with `STOP_FETCHING`. Outside a turn
    every fetch is tried."""
    place = turn()
    if place is None:
        return _fetch(url, query)
    if _failed_in_turn(place) >= _MAX_FAILED_FETCHES:
        raise Failure(STOP_FETCHING)
    try:
        return _fetch(url, query)
    except Failure:
        _failures()[place[0]] = (place[1], _failed_in_turn(place) + 1)
        raise


def _fetch(url: str, query: str) -> ToolResult:
    """`_web_fetch`'s fetch of one page, its failures `Failure`s."""
    _require_web()
    u = (url or "").strip()
    ok, reason = _safe_url(u)
    if not ok:
        raise Failure(f"Error: {reason}")
    try:
        text = _provider_fetch(u)
    except Exception as e:  # any fetch/parse failure is the tool's failure
        raise Failure(f"Error: could not fetch the page ({e}).") from e
    if not text.strip():
        return ToolResult(f"The page at {u} had no readable text.")
    q = (query or "").strip()
    text = _relevant(text, q) if q else text[:_MAX_TEXT_CHARS]
    ev = [Evidence(id=u, text=text, score=1.0, source="web")]
    tagged = tag(u)
    said = quoted(text)
    return ToolResult(
        said if tagged is None else f"{tagged}\n{said}", data={"evidence": ev}
    )


web_search = Tool(
    name="web_search",
    description="Search the public web for ranked results (title, URL, "
    "snippet). Use for outside-world facts — news, prices, public info, how "
    "things work — NOT the user's own files/calendar/email (use search_knowledge "
    "for those). Cite the number of the page you rely on.",
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "What to search the public web for.",
            }
        },
        "required": ["query"],
    },
    run=_web_search,
    asks=False,
    outside_text=True,
)

web_fetch = Tool(
    name="web_fetch",
    description="Read a public web page's main text by URL (e.g. a web_search "
    "result) when the snippet isn't enough. Pass `query` (what you want) so only "
    "the relevant passages return. Cite the number of the page you rely on.",
    parameters={
        "type": "object",
        "properties": {
            "url": {
                "type": "string",
                "description": "The full http(s) URL of the page to read.",
            },
            "query": {
                "type": "string",
                "description": "What you want from this page — it is reduced to the "
                "passages most relevant to this. Omit to read the page from the top.",
            },
        },
        "required": ["url"],
    },
    run=_web_fetch,
    asks=False,
    outside_text=True,
)
