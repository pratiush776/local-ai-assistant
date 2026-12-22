"""The eval modules' own model calls go through the gateway like everything else.

These are the calls an eval makes for itself — the judge, an answer written for a probe —
as opposed to the product code an eval drives.
"""

from fake_model_server import reply

from assistant.evals import judge, memory_eval
from assistant.models import server


def test_the_judge_is_the_built_in_model_through_the_gateway(model_server):
    model_server.script(reply("PASS\nSame amount, different wording."))

    verdict, reason = judge.judge_one("What is the copay?", "$20", "twenty dollars")

    assert (verdict, reason) == ("PASS", "Same amount, different wording.")
    sent = model_server.chats[-1]
    assert (sent.purpose, sent.lane) == ("eval", "foreground")
    assert sent.json["think"] is False
    assert sent.json["options"] == {"temperature": 0}  # greedy


def test_the_memory_eval_answers_and_grades_through_the_gateway(model_server):
    row = {
        "probe_group": "recalls-preference",
        "question": "What tea do I drink?",
        "question_date": "2023/11/30 (Thu) 10:00",
        "answer": "green tea",
    }
    model_server.script(reply("Green tea."), reply("PASS\nCLEAN\nMatches."))

    graded = memory_eval._answer(row, ("The user drinks green tea",))

    assert (graded["answer"], graded["verdict"]) == ("Green tea.", "PASS")
    assert graded["disclosure"] == "CLEAN"
    answer, grade = model_server.chats
    assert (answer.purpose, grade.purpose) == ("eval", "eval")
    # the answer uses the model's own sampling, the grade is greedy
    assert answer.json["options"] == {**server.SAMPLING, "num_predict": 192}
    assert grade.json["options"] == {"temperature": 0, "num_predict": 120}
