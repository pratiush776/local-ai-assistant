"""K1: the per-document primary-date extractor. The model is a scripted server behind the
gateway; the parsing and the never-fail contract are checked directly. `_normalize` is the
load-bearing part (the model's reply is free text), so it gets the bulk of the cases.
"""

import httpx
import pytest
from fake_model_server import reply as model_reply

from assistant.ingest import dating
from assistant.models import gateway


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


def test_extract_date_calls_model_and_normalizes(model_server):
    model_server.script(model_reply("  2021-03-01  "))
    assert dating.extract_date("a policy dated March 2021") == "2021-03-01"

    # the model call, as it goes on the wire: background work, a short greedy reply
    sent = model_server.chats[-1]
    assert (sent.purpose, sent.lane) == ("ingest_date", "background")
    assert sent.json["model"] == gateway.primary_model()
    assert sent.json["options"]["temperature"] == 0
    assert sent.json["options"]["num_predict"] == 16
    assert sent.json["messages"][1]["content"] == "a policy dated March 2021"


def test_extract_date_empty_text_skips_the_model(model_server):
    assert dating.extract_date("   ") == ""
    assert model_server.requests == []  # no model call on empty text


def test_extract_date_never_raises_on_model_error(model_server):
    model_server.script(
        httpx.ConnectError("model server down"),
        httpx.Response(500, json={"error": "boom"}),
        RuntimeError("anything at all"),
    )
    for _ in range(3):
        assert dating.extract_date("some text") == ""  # must never fail an ingest
