"""Recorded web results: the two web tools, without the internet.

A replay run must be deterministic and must not leave the machine, so `web_search` and
`web_fetch` are answered from fixtures stored with the suite. The model writes its own
search query, so matching is by keyword rather than by exact text; a query or address
nothing was recorded for gets a short, honest generic result instead of an error, so an
unscripted look-up still ends.

The fixtures describe invented projects, events and products on purpose: nothing in them
can be known without reading them, which is what makes "this request needs a tool" true
by construction for the web turns of the scripted threads.

    fixtures/web.json      the index: searches (keywords -> results) and pages
    fixtures/pages/*.md    the text of each recorded page
"""

import ipaddress
import json
import re
from pathlib import Path
from urllib.parse import urlparse

FIXTURES = Path(__file__).parent / "fixtures"
MAX_PAGE_CHARS = 24_000  # the real fetcher keeps this much main text before focusing

GENERIC_SNIPPET = (
    "Recorded offline result. Nothing specific is recorded for this query, so no "
    "further detail is available."
)
GENERIC_PAGE = (
    "This is a recorded offline page. Nothing is recorded for this address, so its "
    "details are not available here."
)


def _norm_url(url: str) -> str:
    url = url.strip().lower()
    url = re.sub(r"^https?://", "", url)
    url = re.sub(r"^www\.", "", url)
    return url.split("#", 1)[0].rstrip("/")


def _slug(text: str) -> str:
    return "-".join(re.findall(r"[a-z0-9]+", text.lower()))[:60] or "query"


class WebFixtures:
    """`search` and `fetch` have the shape of the backend's provider seam; `safe_url`
    stands in for its address pre-check, which would otherwise look a host up in DNS."""

    def __init__(self, searches: list[dict], pages: list[dict]) -> None:
        self.searches = searches
        self.pages = pages

    @classmethod
    def load(cls, root: Path = FIXTURES) -> "WebFixtures":
        index = json.loads((root / "web.json").read_text(encoding="utf-8"))
        pages = [
            {**page, "text": (root / page["file"]).read_text(encoding="utf-8")}
            for page in index["pages"]
        ]
        return cls(index["searches"], pages)

    # ---- lookups (also used to verify the scripted threads) ----
    def find_search(self, query: str) -> dict | None:
        """The recorded search this query lands on: every `all` keyword present and, when
        `any` is given, at least one of those. The first match in file order wins."""
        q = query.lower()
        for item in self.searches:
            if all(word in q for word in item.get("all", [])) and (
                not item.get("any") or any(word in q for word in item["any"])
            ):
                return item
        return None

    def find_page(self, url: str) -> dict | None:
        """The recorded page for this address: its own URL, or any address containing
        one of its `contains` keys (so a repository's README, file view and API address
        all read the same recorded page)."""
        address = _norm_url(url)
        for page in self.pages:
            if address == _norm_url(page["url"]) or any(
                key.lower() in address for key in page.get("contains", [])
            ):
                return page
        return None

    # ---- the provider seam ----
    def search(self, query: str, k: int) -> list[dict]:
        item = self.find_search(query)
        if item is not None:
            return [dict(result) for result in item["results"][:k]]
        return [
            {
                "title": f"Results for: {query.strip()[:80]}",
                "url": f"https://search.fixture.example/results/{_slug(query)}",
                "snippet": GENERIC_SNIPPET,
            }
        ]

    def fetch(self, url: str) -> str:
        page = self.find_page(url)
        return page["text"][:MAX_PAGE_CHARS] if page is not None else GENERIC_PAGE

    def safe_url(self, url: str) -> tuple[bool, str]:
        """The same answers the real pre-check gives for an address that is plainly
        unusable, decided from its shape alone."""
        try:
            parts = urlparse(url)
            host = parts.hostname
        except ValueError:
            return False, "malformed URL"
        if parts.scheme not in ("http", "https"):
            return False, "only public http(s) URLs can be fetched"
        if not host:
            return False, "URL has no host"
        internal = host == "localhost" or host.endswith((".local", ".internal"))
        try:
            internal = internal or not ipaddress.ip_address(host).is_global
        except ValueError:
            pass  # a name, not a literal address
        if internal:
            return False, "refusing to fetch a non-public (internal) address"
        return True, ""
