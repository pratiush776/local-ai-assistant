"""Run both explicit research paths through the real fetch loop, entirely offline."""

import socket
from dataclasses import replace

import httpx
import pytest

from assistant.app_view import quoted
from assistant.today import public_study
from assistant.tools import web

URL = "https://first.test/start"
ARTICLE = "Rigid connections in steel frames resist lateral loads through bending."
TOPIC = public_study.Topic(
    "A practice topic",
    ("first query", "second query"),
    "rigid frames lateral loads",
    {"first.test": "First", "archive.test": "First", "second.test": "Second"},
    required_terms="rigid",
)


@pytest.fixture
def offline(monkeypatch):
    state = {"allowed": True, "hosts": [], "requests": [], "routes": {}}

    def lookup(host, port, **kwargs):
        state["hosts"].append(host)
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("93.184.216.34", port),
            )
        ]

    def handler(request):
        path = request.url.path
        state["requests"].append((request.headers["host"], path))
        if path == state.get("revoke_at"):
            state["allowed"] = False
        if redirect := state["routes"].get(path):
            return httpx.Response(302, headers={"Location": redirect})
        return httpx.Response(200, text=ARTICLE)

    client = httpx.Client
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: client(transport=httpx.MockTransport(handler), **kwargs),
    )
    monkeypatch.setattr(
        web,
        "_provider_search",
        lambda q, k: [{"title": "Public guide", "url": URL, "snippet": "Summary"}],
    )
    monkeypatch.setattr(web, "_extract_text", lambda html: html)
    monkeypatch.setattr(web, "_relevant", lambda text, query: text)
    return state


def test_prefer_reviewed_lesson_but_allow_relevant_new_publishers(offline, monkeypatch):
    other = "https://second.test/new"
    listed = "https://first.test/lesson"
    monkeypatch.setattr(
        web,
        "_provider_search",
        lambda q, k: [
            {"title": "Public lesson", "url": url, "snippet": "Summary"}
            for url in (URL, other)
        ],
    )
    topic = replace(TOPIC, reading_list=(listed,))
    assert len(public_study.read_topic(topic, lambda: True, lambda s: None)) == 2
    assert offline["requests"] == [("first.test", "/lesson"), ("second.test", "/new")]


def read(state):
    return public_study.read_topic(TOPIC, lambda: state["allowed"], lambda s: None)


@pytest.mark.parametrize(
    "target",
    [
        "https://second.test/article",  # approved separately, not the same publisher
        "https://unreviewed.test/article",
        "//unreviewed.test/article",
        "http://first.test/article",
        "https://first.test/unsafe?query=unreviewed",
    ],
)
def test_cross_publisher_or_disallowed_hop_never_reached(offline, target):
    offline["routes"] = {"/start": "/middle", "/middle": target}
    assert read(offline) == []
    assert offline["requests"] == [("first.test", "/start"), ("first.test", "/middle")]
    assert set(offline["hosts"]) == {"first.test"}


def test_relative_redirect_and_reviewed_alias_share_one_origin(offline):
    offline["routes"] = {"/start": "/middle", "/middle": "https://archive.test/article"}
    assert read(offline) == [public_study.Page("First", URL, [ARTICLE])]
    assert offline["requests"][-1] == ("archive.test", "/article")


@pytest.mark.parametrize("revoke", ["/start", "/middle", "/article"])
def test_revocation_on_any_hop_drops_the_read(offline, revoke):
    offline["routes"] = {"/start": "/middle", "/middle": "/article"}
    offline["revoke_at"] = revoke
    assert read(offline) == []
    assert offline["requests"][-1][1] == revoke


def test_study_grant_is_scoped_and_does_not_affect_normal_web_fetch(
    offline, monkeypatch
):
    monkeypatch.setitem(
        public_study.TOPICS, "frames", replace(TOPIC, required_terms="")
    )
    offline["routes"] = {"/start": "https://second.test/article"}
    assert public_study.collect("frames", lambda: True, lambda s: None) == []
    assert offline["requests"] == [("first.test", "/start")]
    assert str(web.web_fetch.run(URL)) == quoted(ARTICLE)
    assert offline["requests"][-1] == ("second.test", "/article")
