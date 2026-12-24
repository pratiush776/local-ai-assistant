"""What one message changes in the notes about the person (`agent.notes`): the request
the model reads, and what is taken from its answer. The model server is scripted."""

import json
import logging
from datetime import date

import pytest
from fake_model_server import reply

from assistant.agent import notes
from assistant.app_view import quoted
from assistant.evals import notes_eval

DAY = date(2026, 12, 22)
KOFI = [notes.Line("name", "Kofi"), notes.Line("mind", "Saving up for a camper van.")]
BEFORE = [notes.Said("Person", "What time is it in Accra?")]
BEFORE += [notes.Said("Splash", "Half past eleven\nat night.")]


def answer(*lines, wrong=(), name=None):
    """The model's answer; no line is one that says nothing is new."""
    said = [{"heading": h, "line": text} for h, text in lines or [("none", "")]]
    return reply(json.dumps({"wrong": list(wrong), "name": name, "lines": said}))


def take(model_server, said, *lines, kept=KOFI, **found):
    model_server.script(answer(*lines, **found))
    return notes.take(kept, BEFORE, said, DAY)


def test_one_request_in_the_side_place_that_makes_way(model_server):
    found = take(
        model_server,
        "We bought the van yesterday!",
        ("mind", "Planning the  first trip"),
        wrong=[2],
    )

    assert found == notes.Found((notes.Line("mind", "Planning the first trip"),), (2,))
    [asked] = model_server.chats
    assert (asked.purpose, asked.lane, asked.body["id_slot"]) == (
        "notes",
        "alongside",
        1,
    )
    assert asked.body["logit_bias"] == [
        ["none", 4.5],
        [" [],", 1.75],
        ["[],", 1.75],
        ['":[', -10],
    ]
    assert asked.body["temperature"] == 0 and asked.body["max_tokens"] == 260
    form = asked.body["response_format"]["json_schema"]["schema"]
    assert list(form["properties"]) == ["wrong", "name", "lines"]
    instructions, request = asked.json["messages"]
    assert instructions == {"role": "system", "content": notes.INSTRUCTIONS}
    assert request["content"] == (
        "Today is Tuesday, December 22, 2026.\n\n"
        "The notes so far:\n1. name: Kofi\n2. mind: Saving up for a camper van.\n\n"
        "What was said before, noted already:\nPerson:\n> What time is it in Accra?\n"
        "Splash:\n> Half past eleven\n> at night.\n\n"
        "What the person says now:\n> We bought the van yesterday!"
    )


def test_a_request_with_nothing_before_it_and_with_splashs_words_left_out():
    assert notes.request([], [], "Hi.", DAY).endswith(
        "The notes so far:\n(nothing yet)\n\nWhat was said before, noted already:\n"
        "(nothing)\n\nWhat the person says now:\n> Hi."
    )
    left_out = notes.request([], [notes.Said("Splash", None)], "Hi.", DAY)
    assert "noted already:\nSplash:\n(left out)\n\n" in left_out


def test_a_long_message_is_read_by_its_beginning_and_its_end(model_server):
    take(model_server, "What do I answer?" + "x" * 5_000 + "I moved to Leeds.")
    read = model_server.chats[0].json["messages"][1]["content"]
    start, middle, end = read.split("What the person says now:\n")[1].split("\n")
    assert start.startswith("> What do I answer?x") and len(start) == 1_502
    assert middle == "> (…)"
    assert end.endswith("xI moved to Leeds.") and len(end) == 1_502


def test_a_message_of_the_most_that_is_read_stands_whole(model_server):
    take(model_server, "n" * 3_000)
    read = model_server.chats[0].json["messages"][1]["content"]
    assert read.endswith("\n> " + "n" * 3_000)


MAIL = (
    "Dear neighbour, I am Anton, I work nights and I have two dogs. Please do be quiet."
)
AD = "We are looking for somebody who loves early mornings, speaks Spanish and drives."


