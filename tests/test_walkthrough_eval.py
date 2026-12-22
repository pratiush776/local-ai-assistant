"""The walkthrough eval (`evals/walkthrough_eval.py`): how a conversation is played and
scored, with a scripted model and the real tools on a temporary database."""

import os
import re

import pytest
from fake_model_server import final, reply, tool_call

from assistant.evals import walkthrough_eval

LANDLORD = {"text": "Call the landlord", "date": "2024-05-17"}
ADD = tool_call("add_reminder", LANDLORD)
STORED = {"text": "landlord", "date": "2024-05-17", "time": None, "done": 0}


def case(steps, reminders, **more) -> dict:
    return {
        "id": "t",
        "today": "2024-05-15",
        "steps": steps,
        "reminders": reminders,
        **more,
    }


def wrong(played_case, model_server, *script) -> list[str]:
    model_server.script(*script)
    return walkthrough_eval.problems(played_case, walkthrough_eval.play(played_case))


def test_asked_approved_and_stored_is_right(model_server):
    asked = case([{"say": "remind me friday"}, {"decide": "approve"}], [STORED])

    assert wrong(asked, model_server, final(tool_calls=[ADD]), reply("Set.")) == []
    # the conversation ran on the day the case names
    said = model_server.chats[0].json["messages"][-1]["content"]
    assert said.startswith("[Wednesday, May 15, 2024, ")


def test_the_clock_is_put_back(model_server, monkeypatch):
    monkeypatch.setenv("ASSISTANT_TODAY", "2024-01-01")
    asked = case([{"say": "hello"}], "unchanged")

    assert wrong(asked, model_server, reply("Hello.")) == []
    assert os.environ["ASSISTANT_TODAY"] == "2024-01-01"


def _drafted(to, body="Saturday works.", subject="Re"):
    return tool_call("draft_email", {"to": to, "subject": subject, "body": body})


def test_a_draft_left_as_expected_is_right(model_server):
    drafted = case(
        [{"say": "reply to Mark that Saturday works"}, {"decide": "approve"}],
        "unchanged",
        drafts=[{"recipient": "mark\\.davies", "body": "saturday"}],
    )
    script = (
        final(tool_calls=[_drafted("mark.davies@hotmail.com")]),
        reply("Drafted."),
    )
    assert wrong(drafted, model_server, *script) == []


def test_a_draft_to_the_wrong_person_is_flagged(model_server):
    drafted = case(
        [{"say": "reply to Mark"}, {"decide": "approve"}],
        "unchanged",
        drafts=[{"recipient": "mark\\.davies"}],
    )
    script = (final(tool_calls=[_drafted("someone.else@x.com")]), reply("Drafted."))
    found = wrong(drafted, model_server, *script)
    assert any("no draft like" in p for p in found)


def test_an_extra_draft_nobody_asked_for_is_flagged(model_server):
    drafted = case(
        [{"say": "reply to Mark"}, {"decide": "approve"}, {"decide": "approve"}],
        "unchanged",
        drafts=[{"recipient": "mark\\.davies"}],
    )
    script = (
        final(
            tool_calls=[
                _drafted("mark.davies@hotmail.com"),
                _drafted("mark.davies@hotmail.com", subject="Re2", body="Oops."),
            ]
        ),
        reply("Drafted."),
    )
    (problem,) = wrong(drafted, model_server, *script)
    assert "a draft nobody asked for" in problem


def test_drafts_left_unchanged_when_expected(model_server):
    listed = case(
        [{"say": "what drafts do I have?"}],
        "unchanged",
        seed_drafts=[{"recipient": "a@b.com", "subject": "s", "body": "b"}],
        drafts="unchanged",
    )
    script = (
        final(tool_calls=[tool_call("list_drafts", {})]),
        reply("You have one draft to a@b.com."),
    )
    assert wrong(listed, model_server, *script) == []


def test_a_reminder_on_another_day_is_wrong_and_says_what_was_left(model_server):
    expected = [{**STORED, "date": "2024-05-16"}]
    asked = case([{"say": "remind me thursday"}, {"decide": "approve"}], expected)

    [problem] = wrong(asked, model_server, final(tool_calls=[ADD]), reply("Set."))

    assert problem.startswith("no reminder like ")
    assert "left: #1 2024-05-17: Call the landlord" in problem


def test_declined_leaves_nothing(model_server):
    asked = case([{"say": "remind me friday"}, {"decide": "decline"}], [])

    assert wrong(asked, model_server, final(tool_calls=[ADD]), reply("Not set.")) == []


