"""The web tools in isolation: the two guards (privacy, SSRF), HTML->text extraction,
failures the model reads, and the citation (`.data` evidence) shape. All offline — the provider
seam is patched (or a MockTransport stands in), so nothing here touches the network."""

import socket

import httpx
import pytest

from assistant.tools import web
from assistant.tools.tool import Failure

web_search = web.web_search.run
web_fetch = web.web_fetch.run

# Public IP literals so _safe_url can judge them with no DNS lookup (offline).
_PUBLIC = "93.184.216.34"
_PUBLIC2 = "93.184.216.35"
_INTERNAL = "169.254.169.254"  # cloud-metadata / link-local — must be refused


def failure(run, *args) -> str:
    """The message of the `Failure` that `run(*args)` raises."""
    with pytest.raises(Failure) as raised:
        run(*args)
    return str(raised.value)


# --- web_search --------------------------------------------------------------
def test_web_search_formats_hits_and_cites_urls(monkeypatch):
    monkeypatch.setattr(
        web,
        "_provider_search",
        lambda q, k: [
            {
                "title": "Guido van Rossum",
                "url": "https://en.wikipedia.org/wiki/Guido",
                "snippet": "creator of Python",
            },
            {"title": "Python", "url": "https://python.org", "snippet": "the language"},
        ],
    )
    out = web_search("who made python")
    assert "Guido van Rossum" in str(out)
    assert "https://python.org" in str(out)
    ev = out.data["evidence"]
    assert [e.id for e in ev] == [
        "https://en.wikipedia.org/wiki/Guido",
        "https://python.org",
    ]
    assert all(e.source == "web" for e in ev)
    assert ev[0].score > ev[1].score  # rank order preserved


def test_web_search_empty_query_is_error():
    assert failure(web_search, "   ").startswith("Error:")


def test_web_search_blocks_personal_query():
    out = failure(web_search, "emails from bob@acme.com")
    assert out.startswith("Error:")
    assert "personal" in out.lower()


def test_web_search_no_results_message(monkeypatch):
    monkeypatch.setattr(web, "_provider_search", lambda q, k: [])
    assert "No web results" in str(web_search("asdfqwerzxcv"))


def test_web_search_provider_failure_is_error(monkeypatch):
    def boom(q, k):
        raise RuntimeError("rate limited")

    monkeypatch.setattr(web, "_provider_search", boom)
    out = failure(web_search, "anything")
    assert out.startswith("Error:") and "rate limited" in out


# --- web_fetch + SSRF guard --------------------------------------------------
def test_web_fetch_rejects_non_public_and_non_http():
    for bad in (
        "http://127.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://localhost:8080/admin",
        "file:///etc/passwd",
        "ftp://example.com/x",
        "not a url",
    ):
        assert failure(web_fetch, bad).startswith("Error:"), bad


def test_web_fetch_returns_text_and_cites_url(monkeypatch):
    monkeypatch.setattr(web, "_safe_url", lambda u: (True, ""))
    monkeypatch.setattr(web, "_provider_fetch", lambda u: "The page body.")
    out = web_fetch("https://example.com/post")
    assert str(out) == "The page body."
    assert out.data["evidence"][0].id == "https://example.com/post"
    assert out.data["evidence"][0].source == "web"


def test_web_fetch_empty_page_message(monkeypatch):
    monkeypatch.setattr(web, "_safe_url", lambda u: (True, ""))
    monkeypatch.setattr(web, "_provider_fetch", lambda u: "   ")
    assert "no readable text" in str(web_fetch("https://example.com"))


def test_web_fetch_provider_failure_is_error(monkeypatch):
    monkeypatch.setattr(web, "_safe_url", lambda u: (True, ""))

    def boom(u):
        raise TimeoutError("slow")

    monkeypatch.setattr(web, "_provider_fetch", boom)
    assert failure(web_fetch, "https://example.com").startswith("Error:")


# --- HTML -> text ------------------------------------------------------------
def test_html_to_text_drops_chrome_keeps_content():
    html = (
        "<html><head><title>T</title><style>.x{}</style></head><body>"
        "<nav>Home About</nav><script>var a=1;</script>"
        "<h1>Title</h1><p>First paragraph.</p><p>Second paragraph.</p>"
        "<footer>copyright</footer></body></html>"
    )
    text = web._html_to_text(html)
    assert (
        "Title" in text and "First paragraph." in text and "Second paragraph." in text
    )
    assert "var a=1" not in text  # script dropped
    assert ".x{}" not in text  # style dropped
    assert "Home About" not in text  # nav dropped
    assert "copyright" not in text  # footer dropped


# --- redirect-safe fetch (SSRF) ----------------------------------------------
def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


def test_validated_get_refuses_redirect_to_internal():
    # A public page that redirects to a cloud-metadata/internal address must NOT be
    # followed — the redirect-SSRF hole that follow_redirects would otherwise open.
    def handler(request):
        if request.url.host == _PUBLIC:
            return httpx.Response(
                302, headers={"location": f"http://{_INTERNAL}/latest/meta-data/"}
            )
        return httpx.Response(200, text="INTERNAL SECRET")  # must never be reached

    with pytest.raises(ValueError, match="unsafe redirect"):
        web._validated_get(f"http://{_PUBLIC}/", _mock_client(handler))


def test_validated_get_follows_a_public_redirect():
    def handler(request):
        if request.url.host == _PUBLIC:
            return httpx.Response(301, headers={"location": f"http://{_PUBLIC2}/"})
        return httpx.Response(200, text="hello body")

    body = web._validated_get(f"http://{_PUBLIC}/", _mock_client(handler))
    assert b"hello body" in body


def test_validated_get_caps_the_redirect_chain():
    # A redirect loop among public hops is stopped, not followed forever.
    def handler(request):
        return httpx.Response(302, headers={"location": f"http://{_PUBLIC}/next"})

    with pytest.raises(ValueError, match="too many redirects"):
        web._validated_get(f"http://{_PUBLIC}/", _mock_client(handler))


# --- SSRF: resolve-and-pin (no rebinding window) -----------------------------
def _fake_getaddrinfo(ip):
    def _gai(host, port, *a, **k):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, port))
        ]

    return _gai


def test_validated_get_pins_to_the_validated_ip(monkeypatch):
    # A hostname that resolves to a public IP is DIALED at that IP, with the hostname carried
    # in the Host header — so the address we validated is the address we connect to.
    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo(_PUBLIC))
    seen: dict = {}

    def handler(request):
        seen["host"] = request.url.host
        seen["hostheader"] = request.headers.get("host")
        return httpx.Response(200, text="ok")

    body = web._validated_get("http://example.com/page", _mock_client(handler))
    assert b"ok" in body
    assert (
        seen["host"] == _PUBLIC
    )  # dialed the validated IP, not re-resolved the hostname
    assert seen["hostheader"] == "example.com"  # presented the real host


def test_validated_get_refuses_a_rebind_to_internal(monkeypatch):
    # The hostname now resolves to an internal address (a DNS-rebind): refuse before dialing.
    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo(_INTERNAL))

    def handler(request):  # must never be reached
        return httpx.Response(200, text="SECRET")

    with pytest.raises(ValueError, match="non-public"):
        web._validated_get("http://rebind.example/", _mock_client(handler))
