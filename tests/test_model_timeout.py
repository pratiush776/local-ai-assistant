"""The window's last-resort backstop: an error nobody anticipated, raised while a turn
streams, becomes a clean frame instead of reaching Gradio.

How the turn loop ends a turn whose model call timed out or failed is pinned in
tests/test_turn_engine.py and tests/test_turn_engine_safety.py, the paid-model
command's in tests/test_surface.py.
"""

from assistant.events import Event


def test_gui_backstop_turns_an_unexpected_error_into_a_clean_frame(caplog):
    from assistant.gui import chat

    def boom_stream():
        yield Event("delta", text="Half an ans")
        raise ValueError("something we never anticipated")

    display = [
        {"role": "user", "content": "q"},
        {"role": "assistant", "content": "…thinking"},
    ]
    ctx = chat._context(display, {"ids": [], "texts": []}, "q", "t-backstop")

    frames = list(chat._drive(boom_stream(), ctx, {}))

    assert frames  # it yielded a frame instead of letting the error reach Gradio
    last = frames[-1][1][-1]["content"]
    assert last == "Half an ans" + chat.APOLOGY  # what streamed is kept
    assert "went wrong" in last.lower()
    assert any(r.message == "turn failed" for r in caplog.records)  # logged
    assert chat._reading == {}  # the thread is not held by this window any more
