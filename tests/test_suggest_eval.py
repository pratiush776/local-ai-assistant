"""The suggestion eval's scoring (`evals/suggest_eval.py`), with a scripted model."""

from collections import Counter

from fake_model_server import final, tool_call

from assistant.evals import suggest_eval
from assistant.jobs.suggest import Proposal

HIKE = {"dates": ["2024-05-18", "2024-05-19"]}
NOTHING = {"dates": []}


def _proposal(when: str) -> Proposal:
    return Proposal(what="Hiking", when=when, evidence="this weekend")


def test_the_five_outcomes():
    assert suggest_eval.outcome(HIKE, _proposal("2024-05-19")) == "right"
    assert suggest_eval.outcome(HIKE, _proposal("2024-06-18")) == "wrong"
    assert suggest_eval.outcome(HIKE, None) == "missed"
    assert suggest_eval.outcome(NOTHING, _proposal("2024-05-18")) == "false"
    assert suggest_eval.outcome(NOTHING, None) == "silent"


def test_the_two_rates():
    counts = Counter(right=6, wrong=2, false=2, missed=1, silent=9)

    result = suggest_eval.summary(counts)

    assert result["proposals"] == 10
    assert result["misleading"] == 0.4  # (2 wrong + 2 false) of 10 proposals
    assert result["caught"] == 6 / 9  # 6 right of 9 real commitments
    assert [result[name] for name in suggest_eval.OUTCOMES] == [6, 2, 2, 1, 9]


def test_no_proposals_and_no_commitments_are_not_a_division_by_zero():
    result = suggest_eval.summary(Counter(silent=3))
    assert (result["proposals"], result["misleading"], result["caught"]) == (0, 0, 0)


def test_a_run_scores_every_case_through_the_real_suggester(model_server, capsys):
    """A model that copies the answer key's own phrase for every email that has one, and
    flags nothing else: what is left is the rules' own score on the set. The two cases
    marked as limits are the two that are not right."""
    cases = suggest_eval.load_cases()
    for case in cases:
        phrase = case.get("phrase")
        report = {
            "has_commitment": phrase is not None,
            "what": case["subject"],
            "when": "1999-01-01",  # the model's own date is never what is scored
            "evidence": phrase or "",
        }
        model_server.script(
            final(tool_calls=[tool_call("report_commitment", report)]),
        )

    result = suggest_eval.run()

    assert len(model_server.chats) == len(cases) == len(result["rows"])
    assert {name: result[name] for name in suggest_eval.OUTCOMES} == {
        "right": 36,
        "wrong": 1,
        "false": 0,
        "missed": 1,
        "silent": 13,
    }
    not_right = {
        row["id"]: row["outcomes"]
        for row in result["rows"]
        if row["outcomes"][0] in ("wrong", "false", "missed")
    }
    assert not_right == {
        "day-depends-on-the-earlier-message": ["wrong"],
        "not-this-one-the-one-after": ["missed"],
    }
    # each email goes to the model with its own reading day
    first = model_server.chats[0].json["messages"]
    assert f"Today is {cases[0]['today']}." in first[0]["content"]
    assert cases[0]["body"] in first[1]["content"]
    printed = capsys.readouterr().out
    assert "of the proposals, 3% would mislead" in printed
    assert "copied 'Wednesday at 1 PM'" in printed  # a wrong one shows its words
