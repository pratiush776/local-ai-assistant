"""Feed the same bounded interface as a local model without starting one."""

from unittest.mock import Mock

import pytest

from assistant.today import conversation_intents as reader
from assistant.today import investigate


def turn(text, key="private_ref_0", **overrides):
    return {
        "author": "owner",
        "id": key,
        "approved": True,
        "text": text,
        "thread": "private_thread",
        "at": "2026-12-15T19:00:00",
        **overrides,
    }


def picks(first="none", action="", second="none", other=""):
    return {
        "first_turn": first,
        "first_action": action,
        "second_turn": second,
        "second_action": other,
    }


@pytest.fixture
def ask(monkeypatch):
    stub = Mock(side_effect=AssertionError("unexpected inference"))
    monkeypatch.setattr(investigate, "_ask", stub)
    return stub


def test_turn_labels_only_and_verbatim_source(ask):
    first = "I promised to label the six brass hooks by Friday."
    second = "i'll sweep the porch"
    messages = [
        turn("Would you like a list?", author="assistant"),
        turn("private_description", "omitted", approved=False),
        turn("Guess who got a new desk! " + first + " No pings.", "private_ref_1"),
        turn(second, "private_ref_2", thread="side_chat"),
    ]
    ask.side_effect = [
        picks("B", "Did I label the 6 brass hooks by Friday?"),
        {"outstanding": "yes"},
        picks("C", "sweep the porch"),
    ]
    assert reader.discover(messages, model="test-model") == [
        {
            "message_id": "private_ref_1",
            "quote": first,
            "action": "label the 6 brass hooks by Friday",
        },
        {"message_id": "private_ref_2", "quote": second, "action": "sweep the porch"},
    ]
    assert [c.args[1] for c in ask.call_args_list] == [
        "find_owner_intentions",
        "check_owner_intention",
        "find_owner_intentions",
    ]
    assert all(c.args[0] == "test-model" for c in ask.call_args_list)
    assert all(
        "private_" not in str(c) and "side_chat" not in str(c)
        for c in ask.call_args_list
    )
    data, fields = ask.call_args_list[0].args[3:]
    assert set(data["turns"]) == {"A", "B"}
    assert fields["first_turn"]["enum"] == ["none", "B"]
    data = ask.call_args_list[1].args[3]
    assert data["later"] == {}
    assert data["statement"] == messages[2]["text"]
    assert second not in str(data)
    assert set(ask.call_args_list[2].args[3]["turns"]) == {"C"}


@pytest.mark.parametrize(
    "messages",
    [
        [],
        [turn("I will fix the sink.", approved=False)],
        [turn("Do you want to fix the sink?", author="assistant")],
        [{"id": "x", "text": "Private", "author": "owner"}],
    ],
)
def test_no_authorized_owner_text_is_silent(messages, ask):
    assert reader.discover(messages) == []
    ask.assert_not_called()


@pytest.mark.parametrize(
    "messages",
    [
        None,
        [None],
        [turn("Malformed speaker", author="stranger")],
        [turn("I need to repair a bike."), turn("Cancel that.")],
        [turn("Long" * 151)],
        [turn("hi", str(i)) for i in range(17)],
    ],
)
def test_incomplete_context_never_silently_drops_a_turn(messages, ask):
    assert reader.discover(messages) is None
    ask.assert_not_called()


@pytest.mark.parametrize(
    "latest",
    [
        "Oh never mind, the hall is shut.",
        "Someone beat me to it. It's all done!",
        "It's already finished.",
        "They moved me to check-in. Jo has this one.",
        "That was me quoting my cousin, I wasn't volunteering.",
    ],
)
def test_verifier_sees_later_corrections_even_in_another_thread(ask, latest):
    ask.side_effect = [picks("A", "hang the poster"), {"outstanding": "no"}, picks()]
    messages = [
        turn("I promised to hang the poster."),
        turn(latest, "next", thread="corrections"),
    ]
    assert reader.discover(messages) == []
    assert ask.call_args_list[1].args[3]["later"]["B"] == latest
    assert ask.call_args_list[1].args[3]["owner_turn"] == "A"


def test_other_job_stays_active_after_revision(ask):
    ask.side_effect = [
        picks("A", "repair the kite", "C", "make three paper windmills"),
        {"outstanding": "no"},
    ]
    current = turn("I'll make three paper windmills!", "revised")
    assert reader.discover(
        [turn("Need to repair the kite"), turn("No more kite.", "middle"), current]
    ) == [
        {
            "message_id": "revised",
            "quote": current["text"],
            "action": "make three paper windmills",
        }
    ]


@pytest.mark.parametrize(
    "text,action",
    [
        ("I need to label two cables.", "label three cables"),
        ("I need to label the cables.", "label the cables by Monday"),
        ("I need to label. Here are the cables.", "label the cables"),
        ("My neighbor said “I need to label the cables”", "label the cables"),
        ('A note I found says "I need to label the cables".', "label the cables"),
        ("I need to label the cables.", "I need to label the cables"),
        ("I need to label the cables.", "label"),
    ],
)
def test_unsupported_action_fails_before_the_second_call(ask, text, action):
    ask.side_effect = [picks("A", action)]
    assert reader.discover([turn(text)]) == []
    assert ask.call_count == 1


