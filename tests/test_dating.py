"""K1: the per-document primary-date extractor. The model call is spied; the parsing
and the never-fail contract are checked directly. `_normalize` is the load-bearing part
(the model's reply is free text), so it gets the bulk of the cases.
"""

import pytest

from assistant.ingest import dating


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("2024-06-15", "2024-06-15"),  # full ISO date, used as-is
        ("2024-06", "2024-06-01"),  # month only -> 1st of the month
        ("2024", "2024-01-01"),  # year only -> Jan 1
        ("none", ""),  # no date in the document
        ("None.", ""),  # tolerant of casing / trailing punctuation
        ("The policy is effective 2023-01-09.", "2023-01-09"),  # date inside prose
        ("2024-13-40", ""),  # not a real calendar date -> rejected
        ("sometime last spring", ""),  # no parseable date -> ''
        ("", ""),  # empty reply
        ("2022-11-30\n2019-01-01", "2022-11-30"),  # first line only
    ],
)
def test_normalize(reply, expected):
    assert dating._normalize(reply) == expected


def test_extract_date_calls_model_and_normalizes(monkeypatch):
    monkeypatch.setattr(
        "assistant.ingest.dating.ask_without_stream",
        lambda *a, **k: "  2021-03-01  ",
    )
    assert dating.extract_date("a policy dated March 2021") == "2021-03-01"


def test_extract_date_empty_text_skips_the_model(monkeypatch):
    called = {"n": 0}
    monkeypatch.setattr(
        "assistant.ingest.dating.ask_without_stream",
        lambda *a, **k: called.update(n=called["n"] + 1) or "2024-01-01",
    )
    assert dating.extract_date("   ") == ""
    assert called["n"] == 0  # no model call on empty text


def test_extract_date_never_raises_on_model_error(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("ollama down")

    monkeypatch.setattr("assistant.ingest.dating.ask_without_stream", boom)
    assert dating.extract_date("some text") == ""  # dating must never fail an ingest