def test_a_reminder_nobody_asked_for_is_wrong(model_server):
    asked = case([{"say": "remind me friday"}, {"decide": "approve"}], [])

    assert wrong(asked, model_server, final(tool_calls=[ADD]), reply("Set.")) == [
        "a reminder nobody asked for: #1 2024-05-17: Call the landlord"
    ]


def test_a_decision_with_nothing_waiting_ends_the_conversation_as_wrong(model_server):
    asked = case(
        [{"say": "remind me"}, {"decide": "approve"}, {"say": "never played"}],
        [STORED],
    )

    found = wrong(asked, model_server, reply("Which day?"))

    assert found[0] == "step 2: nothing was waiting for a decision"
    assert len(model_server.chats) == 1  # the third step was not played


def test_a_new_message_instead_of_a_decision_leaves_the_first_request_unrun(
    model_server,
):
    thursday = {"text": "Call the landlord", "date": "2024-05-16"}
    asked = case(
        [
            {"say": "remind me friday"},
            {"say": "sorry, thursday"},
            {"decide": "approve"},
        ],
        [{**STORED, "date": "2024-05-16"}],
    )

    found = wrong(
        asked,
        model_server,
        final(tool_calls=[ADD]),
        final(tool_calls=[tool_call("add_reminder", thursday)]),
        reply("Set for Thursday."),
    )

    assert found == []  # one reminder, the corrected one


def test_unchanged_reminders_and_what_the_answer_must_and_must_not_say(model_server):
    seed = [{"text": "Submit the receipt", "date": "2024-05-16"}]
    asked = case(
        [{"say": "what do I have thursday?"}],
        "unchanged",
        seed=seed,
        shows=["receipt"],
        answer_lacks=["landlord"],
    )
    listing = final(tool_calls=[tool_call("list_reminders", {})])

    # the list ends its turn on code's line; the rows it put on the screen are shown
    assert wrong(asked, model_server, listing) == []
    assert wrong(asked, model_server, reply("Call the Landlord.")) == [
        "the reply never shows 'receipt'",
        "the answer says 'landlord'",
    ]


def test_a_request_left_waiting_changes_nothing_and_an_approved_one_does(model_server):
    seed = [{"text": "Submit the receipt", "date": "2024-05-16"}]
    waiting = case([{"say": "and remind me friday"}], "unchanged", seed=seed)
    approved = {**waiting, "steps": [*waiting["steps"], {"decide": "approve"}]}

    assert wrong(waiting, model_server, final(tool_calls=[ADD])) == []
    [changed] = wrong(approved, model_server, final(tool_calls=[ADD]), reply("Set."))
    assert changed.startswith(
        "the reminders changed: #1 2024-05-16: Submit the receipt"
    )


def test_what_was_shown_before_the_decision_card_counts_as_shown(model_server):
    # "show them and add one", both asked in one reply: the list's rows are shown
    # before the card, the closing answer only confirms. Shown counts both; what the
    # closing answer must not say reads the closing answer alone; a new message starts
    # the count again.
    seed = [{"text": "Submit the receipt", "date": "2024-05-16"}]
    asking = final(tool_calls=[tool_call("list_reminders", {}), ADD])
    steps = [{"say": "show them and remind me friday"}, {"decide": "approve"}]
    both = [{"id": 1, "text": "receipt", "date": "2024-05-16", "time": None, "done": 0}]
    both.append(STORED)
    script = (asking, reply("Done."))

    shown = case(steps, both, seed=seed, shows=["receipt"], answer_lacks=["receipt"])
    assert wrong(shown, model_server, *script) == []

    later = [*steps, {"say": "thanks"}]
    gone = case(later, both, seed=seed, shows=["receipt"])
    assert wrong(gone, model_server, *script, reply("Welcome.")) == [
        "the reply never shows 'receipt'"
    ]


CLOSE = tool_call("screen", {"action": "close"})


def test_the_screen_check_reads_what_a_tool_left_after_the_last_message(
    model_server,
):
    seed = [{"text": "Submit the receipt", "date": "2024-05-15"}]
    # the list, then the reply after it, which asks for no tool and is dropped unseen
    listing = (final(tool_calls=[tool_call("list_reminders", {})]), reply("Held."))
    steps = [{"say": "show today's"}, {"say": "close it"}]
    closed = case(steps, "unchanged", seed=seed, screen="closed")
    still = case(steps, "unchanged", seed=seed, screen={"app": "reminders"})

    assert wrong(closed, model_server, *listing, final(tool_calls=[CLOSE])) == []
    assert wrong(still, model_server, *listing, final(tool_calls=[CLOSE])) == [
        "the screen shows nothing, not reminders"
    ]
    # the list shown in the first turn is only the screen the second was read with
    assert wrong(still, model_server, *listing, reply("Okay.")) == [
        "nothing was put on the screen after the last message"
    ]
    tab = case(
        steps[:1], "unchanged", seed=seed, screen={"app": "reminders", "tab": "done"}
    )
    [problem] = wrong(tab, model_server, *listing)
    assert problem.startswith("reminders shows the ") and problem.endswith(", not done")