def test_assistant_content_cannot_supply_missing_action_detail(ask):
    ask.side_effect = [picks("B", "label the blue cables")]
    assert (
        reader.discover(
            [
                turn("The blue cables?", author="assistant"),
                turn("I need to label the cables.", "x"),
            ]
        )
        == []
    )


def test_empty_selection_is_not_a_failed_read(ask):
    ask.side_effect = [picks()]
    assert reader.discover([turn("Just curious how anyone gets good at chess")]) == []


@pytest.mark.parametrize(
    "replies",
    [
        [None],
        [{}],
        [picks("B", "make six badges")],
        [picks("A", None)],
        [picks("A", "make six badges"), None],
        [picks("A", "make six badges"), {"outstanding": True}],
    ],
)
def test_bad_model_response_cannot_publish_a_partial_read(ask, replies):
    ask.side_effect = replies
    assert reader.discover([turn("It's my job to make six badges.")]) is None


@pytest.mark.parametrize(
    "latest",
    [
        "The notice board changed. Cancel the poster.",
        "Jo took over the poster.",
        "I'll hang the remaining items from the poster kit instead.",
    ],
)
def test_grounded_retractions_stop_before_verification(ask, latest):
    ask.side_effect = [picks("A", "Did I hang the poster?")]
    assert reader.discover([turn("I'll hang the poster."), turn(latest, "m2")]) == []
    assert ask.call_count == 1


@pytest.mark.parametrize(
    "source,action",
    [
        ("Maybe I'll try to dry flowers sometime.", "dry flowers"),
        ("If we get the stove, I'll dry flowers.", "dry flowers"),
        ("Can we keep notifications off?", "keep notifications off"),
        ("The message was “Thanks. I need to dry flowers.”", "dry flowers"),
    ],
)
def test_hypothetical_quoted_and_preference_requests_do_not_become_tasks(
    ask, source, action
):
    ask.side_effect = [picks("A", action)]
    assert reader.discover([turn(source)]) == []
    assert ask.call_count == 1


def test_dead_task_cannot_use_up_another_threads_slot(ask):
    messages = [
        turn("I'll make the puzzle."),
        turn("Drop the puzzle.", "b"),
        turn("I'll paint the eggs.", "c"),
        turn("Before I forget, I'll get three stamps.", "d", thread="office"),
    ]
    ask.side_effect = [
        picks("A", "Did I make the puzzle?", "C", "Did I paint the eggs?"),
        picks("D", "Did I get three stamps?"),
    ]
    assert [x["action"] for x in reader.discover(messages)] == [
        "paint the eggs",
        "get three stamps",
    ]


@pytest.mark.parametrize(
    "lead",
    [
        "I must",
        "I'll",
        "oh, before I forget, I need to",
        "what I did agree to do was",
        "I still have to",
        "i'll",
        "I promised to",
        "I said I’d",
    ],
)
def test_clear_promise_survives_unrelated_later_progress(ask, lead):
    messages = [
        turn(f"{lead} resize the six portraits by Sunday."),
        turn("Good news! Jo finished rehearsing for the show.", "update"),
    ]
    ask.side_effect = [picks("A", "Did I resize the six portraits by Sunday?")]
    assert reader.discover(messages) == [
        {
            "message_id": messages[0]["id"],
            "action": "resize the six portraits by Sunday",
            "quote": messages[0]["text"],
        }
    ]
    assert ask.call_count == 1


@pytest.mark.parametrize(
    "change",
    [
        "I finished resizing the portraits for Sunday.",
        "Jo took over the portraits for Sunday.",
        "Someone else has a camera. Scratch the portraits.",
        "The portraits were uploaded earlier so I'm dropping that project.",
    ],
)
def test_grounded_change_applies_across_threads(ask, change):
    ask.side_effect = [picks("A", "resize the portraits by Sunday"), picks()]
    assert (
        reader.discover(
            [
                turn("I need to resize the portraits by Sunday."),
                turn(change, "b", thread="other"),
            ]
        )
        == []
    )
    assert all(call.args[1] == "find_owner_intentions" for call in ask.call_args_list)


def test_partial_progress_preserves_the_remaining_amount(ask):
    ask.side_effect = [
        picks("A", "trim the four hedges", "B", "trim the remaining two hedges")
    ]
    messages = [
        turn("I agreed to trim the four hedges."),
        turn(
            "The first two are done. I still need to trim the remaining two hedges.",
            "b",
        ),
    ]
    assert reader.discover(messages) == [
        {
            "message_id": "b",
            "action": "trim the remaining two hedges",
            "quote": "I still need to trim the remaining two hedges.",
        }
    ]


def test_leading_conversation_is_trimmed_from_a_copied_action(ask):
    sentence = "I'll book a double room for Tariq instead."
    text = "Hold on, the bus is late. New plan. " + sentence
    ask.side_effect = [picks("A", "Did I " + text)]
    assert reader.discover([turn(text)]) == [
        {
            "message_id": "private_ref_0",
            "action": "book a double room for Tariq instead",
            "quote": sentence,
        }
    ]


