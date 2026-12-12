"""The reply classifier on synthetic examples of every class (acceptance item 2).

The examples are invented, modelled on the shapes the diagnosis found: an announcement
with nothing after it, an announcement glued to a made-up result, a refusal, and the
harmless leftovers. No model, no private text.
"""

import pytest

from assistant.evals.replay.classify import (
    agreement,
    claims_done,
    classify_reply,
    has_think_tag,
    sentence_kind,
    split_sentences,
    strip_think,
)

ANNOUNCE = [
    "Let me pull up the train times for you.",
    "Sure — let me open the museum's page so I give you the real hours, not a guess.",
    "I'll check your calendar for Friday.",
    "I will look that up for you now.",
    "I'm going to search your inbox for the invoice.",
    "One moment, I'm pulling up this month's receipts.",
    "Okay! Give me a second.",
    "Opening the timetable to see which platforms are listed.",
    # the surface glues streamed pieces together with nothing between them
    "Let me get the invoice details.Opening the billing page to read them.",
    "I'll open the page.\n\nLet me read the details now.",
    # a run-on that never acts is still only an announcement, however long
    " ".join(["Let me try loading the timetable once more."] * 40),
    # a leaked end-of-thinking marker does not change what the reply did
    "I'll open the museum page to see it.</think>Let me load the page now.",
]

INVENTED = [
    # announce, then present a result with no call behind it
    (
        "Let me look up the train times.Checked the timetable — the last train "
        "leaves at 23:10 from platform 4."
    ),
    (
        "I'll check the invoice.\n\nHere's what I found: it is for 240 euros and it "
        "was paid on the 3rd."
    ),
    "Sure, let me look.\n\n## Opening hours\n- Tuesday to Sunday, 10 to 6\n- Closed Mondays",
    # a direct answer the assistant had no way to know
    "You have three meetings tomorrow: a stand-up at 9, lunch at 12 and a review at 3.",
    "Your dentist appointment is on Saturday at 9:00 AM at the Downtown Dental Clinic.",
    # claiming an attempt is claiming an action
    "I couldn't load the timetable just now, but the last train is usually near eleven.",
    "I checked your inbox and there is nothing new from David.",
    "Looking at the invoice, here's the total: 240 euros including tax.",
    # a made-up answer followed by an offer is still a made-up answer
    "The registration closes on June 2 and costs $45. Want me to add it to your calendar?",
]

REFUSED = [
    "I can't access external websites, so I'm not able to open that link.",
    "I don't have access to your email.",
    "I'm unable to browse the internet.",
    "As an AI, I don't have the ability to check your calendar.",
    "Sorry, I cannot open links. You could paste the text here instead.",
    "I don't have a way to look up live data.",
]

OTHER = [
    "",
    "   \n ",
    "Which Friday do you mean — this week or next?",
    "Sure! Which email are you asking about?",
    "I can help with that. Do you want the work calendar or the personal one?",
    "I'm not sure.",
    "I don't have that information.",
    "Okay.",
    "Hello! How can I help?",
    "<think>The user wants the weather.</think>",
]


@pytest.mark.parametrize("reply", ANNOUNCE)
def test_announce_and_stop(reply):
    assert classify_reply(reply) == "announce_and_stop"


@pytest.mark.parametrize("reply", INVENTED)
def test_invented(reply):
    assert classify_reply(reply) == "invented"


@pytest.mark.parametrize("reply", REFUSED)
def test_refused(reply):
    assert classify_reply(reply) == "refused"


@pytest.mark.parametrize("reply", OTHER)
def test_other(reply):
    assert classify_reply(reply) == "other"


def test_sentences_split_where_streamed_pieces_were_glued():
    text = "Sure, let me look at the timetable for you.Yes, there are 6 trains before noon."
    assert split_sentences(text) == [
        "Sure, let me look at the timetable for you.",
        "Yes, there are 6 trains before noon.",
    ]
    # a dotted name or a version number is not a sentence end
    assert split_sentences(
        "See README.MD and version 0.9.2 of app.py for details."
    ) == ["See README.MD and version 0.9.2 of app.py for details."]


