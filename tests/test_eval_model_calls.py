"""The eval modules' own model calls go through the gateway like everything else.

These are the calls an eval makes for itself — the judge, an answer written for a probe —
as opposed to the product code an eval drives. They used to post to a hardcoded address
with their own options; the judge now also keeps its validated window through the
gateway's table instead of a constant of its own.
"""

from fake_model_server import reply

from assistant.evals import compaction_eval, judge, memory_eval
from assistant.models import gateway

SPARK = "maternion/spark-x2.6:4b"


def test_the_judge_goes_through_the_gateway_and_keeps_its_window(model_server):
    model_server.script(reply("PASS\nSame amount, different wording."))

    verdict, reason = judge.judge_one("What is the copay?", "$20", "twenty dollars")

    assert (verdict, reason) == ("PASS", "Same amount, different wording.")
    sent = model_server.chats[-1]
    assert (sent.purpose, sent.lane) == ("eval", "foreground")
    assert sent.json["model"] == judge.LOCAL_JUDGE == "qwen3.5:9b"
    assert sent.json["think"] is False
    # greedy, and the judge's own entry in the gateway's window table
    assert sent.json["options"] == {"temperature": 0, "num_ctx": 8192}
    assert gateway.window_for(judge.LOCAL_JUDGE) == 8192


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
    assert answer.json["model"] == SPARK and grade.json["model"] == judge.LOCAL_JUDGE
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
        "num_ctx": 8192,
    }


def test_the_compaction_eval_answers_through_the_gateway(model_server):
    history = [
        {"role": "user", "content": "I adopted a cat named Miso."},
        {"role": "assistant", "content": "Lovely name."},
    ]
    model_server.script(reply("Miso."), reply("PASS\nCorrect name."))

    result = compaction_eval._answer(history, "What is my cat called?", "Miso")

    assert (result["answer"], result["verdict"]) == ("Miso.", "PASS")
    answer, grade = model_server.chats
    assert answer.purpose == "eval" and answer.json["model"] == gateway.primary_model()
    assert answer.json["messages"][1:3] == history
    assert grade.json["model"] == judge.LOCAL_JUDGE
