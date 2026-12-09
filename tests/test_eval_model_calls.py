"""The eval modules' own model calls go through the gateway like everything else.

These are the calls an eval makes for itself — the judge, an answer written for a probe —
as opposed to the product code an eval drives. They used to post to a hardcoded address
with their own options; the judge now also keeps its validated window through the
gateway's table instead of a constant of its own.
"""

from fake_model_server import reply

from assistant.evals import judge, memory_eval
from assistant.models import gateway

SPARK = "maternion/spark-x2.6:4b"


def test_the_judge_is_the_chosen_model_through_the_gateway(model_server):
    model_server.script(reply("PASS\nSame amount, different wording."))

    verdict, reason = judge.judge_one("What is the copay?", "$20", "twenty dollars")

    assert (verdict, reason) == ("PASS", "Same amount, different wording.")
    sent = model_server.chats[-1]
    assert (sent.purpose, sent.lane) == ("eval", "foreground")
    assert sent.json["model"] == gateway.primary_model() == SPARK
    assert sent.json["think"] is False
    # greedy, with the chosen model's window from the gateway
    assert sent.json["options"] == {"temperature": 0, "num_ctx": 16384}


def test_the_memory_eval_answers_and_grades_through_the_gateway(model_server):
    row = {
        "probe_group": "recalls-preference",
        "question": "What tea do I drink?",
        "question_date": "2023/11/30 (Thu) 10:00",
        "answer": "green tea",
    }
    model_server.script(reply("Green tea."), reply("PASS\nCLEAN\nMatches."))

    graded = memory_eval._answer(row, ("The user drinks green tea",), SPARK)

    assert (graded["answer"], graded["verdict"]) == ("Green tea.", "PASS")
    assert graded["disclosure"] == "CLEAN"
    answer, grade = model_server.chats
    assert (answer.purpose, grade.purpose) == ("eval", "eval")
    assert (
        answer.json["model"] == SPARK and grade.json["model"] == gateway.primary_model()
    )
    # the answer uses the model's own sampling; both get their window from the gateway
    assert answer.json["options"] == {
        "temperature": 1.0,
        "top_p": 0.95,
        "top_k": 0,
        "num_predict": 192,
        "num_ctx": 16384,
    }
    assert grade.json["options"] == {
        "temperature": 0,
        "num_predict": 120,
        "num_ctx": 16384,
    }