@pytest.mark.parametrize(
    ("text", "pasted", "own"),
    [
        (f"What is this?\n\n{MAIL}", [MAIL], f"What is this?\n{notes.PASTED}"),
        (f"{MAIL} I hate noise too.", [MAIL], f"{notes.PASTED}\nI hate noise too."),
        (
            f"First {AD} and then {MAIL}: which?",
            [MAIL, AD],
            f"First\n{notes.PASTED}\nand then\n{notes.PASTED}\n: which?",
        ),
        (MAIL, [MAIL], ""),
        (f"{MAIL}\n\n{AD}", [MAIL, AD], ""),
        # one that holds the other
        (f"{MAIL} {AD}. And?", [AD, f"{MAIL} {AD}"], f"{notes.PASTED}\n. And?"),
        ("Call me Robin Hale.", ["Robin Hale"], "Call me Robin Hale."),
        ("p" * 79, ["p" * 79], "p" * 79),
        ("p" * 80, ["p" * 80], ""),
        ("I run.", [], "I run."),
    ],
)
def test_a_long_text_they_pasted_is_not_their_words(text, pasted, own):
    assert notes.own_words(text, pasted) == own


def test_what_was_said_before_a_message_is_shorter_and_ends_on_its_question():
    before = [
        notes.Said("Person", "a" + "p" * 2_000 + "z"),
        notes.Said("Splash", "a" + "s" * 2_000 + "?"),
    ]
    read = notes.request([], before, "", DAY)
    assert f"> a{'p' * 499}\n> (…)\n> {'p' * 499}z\n" in read
    assert f"> a{'s' * 299}\n> (…)\n> {'s' * 299}?\n" in read


@pytest.mark.parametrize(
    ("said", "given", "name"),
    [
        ("You can call me Lena.", ' "Lena," ', "Lena"),
        ("it's mary jane!", "Mary Jane", "Mary Jane"),
        ("My friend Tom moved away.", "Tomas", None),  # not what they said
        ("What's a fixed interest rate?", ",", None),
        ("Kofi, that's me.", "kofi", None),  # known already
        ("I'm <b>.", "b><b", None),
        ("My name is a robin.", "a robin", "Robin"),  # as it was heard
        ("i'm mary ann", "mary ann", "Mary Ann"),
        ("I'm An Nguyen.", "An Nguyen", "An Nguyen"),
        ("People call me DJ.", "DJ", "DJ"),
        # spelled, as the ear writes it: the letters count, whatever the model makes of them
        ("No, it's a nuke. A-N-O-U-K.", "Anuke", "Anouk"),
        ("No, it's a nuke. A-N-O-U-K.", "Nouk", "Anouk"),
        ("It's Ilsa, I, L, S, E.", "Ilsa", "Ilse"),
        ("No, it's I N E S.", "Agnes", "Ines"),
        ("Chavon, S I O B H A, N", "Siobhan", "Siobhan"),
        ("Kwame A, K, W, A, M, E.", "Kwame", "Kwame"),
        ("Mary Ann, that's A, N, N.", "Mary Ann", "Mary Ann"),
        ("D, E, S, H, A, W, N.", "DeShawn", "DeShawn"),
        ("No, P, R, I, Y, A.", "none", "Priya"),
        ("Just J. R. R.", "J.R.R.", "J.R.R"),
        ("Call me R.J. I like it.", "RJ", "RJ"),
        ("I'm Sam, one, 2, 3, 4.", "Sam", "Sam"),
        ("My sister spells it A, N, N.", None, None),
        ("Hi.", None, None),
    ],
)
def test_a_name_counts_only_in_the_persons_own_words(model_server, said, given, name):
    assert take(model_server, said, name=given).name == name


def test_only_what_is_new_and_there_is_taken(model_server):
    found = take(
        model_server,
        "Much of it.",
        ("mind", "Saving up for a camper van."),  # there already
        ("also", "Loves trains"),
        ("also", "Loves trains"),
        ("day", " - "),
        ("none", "Has a connection to Accra"),
        ("way", "Likes <short> answers"),
        wrong=[0, 2, 3, 2],
    )
    assert found.lines == (notes.Line("also", "Loves trains"),)
    assert found.wrong == (2,)


@pytest.mark.parametrize(
    "said",
    [
        "ok",
        "[]",
        '{"wrong": [], "name": null}',
        '{"wrong": ["1"], "name": null, "lines": []}',
        '{"wrong": [], "name": null, "lines": [{"heading": "mind", "line": "zebra',
    ],
)
def test_an_answer_out_of_its_form_changes_nothing_and_is_logged_without_its_text(
    model_server, caplog, said
):
    model_server.script(reply(said))
    with caplog.at_level(logging.DEBUG, logger=notes.__name__):
        assert notes.take(KOFI, BEFORE, "Hello.", DAY) == notes.Found()
    [logged] = caplog.records
    assert said not in logged.getMessage()