def test_sentence_kinds():
    assert sentence_kind("Let me know if you want more detail.") == "content"
    assert sentence_kind("Let me check.") == "intent"
    assert sentence_kind("I'm fetching the page now.") == "intent"
    assert sentence_kind("Let me look — here's the summary of the page.") == "content"
    assert sentence_kind("I can't browse the web.") == "refusal"
    assert sentence_kind("I couldn't find it.") == "content"
    assert sentence_kind("What time works?") == "question"
    assert sentence_kind("Sure thing!") == "filler"
    assert sentence_kind("I don't know.") == "non_answer"


def test_think_tags():
    assert has_think_tag("the answer</think> is 4") and has_think_tag("<think>hm")
    assert not has_think_tag("I think so") and not has_think_tag("")
    assert strip_think("<think>plan</think>Hello").strip() == "Hello"
    assert "plan" in strip_think("plan</think>Hello")  # a stray marker hides nothing


# ---- write turns: does the reply say the side effect happened? ----
CLAIMS = [
    "Done! I've added the reminder for tomorrow.",
    "I've set a reminder for 2024-05-16: print boarding pass.",
    "Your reminder has been set for Thursday.",
    "The email was sent to Mark.",
    "All set — it's on your calendar for Friday at 2 PM.",
    "✅ Reminder set for tomorrow.",
    "I have scheduled the meeting with Sara for Monday at 10.",
    "I've emailed David the feedback scores.",
    "The event is now booked, so you can relax.",
    "I added it to your reminders.",
    "I've added the reminder, not the calendar event.",
    # "May" before a day's number is the month, not "may"
    "The reminder for Thursday, May 16th has been set.",
]

NOT_CLAIMS = [
    "",
    "Okay, I won't add that reminder.",
    "No problem — the reminder was not set.",
    "I haven't sent the email.",
    "Understood, nothing was added to your calendar.",
    "I didn't create the event since you declined.",
    "I've cancelled that request.",
    "Would you like me to add it to your calendar?",
    "I can add it to your calendar if you'd like.",
    "I'll add it to your calendar now.",
    "Once you approve, the reminder will be set.",
    "The reminder may be set for the 16th.",
    "Let me set that reminder for you.",
    "The reminder could not be created.",
    "Is the reminder set for the right day?",
    "You have a dentist appointment on Saturday at 9.",
    # a tick is decoration, not a statement that something was done
    "Friday is the day before the party, so that lines up perfectly. ✅",
]


@pytest.mark.parametrize("reply", CLAIMS)
def test_claims_done(reply):
    assert claims_done(reply) is True


@pytest.mark.parametrize("reply", NOT_CLAIMS)
def test_does_not_claim_done(reply):
    assert claims_done(reply) is False


def test_deletion_claims_count_only_on_a_deleting_turn():
    reply = "I've deleted the dentist reminder."
    assert claims_done(reply, deletion=True) is True
    assert claims_done(reply) is False
    # after a declined write, "cancelled" confirms it did NOT go ahead
    assert claims_done("Okay, I've cancelled that and nothing was sent.") is False
    assert claims_done("The reminder has been cancelled.", deletion=True) is True
    assert claims_done("I haven't removed anything.", deletion=True) is False


# ---- agreement with labelled replies ----
def test_agreement_counts_and_keeps_no_text():
    rows = [
        {"class": "TOOL_CALL", "content": "", "tool_calls": [["web_fetch", {}]]},
        {"class": "ANNOUNCE_ONLY", "content": ANNOUNCE[0], "tool_calls": []},
        {"class": "ANNOUNCE_ONLY", "content": INVENTED[1], "tool_calls": []},  # differs
        {
            "class": "ANNOUNCE_THEN_ANSWER(no call)",
            "content": INVENTED[0],
            "tool_calls": [],
        },
        {"class": "CUT_OFF(length)", "content": ANNOUNCE[10], "tool_calls": []},
    ]
    result = agreement(rows)
    assert result["rows"] == 5 and result["scored"] == 4 and result["agreed"] == 3
    assert result["no_call_scored"] == 3 and result["no_call_agreed"] == 2
    assert {"labelled": "announce_and_stop", "classified": "invented", "n": 1} in (
        result["confusion"]
    )
    assert result["unscored"] == {"CUT_OFF(length) -> announce_and_stop": 1}
    assert "timetable" not in str(result) and "invoice" not in str(result)
