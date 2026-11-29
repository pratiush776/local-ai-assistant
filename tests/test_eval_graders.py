"""Audit 7.4: the eval graders must grade the exact answer, the executed outcome, and the
claim->source link — the three places independent checks over-credited."""

from assistant.evals import agent_checks
from assistant.evals.agent_eval import _tool_stats
from assistant.evals.web_quality_eval import _cited_url
from assistant.respond import Event


def test_count_grader_rejects_a_substring_match():
    # "3" in answer credited "13 appointments" as correct; a standalone-number match doesn't.
    assert agent_checks.check_appt_count("You have 3 appointments today.", None) is True
    assert (
        agent_checks.check_appt_count("You have 13 appointments today.", None) is False
    )


def test_tool_grader_does_not_count_a_blocked_call_as_valid():
    # A security floor returns 'Blocked: …' (not 'Error: …'); it is not valid tool work.
    events = [
        Event("tool_call", text="send_email", data={"args": {}}),
        Event(
            "tool_result",
            text="send_email",
            data={"result": "Blocked: not a contact."},
        ),
    ]
    assert _tool_stats(events) == (0, 1)


def test_citation_grader_requires_the_url_in_the_answer():
    # A URL present only in retrieved evidence is not an inline citation — the answer must cite.
    url = "https://example.com/guide"
    events = [Event("citations", data={"ids": [url], "texts": ["t"]})]
    assert _cited_url(events, f"Per {url}, drink ~2L a day.") is True
    assert _cited_url(events, "Drink about 2L a day.") is False