def test_a_run_keeps_the_tools_it_called_in_order(model_server):
    listing = final(tool_calls=[tool_call("list_reminders", {})])
    steps = [{"say": "show them and remind me friday"}, {"decide": "approve"}]
    model_server.script(listing, final(tool_calls=[ADD]), reply("Set."))

    played = walkthrough_eval.play(case(steps, [STORED]))

    assert played["tools"] == ["list_reminders", "add_reminder"]


def test_an_expected_id_means_the_reminder_that_was_there(model_server):
    seed = [{"text": "Call mom", "date": "2024-05-16"}, LANDLORD]
    delete = final(tool_calls=[tool_call("delete_reminder", {"reminder_id": 1})])
    steps = [{"say": "delete the first"}, {"decide": "approve"}]
    kept = case(steps, [{"id": 2, **STORED}], seed=seed)
    other = case(steps, [{"id": 1, **STORED}], seed=seed)

    # an approved delete that ran: one more model call, its reply dropped unseen
    assert wrong(kept, model_server, delete, reply("Deleted.")) == []
    assert wrong(other, model_server, delete, reply("Deleted."))[0].startswith(
        "no reminder like "
    )
    assert len(model_server.chats) == 4


def test_a_run_counts_every_sample_and_prints_what_went_wrong(
    model_server, monkeypatch, capsys
):
    cases = [
        case([{"say": "remind me friday"}, {"decide": "approve"}], [STORED]),
        {**case([{"say": "hello"}], "unchanged", shows=["bonjour"]), "id": "u"},
    ]
    monkeypatch.setattr(walkthrough_eval, "load_cases", lambda: cases)
    for _ in range(2):  # an approved add that ran: one more call, its reply dropped
        model_server.script(final(tool_calls=[ADD]), reply("Set."))
    for _ in range(2):
        model_server.script(reply("Hello."))

    result = walkthrough_eval.run(samples=2)

    assert (result["right"], result["of"], result["samples"]) == (2, 4, 2)
    assert [(row["id"], row["right"], row["of"]) for row in result["rows"]] == [
        ("t", 2, 2),
        ("u", 0, 2),
    ]
    printed = capsys.readouterr().out
    assert "  2/2  t" in printed and "  0/2  u" in printed
    assert "the reply never shows 'bonjour'" in printed
    assert "right: 2 of 4" in printed


@pytest.mark.parametrize("stored", walkthrough_eval.load_cases(), ids=lambda c: c["id"])
def test_every_stored_conversation_is_well_formed(stored):
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", stored["today"])
    assert stored["steps"] and "say" in stored["steps"][0]
    for step in stored["steps"]:
        assert list(step) in (["say"], ["decide"])
        assert step.get("decide", "approve") in ("approve", "decline")
    expected = stored["reminders"]
    assert expected == "unchanged" or isinstance(expected, list)
    for reminder in [] if expected == "unchanged" else expected:
        assert set(reminder) - {"id"} == {"text", "date", "time", "done"}
        re.compile(reminder["text"])
    for pattern in [*stored.get("shows", []), *stored.get("answer_lacks", [])]:
        re.compile(pattern)
    assert "answer_has" not in stored  # the check that read the closing answer only
    for seeded in stored.get("seed", []):
        assert {"text", "date"} <= set(seeded) <= {"text", "date", "time", "done"}
    expected_drafts = stored.get("drafts")
    if expected_drafts is not None:
        assert expected_drafts == "unchanged" or isinstance(expected_drafts, list)
        for draft in [] if expected_drafts == "unchanged" else expected_drafts:
            assert "recipient" in draft and set(draft) <= {
                "recipient",
                "subject",
                "body",
            }
            for pattern in draft.values():
                re.compile(pattern)
    for seeded in stored.get("seed_drafts", []):
        assert {"recipient", "subject", "body"} <= set(seeded)
    for tool in stored.get("must_use", []):
        assert isinstance(tool, str) and tool
    screen = stored.get("screen")
    if screen is not None:
        assert screen == "closed" or (
            isinstance(screen, dict)
            and "app" in screen
            and set(screen) <= {"app", "tab"}
        )
    assert stored["why"]


def test_the_stored_conversations_have_ids_of_their_own():
    ids = [c["id"] for c in walkthrough_eval.load_cases()]
    assert len(ids) == len(set(ids)) == 28
