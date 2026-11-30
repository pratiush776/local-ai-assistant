"""6.3: a write tool cannot run without approval; denial is handled gracefully.

Fake tools + a scripted model, so these are deterministic and never touch Ollama.
"""

from assistant import agent
from assistant.agent import tools

# A scripted assistant turn that asks to run the write tool `add_reminder`.
WRITE_CALL = {
    "role": "assistant",
    "content": "",
    "tool_calls": [
        {
            "function": {
                "name": "add_reminder",
                "arguments": {"text": "x", "date": "2024-05-16"},
            }
        }
    ],
}
# A scripted final turn (no tool_calls) -> the loop ends with an answer.
FINAL = {"role": "assistant", "content": "All done.", "tool_calls": None}


def _scripted_chat(script):
    responses = list(script)

    def fake_chat(messages, tool_schemas, think=False, **_):
        msg = responses.pop(0)
        yield from ()  # streaming _chat contract: a scripted reply streams no deltas
        return msg

    return fake_chat


def _recording_run_tool(ran):
    def fake(name, args):
        ran.append((name, args))
        return "reminder set"

    return fake


def test_write_waits_for_approval(monkeypatch):
    ran = []
    monkeypatch.setattr(agent.loop, "_chat", _scripted_chat([WRITE_CALL]))
    monkeypatch.setattr(tools, "run_tool", _recording_run_tool(ran))

    events = list(agent.run_agent("remind me to do x", [], tools.TOOL_SCHEMAS))
    kinds = [e.kind for e in events]

    assert kinds[-1] == "approval_request"  # the run paused asking to approve
    assert "tool_result" not in kinds  # the write never produced a result
    assert ran == []  # the tool BODY never ran
    ap = events[-1]
    assert ap.text == "add_reminder"
    assert "state" in ap.data and "args" in ap.data  # resumable state is carried


def test_approve_runs_the_write(monkeypatch):
    ran = []
    monkeypatch.setattr(agent.loop, "_chat", _scripted_chat([WRITE_CALL, FINAL]))
    monkeypatch.setattr(tools, "run_tool", _recording_run_tool(ran))

    events = list(agent.run_agent("remind me", [], tools.TOOL_SCHEMAS))
    ap = events[-1]
    resumed = list(
        agent.resume_agent(
            ap.data["state"], ap.text, ap.data["args"], True, tools.TOOL_SCHEMAS
        )
    )

    assert ran == [
        ("add_reminder", {"text": "x", "date": "2024-05-16"})
    ]  # ran once, after yes
    assert resumed[-1].kind == "done"


def test_format_approval_renders_any_tool_faithfully():
    # Generic: a tool we never wrote still renders, with its real args (WYSIWYS).
    out = agent.format_approval("gmail.trash", {"message_id": "x1", "permanent": True})
    assert "Action: gmail.trash" in out
    assert "message_id: x1" in out
    assert "permanent: True" in out


def test_format_approval_shows_long_body_in_full_and_description():
    body = "line one\nline two that is also here\n" + "x" * 80
    out = agent.format_approval(
        "send_email",
        {"to": "a@b.com", "subject": "Hi", "body": body},
        description="Send an email to a recipient.",
    )
    assert "(Send an email to a recipient.)" in out  # description shown as context
    assert "line two that is also here" in out  # multi-line body not truncated
    assert "x" * 80 in out  # long value kept in full


def test_deny_skips_the_write_and_replies(monkeypatch):
    ran = []
    monkeypatch.setattr(agent.loop, "_chat", _scripted_chat([WRITE_CALL, FINAL]))
    monkeypatch.setattr(tools, "run_tool", _recording_run_tool(ran))

    events = list(agent.run_agent("remind me", [], tools.TOOL_SCHEMAS))
    ap = events[-1]
    resumed = list(
        agent.resume_agent(
            ap.data["state"], ap.text, ap.data["args"], False, tools.TOOL_SCHEMAS
        )
    )

    assert ran == []  # the write NEVER ran on denial
    tr = next(e for e in resumed if e.kind == "tool_result")
    assert "declined" in tr.data["result"].lower()
    assert resumed[-1].kind == "done"  # still produces a sensible final reply