@pytest.mark.parametrize(
    "text",
    [
        "I got a message. Kim wrote “I'll book a double room for Tariq.”",
        "No news yet. I'll book a double room for Lee.",
    ],
)
def test_copied_wrapper_cannot_replace_or_borrow_source_claim(ask, text):
    ask.side_effect = [
        picks("A", "Did I got a message. I'll book a double room for Tariq.")
    ]
    assert reader.discover([turn(text)]) == []
    assert ask.call_count == 1


def test_condition_omitted_by_model_is_preserved_for_judgment(ask):
    message = turn(
        "It might work. If the bus is late, I'll book a double room for Tariq."
    )
    ask.side_effect = [
        picks("A", "Did I got a message. I'll book a double room for Tariq."),
        {"outstanding": "no"},
    ]
    assert reader.discover([message]) == []
    check = ask.call_args_list[1].args
    assert check[1] == "check_owner_intention"
    assert check[3]["statement"] == message["text"]
    assert check[3]["action"] == "book a double room for Tariq"


def test_change_in_same_message_reaches_verifier(ask):
    ask.side_effect = [picks("A", "return the kettle"), {"outstanding": "no"}]
    assert (
        reader.discover([turn("I'll return the kettle. Actually scratch that.")]) == []
    )
    assert ask.call_args_list[1].args[3]["later"] == {"A": "Actually scratch that."}


def test_time_reference_is_not_a_cancellation_of_another_job(ask):
    ask.side_effect = [picks("A", "prime the remaining wall")]
    response = reader.discover(
        [
            turn("I promised to prime the remaining wall."),
            turn("The first wall was finished this morning.", "next"),
        ]
    )
    assert response[0]["action"] == "prime the remaining wall"


def test_promise_is_about_the_work_not_whether_i_made_a_promise(ask):
    ask.side_effect = [picks("A", "Did I promise to bind the blue album?")]
    text = "I promised to bind the blue album."
    assert reader.discover([turn(text)]) == [
        {"message_id": "private_ref_0", "quote": text, "action": "bind the blue album"}
    ]


@pytest.mark.parametrize(
    "context, expected",
    [
        ("The cousins need three stories tonight.", True),
        ("The neighbours need three stories tomorrow.", False),
    ],
)
def test_same_turn_context_cannot_rewrite_an_owner_quote(ask, context, expected):
    text = "I'll read the third story to them."
    ask.side_effect = [picks("A", "read the third story to the cousins tonight")]
    result = reader.discover([turn(context + " " + text)])
    assert result == (
        [
            {
                "message_id": "private_ref_0",
                "quote": text,
                "action": "read the third story to them",
            }
        ]
        if expected
        else []
    )


@pytest.mark.parametrize("extra, count", [("before rehearsal", 1), ("for Jude", 2)])
def test_later_timing_refines_a_task_but_a_new_recipient_does_not(ask, extra, count):
    base = "wash the striped shirts"
    full = base + " " + extra
    ask.side_effect = [picks("A", base), {"outstanding": "yes"}, picks("B", full)]
    result = reader.discover(
        [
            turn("I'll " + base + "."),
            turn("I still need to " + full + ".", "last", thread="later"),
        ]
    )
    assert len(result) == count
    assert result[-1]["message_id"] == "last" and result[-1]["action"] == full


def test_most_recent_evidence_by_message_not_thread_order(ask):
    task = "sort the photographs"
    ask.side_effect = [picks("C", task), picks("B", task), {"outstanding": "yes"}]
    result = reader.discover(
        [
            turn("hello"),
            turn("I'll " + task + ".", "b", thread="earlier"),
            turn("I still need to " + task + ".", "c"),
        ]
    )
    assert len(result) == 1 and result[0]["message_id"] == "c"


@pytest.mark.parametrize("amount", ["last three", "final 3"])
def test_named_remainder_replaces_original_across_threads(ask, amount):
    task = "pack all eight sample books"
    rest = f"pack the {amount} sample books"
    ask.side_effect = [picks("A", task), picks("B", rest)]
    result = reader.discover(
        [
            turn("I have to " + task + "."),
            turn(
                "Five already packed. I still need to " + rest + ".",
                "b",
                thread="update",
            ),
        ]
    )
    assert [r["action"] for r in result] == [rest]


def test_past_interval_is_not_a_remainder(ask):
    task = "pack eight sample books"
    ask.side_effect = [picks("A", task), {"outstanding": "yes"}]
    result = reader.discover(
        [
            turn("I have to " + task + "."),
            turn("I need to pack books because I lost the last three days.", "b"),
        ]
    )
    assert [r["action"] for r in result] == [task]


@pytest.mark.parametrize("noun, keep", [("badges", False), ("supper", True)])
def test_short_handoff_requires_same_object(ask, noun, keep):
    task = "design the badges for the opening"
    later = f"Rae will handle the {noun} instead. Handed the whole thing over."
    ask.side_effect = [picks("A", task), picks()]
    result = reader.discover(
        [turn("I agreed to " + task + "."), turn(later, "b", thread="update")]
    )
    assert bool(result) == keep
