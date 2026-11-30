"""9.3: the suggestion trigger proposes a reminder only for a grounded, dated
commitment, and the scan dedups + caps. A scripted model server (behind the gateway) + a
tmp DB, so these never touch a real model or the real app DB."""

from fake_model_server import final, overflow, tool_call

from assistant.jobs import suggest
from assistant.jobs.pending import list_pending, queue_pending


def _report(args: dict) -> bytes:
    """A scripted model reply: one report_commitment tool-call with these arguments."""
    return final(tool_calls=[tool_call("report_commitment", args)])


EMAIL = "[20] 2024-05-15  from: mark@x.com  —  Re: Hiking Trip\nMeet at 8 AM on Saturday 18th."


def test_proposes_grounded_dated_commitment(model_server):
    model_server.script(
        _report(
            {
                "has_commitment": True,
                "what": "Hiking with Mark",
                "when": "2024-05-18",
                "evidence": "Saturday 18th",  # a substring of EMAIL
            }
        )
    )
    p = suggest.propose_reminder(EMAIL, today="2024-05-15", model="m")
    assert p is not None
    assert (p.what, p.when) == ("Hiking with Mark", "2024-05-18")

    # the model call, as it goes on the wire: the unattended scan is background work
    sent = model_server.chats[-1]
    assert (sent.purpose, sent.lane) == ("suggest", "background")
    assert sent.json["model"] == "m" and sent.json["tools"] == [suggest.REPORT_TOOL]
    assert sent.json["options"]["temperature"] == 0
    assert sent.json["options"]["num_predict"] == 300
    assert EMAIL in sent.json["messages"][1]["content"]


def test_none_when_the_model_reports_nothing(model_server):
    # No tool call at all (the scripted server's default is a plain text reply): no clean
    # signal means stay silent.
    assert suggest.propose_reminder(EMAIL, today="2024-05-15", model="m") is None


def test_drops_when_evidence_not_in_email(model_server):
    # The model "quoted" a phrase that isn't in the email -> ungrounded -> dropped.
    model_server.script(
        _report(
            {
                "has_commitment": True,
                "what": "Hiking with Mark",
                "when": "2024-05-20",
                "evidence": "Monday the 20th",  # NOT in EMAIL
            }
        )
    )
    assert suggest.propose_reminder(EMAIL, today="2024-05-15", model="m") is None


def test_drops_when_date_does_not_parse(model_server):
    model_server.script(
        _report(
            {
                "has_commitment": True,
                "what": "Hiking with Mark",
                "when": "Saturday",  # not YYYY-MM-DD
                "evidence": "Saturday 18th",
            }
        )
    )
    assert suggest.propose_reminder(EMAIL, today="2024-05-15", model="m") is None


def test_none_when_no_commitment(model_server):
    model_server.script(
        _report({"has_commitment": False, "what": "", "when": "", "evidence": ""})
    )
    assert suggest.propose_reminder(EMAIL, today="2024-05-15", model="m") is None


def _email(eid: str, body: str) -> dict:
    return {
        "id": eid,
        "subject": f"subject {eid}",
        "body": body,
        "sender": "x@y.com",
        "read": False,
        "timestamp": f"2024-05-15T0{eid}:00",
    }


def test_scan_dedups_and_caps(monkeypatch, tmp_path):
    db = tmp_path / "assistant.db"
    # Three unread emails; the scan proposes one reminder per email.
    monkeypatch.setattr(
        suggest.tools,
        "_inbox",
        lambda: [_email("1", "a"), _email("2", "b"), _email("3", "c")],
    )
    proposals = {
        "subject 1": suggest.Proposal(has_commitment=True, what="A", when="2024-05-18"),
        "subject 2": suggest.Proposal(has_commitment=True, what="B", when="2024-05-19"),
        "subject 3": suggest.Proposal(has_commitment=True, what="C", when="2024-05-20"),
    }

    def fake_propose(email_text, *, today, model):
        for subj, p in proposals.items():
            if subj in email_text:
                return p
        return None

    monkeypatch.setattr(suggest, "propose_reminder", fake_propose)

    # Pre-queue "A" so it is already pending -> the scan must dedup it.
    queue_pending(
        suggest.SUGGEST_JOB_ID,
        "Reminder: A",
        "x",
        "add_reminder",
        {"text": "A", "date": "2024-05-18"},
        [],
        True,
        "",
        path=db,
    )

    # cap=1 means: of the two NEW proposals (B, C), only one is queued this run.
    n = suggest.scan_inbox(model="m", today="2024-05-15", cap=1, path=db)
    assert n == 1

    pending = list_pending(path=db)
    assert len(pending) == 2  # the pre-queued A + exactly one new one
    new_texts = {p.args["text"] for p in pending}
    assert "A" in new_texts  # A was deduped, not re-added
    assert len(new_texts & {"B", "C"}) == 1  # cap held at one new proposal


def test_scan_skips_an_email_too_long_for_the_model_and_carries_on(
    model_server, monkeypatch, tmp_path, caplog
):
    # The model server used to cut an oversized email down silently. Now it refuses it —
    # and one refused email must not abort the scan (today's, and every later one while
    # that email stays unread). It is skipped, loudly, and the rest are still read.
    db = tmp_path / "assistant.db"
    monkeypatch.setattr(
        suggest.tools,
        "_inbox",
        lambda: [
            _email("1", "Meet at 8 AM on Saturday 18th."),
            _email("2", "an endless newsletter"),  # newest, so it is read first
        ],
    )
    model_server.script(
        overflow(40000, 16384),
        _report(
            {
                "has_commitment": True,
                "what": "Hiking with Mark",
                "when": "2024-05-18",
                "evidence": "Saturday 18th",
            }
        ),
    )

    with caplog.at_level("WARNING", logger=suggest.__name__):
        queued = suggest.scan_inbox(model="m", today="2024-05-15", path=db)

    assert queued == 1 and len(model_server.chats) == 2
    [pending] = list_pending(path=db)
    assert pending.args == {"text": "Hiking with Mark", "date": "2024-05-18"}
    assert "skipped email [2]" in caplog.text and "40000 tokens" in caplog.text
