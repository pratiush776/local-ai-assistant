"""People — Phase 3, increment 2: the semantic (meaning) lane of note search.

A note is embedded on write; a query is embedded and matched by cosine, so a paraphrase with
NO shared keyword still finds the right person. The lane is distance-GATED, so an unrelated
query abstains (returns nobody) rather than surfacing whoever is merely nearest — this is
what keeps "who is Albert Einstein?" honest. Keyword and meaning are fused by reciprocal
rank. When the embedder is unavailable, a note saves keyword-only and search still runs.

Deterministic: the embedder is a text-varying stand-in (no model). Each text maps to one of
three theme axes, or a fourth "other" axis when no theme word appears, so paraphrases land
together and unrelated text lands orthogonal (far beyond the gate).
"""

import re

import httpx
import numpy as np
import pytest

from assistant.knowledge import rag
from assistant.people import store as people
from assistant.tools import registry, store

_THEME_AXIS = {
    "boat": 0, "boats": 0, "sail": 0, "sailing": 0, "dinghy": 0, "dinghies": 0,
    "restore": 0, "restores": 0, "restoring": 0, "nautical": 0,
    "python": 1, "code": 1, "coding": 1, "developer": 1, "software": 1, "program": 1,
    "garden": 2, "gardens": 2, "plant": 2, "plants": 2, "flower": 2, "flowers": 2,
}  # fmt: skip


def _fake_vec(text: str) -> np.ndarray:
    v = np.zeros(4, dtype=float)
    for word in re.findall(r"\w+", text.lower()):
        if word in _THEME_AXIS:
            v[_THEME_AXIS[word]] += 1.0
    if not v.any():
        v[3] = 1.0  # "other" — orthogonal to every theme, so it fails the distance gate
    return v / np.linalg.norm(v)


def fake_embed(texts, prefix, **_):
    return np.array([_fake_vec(t) for t in texts])


def _raise_embed(*_a, **_k):
    raise httpx.ConnectError("embedder down")


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(rag, "embed", fake_embed)  # a deterministic stand-in embedder
    with store.temporary_database() as conn:
        yield conn


def run(tool, **args):
    out = registry.run(tool, args)
    return str(out), out.failed


def test_a_paraphrase_with_no_shared_keyword_matches_by_meaning(db):
    dana = people.create_person("Dana")
    people.add_note(dana, "Restores old boats.")

    hits = people.search_notes(
        "who fixes up sailing dinghies"
    )  # same theme, no shared word
    assert [pid for pid, *_ in hits] == [dana]
    assert (
        people._keyword_hits("who fixes up sailing dinghies", 20) == []
    )  # keyword alone: none


def test_an_unrelated_query_abstains_even_though_a_note_is_nearest(db):
    dana = people.create_person("Dana")
    people.add_note(dana, "Restores old boats.")

    # A different theme — the nearest note is still far beyond the gate, so: nobody.
    assert people.search_notes("who is a python developer") == []
    out, _ = run("find_people", query="who is a python developer")
    assert out.startswith("No saved person matches")


def test_an_embedding_is_stored_and_round_trips(db):
    ada = people.create_person("Ada")
    nid = people.add_note(ada, "writes python code")
    with store.connect() as conn:
        blob = conn.execute("SELECT embedding FROM note WHERE id=?", (nid,)).fetchone()[
            0
        ]
    assert blob is not None
    assert np.allclose(
        np.frombuffer(blob, dtype=np.float32), _fake_vec("writes python code")
    )


def test_a_note_saved_without_the_embedder_is_keyword_only_but_still_found(
    db, monkeypatch
):
    lee = people.create_person("Lee")
    monkeypatch.setattr(
        rag, "embed", _raise_embed
    )  # the model server is down for this write
    nid = people.add_note(lee, "keeps tropical fish")

    with store.connect() as conn:  # stored with no vector
        assert (
            conn.execute("SELECT embedding FROM note WHERE id=?", (nid,)).fetchone()[0]
            is None
        )
    assert [pid for pid, *_ in people.search_notes("tropical fish")] == [
        lee
    ]  # keyword still works


def test_fusion_puts_a_both_lane_match_ahead_of_a_meaning_only_match(db):
    both = people.create_person("Bo")
    people.add_note(
        both, "restores boats"
    )  # matches "restores boats" by keyword AND meaning
    meaning_only = people.create_person("Val")
    people.add_note(
        meaning_only, "nautical sailing dinghies"
    )  # same theme, no shared word

    hits = people.search_notes("restores boats")
    people_ranked = [pid for pid, *_ in hits]
    assert people_ranked[0] == both and meaning_only in people_ranked
