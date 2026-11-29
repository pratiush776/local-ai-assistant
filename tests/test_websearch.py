"""The web tools in isolation: the two guards (privacy, SSRF), HTML->text extraction,
errors-as-results, and the citation (`.data` evidence) shape. All offline — the provider
seam is patched, so nothing here touches the network."""

from assistant.agent import websearch


# --- web_search --------------------------------------------------------------
def test_web_search_formats_hits_and_cites_urls(monkeypatch):
    monkeypatch.setattr(
        websearch,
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
    out = websearch.web_search("who made python")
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
    assert str(websearch.web_search("   ")).startswith("Error:")


def test_web_search_blocks_personal_query():
    out = websearch.web_search("emails from bob@acme.com")
    assert str(out).startswith("Error:")
    assert "personal" in str(out).lower()


def test_web_search_no_results_message(monkeypatch):
    monkeypatch.setattr(websearch, "_provider_search", lambda q, k: [])
    assert "No web results" in str(websearch.web_search("asdfqwerzxcv"))


def test_web_search_provider_failure_is_error(monkeypatch):
    def boom(q, k):
        raise RuntimeError("rate limited")

    monkeypatch.setattr(websearch, "_provider_search", boom)
    out = websearch.web_search("anything")
    assert str(out).startswith("Error:") and "rate limited" in str(out)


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
        assert str(websearch.web_fetch(bad)).startswith("Error:"), bad


def test_web_fetch_returns_text_and_cites_url(monkeypatch):
    monkeypatch.setattr(websearch, "_safe_url", lambda u: (True, ""))
    monkeypatch.setattr(websearch, "_provider_fetch", lambda u: "The page body.")
    out = websearch.web_fetch("https://example.com/post")
    assert str(out) == "The page body."
    assert out.data["evidence"][0].id == "https://example.com/post"
    assert out.data["evidence"][0].source == "web"


def test_web_fetch_empty_page_message(monkeypatch):
    monkeypatch.setattr(websearch, "_safe_url", lambda u: (True, ""))
    monkeypatch.setattr(websearch, "_provider_fetch", lambda u: "   ")
    assert "no readable text" in str(websearch.web_fetch("https://example.com"))


def test_web_fetch_provider_failure_is_error(monkeypatch):
    monkeypatch.setattr(websearch, "_safe_url", lambda u: (True, ""))

    def boom(u):
        raise TimeoutError("slow")

    monkeypatch.setattr(websearch, "_provider_fetch", boom)
    assert str(websearch.web_fetch("https://example.com")).startswith("Error:")


# --- HTML -> text ------------------------------------------------------------
def test_html_to_text_drops_chrome_keeps_content():
    html = (
        "<html><head><title>T</title><style>.x{}</style></head><body>"
        "<nav>Home About</nav><script>var a=1;</script>"
        "<h1>Title</h1><p>First paragraph.</p><p>Second paragraph.</p>"
        "<footer>copyright</footer></body></html>"
    )
    text = websearch._html_to_text(html)
    assert (
        "Title" in text and "First paragraph." in text and "Second paragraph." in text
    )
    assert "var a=1" not in text  # script dropped
    assert ".x{}" not in text  # style dropped
    assert "Home About" not in text  # nav dropped
    assert "copyright" not in text  # footer dropped
