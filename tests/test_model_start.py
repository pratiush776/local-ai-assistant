"""The entry points start the model as they open, so that the first message does not
wait for it."""

import assistant
from assistant.gui import app as gui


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
