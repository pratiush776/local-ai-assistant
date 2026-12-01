"""Where the app's entry points and its Settings panel meet the model gateway.

Two things the diagnosis found broken and the gateway fixes at this seam: the GUI never
warmed the model (and let it unload after five idle minutes), and the Settings "primary
model" selector did not change the model that answers.
"""

import pytest

import assistant
from assistant import surface
from assistant.agent import engine
from assistant.gui import app as gui
from assistant.knowledge import rag
from assistant.models import claude, gateway
from assistant.trace import recorder

SPARK = "maternion/spark-x2.6:4b"


@pytest.fixture
def no_read_ahead(monkeypatch):
    """Apply has the model read ahead when the primary model changes (test_gui_chat
    pins that); here only the answering requests are counted."""
    monkeypatch.setattr(surface, "_in_background", lambda *a: None)


def _apply(**changed) -> str:
    """Press Apply in Settings with every field as it stands, except `changed`."""
    fields = {
        "primary": gateway.primary_model(),
        "escalate": claude.MODEL,
        "embed": rag.EMBED_MODEL,
        "top_k": rag.TOP_K,
        "rrf_k": rag.RRF_K,
        "thr": rag.RERANK_THRESHOLD,
        "sysp": claude.SYSTEM_PROMPT,
        "thinking": surface.thinking.capitalize(),
    }
    return gui.apply_settings(**{**fields, **changed})


def test_the_settings_selector_changes_the_model_that_answers(
    model_server, no_read_ahead, tmp_path
):
    def ask(text):
        list(engine.run_turn("t", text, surface="gui", db_path=tmp_path / "app.db"))

    ask("hi")
    status = _apply(primary="  qwen3.5:9b-q4_K_M ")
    ask("hi again")

    asked = [seen.json["model"] for seen in model_server.chats]
    assert asked == [SPARK, "qwen3.5:9b-q4_K_M"]  # the very next request, no restart
    assert gateway.primary_model() == "qwen3.5:9b-q4_K_M"
    assert "Applied" in status


def test_a_turn_of_the_loop_and_its_trace_follow_the_selector(
    model_server, no_read_ahead, tmp_path
):
    # The model the turn loop asks and the model its trace names read the same setting.
    _apply(primary="another-model:2b")

    events = list(
        engine.run_turn(
            "t-selector",
            "hello",
            surface="gui",
            settings=engine.Settings(),
            db_path=tmp_path / "app.db",
        )
    )

    assert {sent.json["model"] for sent in model_server.chats} == {"another-model:2b"}
    record = recorder.record_turn("hello", events)
    assert record["model"] == "another-model:2b"
    assert (record["tokens"]["stop_reason"], record["tokens"]["cut_off"]) == (
        "stop",
        False,
    )


def test_the_settings_model_list_comes_through_the_gateway(model_server):
    assert gui._ollama_models() == model_server.models
    sent = model_server.requests[-1]
    assert (sent.method, sent.path, sent.purpose) == ("GET", "/api/tags", "list_models")


def test_the_settings_model_list_is_empty_when_the_model_server_is_down():
    # The conftest transport refuses every connection, like a stopped model server.
    assert gui._ollama_models() == []


def test_the_gui_keeps_the_model_loaded_from_start_up(monkeypatch):
    order = []
    monkeypatch.setattr(gui.gateway, "keep_loaded", lambda: order.append("keep_loaded"))
    monkeypatch.setattr(gui, "schedule_job", lambda *a, **k: None)
    monkeypatch.setattr(gui._scheduler, "add_job", lambda *a, **k: None)
    monkeypatch.setattr(gui._scheduler, "start", lambda: order.append("scheduler"))
    monkeypatch.setattr(gui, "start_worker", lambda: None)
    monkeypatch.setattr(gui.atexit, "register", lambda fn: None)
    monkeypatch.setattr(gui.demo, "launch", lambda **k: order.append("launch"))

    gui.main()

    # selected and warming before any background job or the UI can make a model call
    assert order == ["keep_loaded", "scheduler", "launch"]


def test_the_cli_keeps_the_model_loaded_from_start_up(monkeypatch, capsys):
    order = []
    monkeypatch.setattr(
        assistant.gateway, "keep_loaded", lambda: order.append("keep_loaded")
    )

    def typed(_prompt=""):
        order.append("prompt")
        return "/quit"

    monkeypatch.setattr("builtins.input", typed)

    assistant.chat()

    assert order == ["keep_loaded", "prompt"]  # the prompt is not held up by the load
    assert "background" in capsys.readouterr().out