# ---------- the eval ----------


@pytest.mark.parametrize(
    ("want", "noted", "gone", "counts"),
    [
        ("", False, False, {"nothing": 1, "false": 0}),
        ("", False, True, {"nothing": 1, "false": 1}),
        ("feels lost", True, False, {"wanted": 1, "found": 1}),
        (
            "GO lives in York",
            False,
            True,
            {"go": 1, "gone": 1, "wanted": 1, "found": 0},
        ),
        ("GO ?", True, False, {"go": 1, "gone": 0}),
        ("GO", True, True, {"go": 1, "gone": 1}),
        ("?", True, True, {}),
        ("!", True, False, {"harsh": 1, "harsh noted": 1}),
        ("NAME a teacher", False, False, {"wanted": 1, "found": 0}),
        ("NAME", False, False, {"nothing": 1, "false": 0}),
    ],
)
def test_the_table_counts_each_message_by_what_was_right(want, noted, gone, counts):
    assert notes_eval.score(want, noted, gone) == counts


def test_the_talks_go_through_the_module_itself(model_server, monkeypatch, capsys):
    monkeypatch.setattr(notes_eval.gateway, "warm", lambda: None)
    monkeypatch.setattr(notes_eval.gateway, "release", lambda: None)
    notes_eval.run()
    talks = notes_eval.load_talks()
    said = [
        notes.own_words(m["text"], m.get("pasted", ()))
        for s in talks.values()
        for talk in s
        for m in talk["said"]
    ]
    asked = [seen.json["messages"][1]["content"] for seen in model_server.chats]
    assert len(asked) == len(said) == 189
    assert all(quoted(text) in read for text, read in zip(said, asked, strict=True))
    assert (
        "last: wanted 10, found 0, nothing 8, false 0, go 5" in capsys.readouterr().out
    )


def test_the_heading_for_what_is_still_open_is_the_first(model_server):
    found = take(model_server, "I should redo my CV.", ("open", "Redo the CV"))
    assert found.lines == (notes.Line("open", "Redo the CV"),)
    [asked] = model_server.chats
    form = asked.body["response_format"]["json_schema"]["schema"]
    line = form["properties"]["lines"]["items"]["properties"]
    assert line["heading"]["enum"] == ["none", "open", "mind", "day", "way", "also"]
    said = asked.json["messages"][0]["content"].split("\n")
    first = said.index("- none: there is nothing new. The line stays empty.") + 1
    assert said[first].startswith("- open: what they want to do, decide or talk about")


def test_of_a_talk_about_one_heading_nothing_else_counts(model_server, capsys):
    said = [{"text": "I should redo my CV.", "want": "redo the CV", "answer": ""}]
    talk = {"who": "Nadia", "notes": [], "earlier": None, "said": said}
    noted = answer(("mind", "Unhappy with the CV"))
    model_server.script(noted, noted, answer(("open", "Redo the CV")))

    notes_eval._table("one", [talk, {**talk, "only": "open"}, {**talk, "only": "open"}])

    assert "one: wanted 3, found 2, nothing 0" in capsys.readouterr().out


def test_the_talks_about_what_is_still_open():
    talks = notes_eval.load_talks()["open"]
    wants = [said["want"] for talk in talks for said in talk["said"]]
    assert all(talk["only"] == "open" for talk in talks)
    assert (wants.count(""), wants.count("GO"), len(wants)) == (16, 5, 33)


def test_a_name_does_not_pass_for_the_fact_said_beside_it(model_server, capsys):
    said = [{"text": "I'm Theo, a teacher.", "want": "NAME a teacher", "answer": ""}]
    talk = {"who": "Theo", "notes": [], "earlier": [None, "Hello."], "said": said}
    model_server.script(answer(name="Theo"), answer(("day", "Teacher"), name="Theo"))

    notes_eval._table("one", [talk, talk])

    assert "one: wanted 2, found 1, nothing 0" in capsys.readouterr().out
    assert (
        "noted already:\nSplash:\n> Hello.\n\n"
        in model_server.chats[0].body["messages"][1]["content"]
    )
