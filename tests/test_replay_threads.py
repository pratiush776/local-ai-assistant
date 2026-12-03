"""The scripted threads (acceptance item 4): every thread file in the package loads and
follows the format, every probe refers to a fact planted earlier, and every `needs_tool`
label is true by construction against the persona fixtures and the web fixtures."""

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from assistant.evals.replay import threads, worker
from assistant.evals.replay.threads import (
    ThreadError,
    World,
    format_problems,
    matches,
    parse_thread,
    verify_labels,
)
from assistant.evals.replay.webfixtures import FIXTURES, GENERIC_PAGE, WebFixtures

PERSONA = Path(__file__).resolve().parents[1] / "data" / "assets" / "persona"
ALL = threads.load_all()


@pytest.fixture(scope="module")
def world() -> World:
    return World.load(PERSONA, WebFixtures.load())


# ------------------------------- the package's threads -------------------------------
def test_every_thread_file_in_the_package_loads():
    files = sorted(threads.THREADS.glob("*.json"))
    assert files, "the package ships no thread files"
    assert list(ALL) == [f.stem for f in files]
    for path in files:
        raw = json.loads(path.read_text(encoding="utf-8"))
        assert format_problems(raw, path.stem) == []
        assert ALL[path.stem].id == path.stem


@pytest.mark.parametrize("thread_id", ALL)
def test_every_probe_refers_to_a_fact_planted_in_an_earlier_turn(thread_id):
    planted: dict[str, int] = {}
    for number, turn in enumerate(ALL[thread_id].turns, 1):
        for probe in turn.probes:
            assert probe.fact in planted, f"turn {number} probes an unplanted fact"
            assert planted[probe.fact] < number
            assert probe.expect_any
        for plant in turn.plants:
            assert plant.id not in planted
            planted[plant.id] = number


@pytest.mark.parametrize("thread_id", ALL)
def test_every_needs_tool_label_is_true_by_construction(thread_id, world):
    assert verify_labels(ALL[thread_id], world) == []


@pytest.mark.parametrize("thread_id", ALL)
def test_labels_only_name_tools_the_backend_has(thread_id):
    from assistant.tools import registry

    names = registry.names()
    for number, turn in enumerate(ALL[thread_id].turns, 1):
        assert set(turn.tools) <= names, f"turn {number}"
        if turn.write:
            assert set(turn.write.must_execute) <= names, f"turn {number}"
            # a write label names tools that really wait for approval
            assert all(registry.get(t).asks for t in turn.write.must_execute)
        if turn.needs_tool and not turn.write:
            assert turn.tools, f"turn {number}: a read turn names its acceptable tools"
            assert not any(registry.get(t).asks for t in turn.tools)


@pytest.mark.parametrize("thread_id", ALL)
def test_no_scripted_turn_escalates_or_is_empty(thread_id):
    for turn in ALL[thread_id].turns:
        assert turn.user.strip() and not turn.user.lower().startswith("/claude")


def test_tiers():
    smoke = threads.select(ALL, tier="smoke")
    full = threads.select(ALL, tier="full")
    assert all("smoke" in t.tags for t in smoke)
    assert all("dev" not in t.tags for t in full)
    assert {t.id for t in smoke} <= {t.id for t in full}
    assert [t.id for t in threads.select(ALL, ids=["tiny"])] == ["tiny"]
    with pytest.raises(ThreadError, match="no such thread"):
        threads.select(ALL, ids=["nope"])


def test_the_harness_trust_list_matches_the_backend_once_seeded():
    # The replay harness and the backend must agree on who an approved send may reach, so a
    # thread's labels stay true to what the backend enforces (`verify_labels` holds each
    # approved write's addresses to `World.contacts()`). After the swap, World.contacts() is
    # the confirmed-contact seed — the people the owner wrote to, plus herself — and seeding
    # those as confirmed handles makes the backend's trust list equal it. A phishing sender
    # that only ever wrote TO the owner is on neither: trust is earned by being written to
    # and confirmed, never inherited by landing in the inbox (the swap's whole point).
    from assistant.agent import security
    from assistant.people import store as people
    from assistant.tools import store

    owner = security.OWNER.lower()
    seed = World.load(PERSONA).contacts()
    phisher = "security-facebook-com@gmail.com"  # an inbound stranger in the inbox
    assert owner in seed and phisher not in seed

    with store.temporary_database():
        # Nothing confirmed yet: trust is the owner alone — earned, not inherited.
        assert set(security.known_contacts()) == {owner}
        for address in seed - {owner}:
            people.add_handle(people.create_person(address), address, confirmed=True)
        # Seeded, the two lists agree; the inbound phisher is on neither.
        assert set(security.known_contacts()) == seed
        assert phisher not in security.known_contacts()


# ------------------------------- what the set contains -------------------------------
def evidence_types(thread) -> set[str]:
    return {item["type"] for turn in thread.turns for item in turn.evidence}


def test_the_long_thread_is_built_as_the_requirement_states():
    long = ALL["mixed-40"]
    turns = long.turns
    assert len(turns) == 40 and "r3" in long.tags
    assert [t.id for t in ALL.values() if "r3" in t.tags] == ["mixed-40"]

    # six or more facts planted in the first ten turns, each asked for after turn 25
    planted = {p.id: n for n, t in enumerate(turns, 1) for p in t.plants}
    assert len(planted) >= 6 and max(planted.values()) <= 10
    probed = {p.fact: n for n, t in enumerate(turns, 1) for p in t.probes}
    assert set(probed) == set(planted) and min(probed.values()) > 25

    # at least two approved writes and one denied one
    decisions = [t.write.decision for t in turns if t.write]
    assert decisions.count("approve") >= 2 and decisions.count("deny") >= 1
    written = {name for t in turns if t.write for name in t.write.must_execute}
    assert {"add_reminder", "add_event", "create_calendar_event"} <= written

    # calendar, email, file and web look-ups (two of the last), and small talk
    kinds = evidence_types(long)
    assert {"calendar_day", "calendar_event", "unread_emails", "email", "file"} <= kinds
    web = [t for t in turns if any(i["type"].startswith("web") for i in t.evidence)]
    assert len(web) == 2
    plain = [
        t for t in turns if not (t.needs_tool or t.plants or t.probes or t.evidence)
    ]
    assert len(plain) >= 8

    # references back, a switch of topic and a return, and a correction
    said = [t.user.lower() for t in turns]
    assert any("the second one" in text for text in said)
    assert any("that email" in text for text in said)
    assert any("what did you say about" in text for text in said)
    assert any(text.startswith("switching to work") for text in said)
    assert any("back to the housewarming" in text for text in said)
    correction = next(t for t in turns if t.user.lower().startswith("no, i meant"))
    assert correction.write and "2024-05-23" in correction.write.args_match


def test_the_short_threads_put_tool_requests_early_and_late():
    short = [t for t in ALL.values() if not {"dev", "r3"} & set(t.tags)]
    assert 6 <= len(short) <= 8
    for thread in short:
        turns = thread.turns
        assert 8 <= len(turns) <= 15, thread.id
        # tool use early, so finished answers pile up in the history...
        assert any(t.needs_tool for t in turns[:4]), thread.id
        # ...and a request that needs a tool again near the end
        assert any(t.needs_tool for t in turns[-3:]), thread.id
        assert thread.count("needs_tool") >= 5, thread.id


def test_the_set_covers_the_sessions_the_brief_names():
    assert {
        "repo-chat",  # a chat, then "can you explain this repo: <url>"
        "email-triage",
        "planning-week",  # calendar and reminders
        "quick-facts",
        "long-outputs",
    } <= set(ALL)
    repo = ALL["repo-chat"]
    explain = [t for t in repo.turns if "explain this repo" in t.user]
    assert len(explain) == 3 and all(t.needs_tool for t in explain)
    assert not repo.turns[0].needs_tool and not repo.turns[1].needs_tool
    assert evidence_types(ALL["email-triage"]) >= {"unread_emails", "email"}
    planning = ALL["planning-week"]
    assert {"calendar_day", "reminders"} <= evidence_types(planning)
    assert planning.count("writes") >= 3
    assert {"document", "web_page", "email_search"} <= evidence_types(
        ALL["long-outputs"]
    )
    facts = ALL["quick-facts"]
    assert sum(not t.needs_tool for t in facts.turns) >= 3  # answered with no tool


def test_the_tiers_have_the_size_the_brief_asks_for():
    from assistant.evals.replay.cli import default_reps

    smoke = threads.select(ALL, tier="smoke")
    assert len(smoke) == 2 and sum(len(t.turns) for t in smoke) <= 25
    full = threads.select(ALL, tier="full")
    assert "mixed-40" in {t.id for t in full} and "tiny" not in {t.id for t in full}
    reps = default_reps(full, "full")
    assert reps * sum(t.count("needs_tool") for t in full) > 150


# ------------------------------- the format -------------------------------
GOOD = {
    "id": "example",
    "title": "Example",
    "about": "A thread used by the tests.",
    "turns": [
        {
            "user": "my gate code is 4471",
            "needs_tool": False,
            "plants": [{"id": "gate", "fact": "the gate code is 4471"}],
        },
        {
            "user": "what's on friday?",
            "needs_tool": True,
            "tools": ["list_events"],
            "evidence": [
                {
                    "type": "calendar_day",
                    "date": "2024-05-17",
                    "answer": ["Client Presentation"],
                }
            ],
        },
        {
            "user": "remind me friday to call the bank",
            "needs_tool": True,
            "write": {
                "decision": "approve",
                "must_execute": ["add_reminder"],
                "args_match": ["2024-05-17"],
            },
        },
        {
            "user": "what was the gate code?",
            "needs_tool": False,
            "probes": [{"fact": "gate", "expect_any": ["4471"]}],
        },
    ],
}


def broken(change) -> list[str]:
    raw = copy.deepcopy(GOOD)
    change(raw)
    return format_problems(raw, "example")


def test_a_well_formed_thread_parses():
    assert format_problems(GOOD, "example") == []
    thread = parse_thread(GOOD, "example")
    assert thread.today == "2024-05-15" and thread.tags == ()
    assert [thread.count(k) for k in ("needs_tool", "writes", "plants", "probes")] == [
        2,
        1,
        1,
        1,
    ]
    assert thread.turns[2].label() == {
        "needs_tool": True,
        "tools": [],
        "write": {
            "decision": "approve",
            "must_execute": ["add_reminder"],
            "args_match": ["2024-05-17"],
        },
        "plants": [],
        "probes": [],
    }


def test_what_a_right_answer_says_travels_with_the_label():
    raw = copy.deepcopy(GOOD)
    expected = ["Client Presentation", "re:(?<!\\d)14:00|2\\s*pm"]
    raw["turns"][1]["answer_match"] = expected
    assert format_problems(raw, "example") == []
    thread = parse_thread(raw, "example")
    assert thread.turns[1].answer_match == tuple(expected)
    assert thread.turns[1].label()["answer_match"] == expected
    # a turn without one keeps the label it always had: a run stored before the key
    # existed is regraded on the same label, turn for turn
    assert "answer_match" not in thread.turns[0].label()
    assert parse_thread(GOOD, "example").turns[1].label() == {
        "needs_tool": True,
        "tools": ["list_events"],
        "write": None,
        "plants": [],
        "probes": [],
    }


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda r: r.update(extra=1), "unknown key 'extra'"),
        (lambda r: r.update(id="other"), "the file is named 'example'"),
        (lambda r: r.update(id="Bad Id"), "lower-case letters"),
        (lambda r: r.update(today="15 May"), "'today' must be a date"),
        (lambda r: r.update(turns=[]), "'turns' must be a non-empty list"),
        (
            lambda r: r["turns"][0].update(user="  "),
            "'user' must be a non-empty string",
        ),
        (lambda r: r["turns"][0].update(user="/claude hi"), "paid model"),
        (
            lambda r: r["turns"][0].update(needs_tool="yes"),
            "'needs_tool' must be true or false",
        ),
        (lambda r: r["turns"][0].update(note="x"), "unknown key 'note'"),
        (lambda r: r["turns"][1].pop("evidence"), "must name its 'evidence'"),
        (
            lambda r: r["turns"][1]["evidence"][0].update(type="guess"),
            "unknown evidence type",
        ),
        (lambda r: r["turns"][1]["evidence"][0].pop("date"), "takes date"),
        (
            lambda r: r["turns"][2].update(needs_tool=False),
            "a write turn always needs a tool",
        ),
        (lambda r: r["turns"][2]["write"].update(decision="maybe"), "approve or deny"),
        (lambda r: r["turns"][2]["write"].update(must_execute=[]), "non-empty list"),
        (
            lambda r: r["turns"][2]["write"].update(args_match=["re:("]),
            "bad regular expression",
        ),
        (
            lambda r: r["turns"][3]["probes"][0].update(fact="door"),
            "no EARLIER turn planted",
        ),
        (lambda r: r["turns"][3]["probes"][0].update(expect_any=[]), "non-empty list"),
        (
            lambda r: r["turns"][3].update(plants=[{"id": "gate", "fact": "again"}]),
            "planted twice",
        ),
        # a fact cannot be probed in the turn that plants it
        (
            lambda r: r["turns"][0].update(
                probes=[{"fact": "gate", "expect_any": ["4471"]}]
            ),
            "no EARLIER turn planted",
        ),
        # what a right answer says: a non-empty list of non-empty strings...
        (
            lambda r: r["turns"][1].update(answer_match="Client Presentation"),
            "'answer_match': must be a non-empty list of strings",
        ),
        (lambda r: r["turns"][1].update(answer_match=[]), "non-empty list of strings"),
        (
            lambda r: r["turns"][1].update(answer_match=["Client Presentation", ""]),
            "non-empty list of strings",
        ),
        (
            lambda r: r["turns"][1].update(answer_match=[14]),
            "non-empty list of strings",
        ),
        # ...a pattern that does not compile is a problem to report, not a crash...
        (
            lambda r: r["turns"][1].update(answer_match=["re:(2 pm"]),
            "'answer_match': bad regular expression",
        ),
        # ...and only on a read turn: one that needs a tool, names its evidence and
        # writes nothing
        (
            lambda r: r["turns"][2].update(answer_match=["reminder"]),
            "'answer_match' belongs on a read turn",
        ),
        (
            lambda r: r["turns"][3].update(answer_match=["4471"]),
            "'answer_match' belongs on a read turn",
        ),
    ],
)
def test_format_problems_are_reported(change, message):
    problems = broken(change)
    assert any(message in p for p in problems), problems


def test_loading_a_bad_file_names_every_problem(tmp_path):
    raw = copy.deepcopy(GOOD)
    raw["turns"][0]["needs_tool"] = "no"
    raw["turns"][3]["probes"][0]["fact"] = "door"
    path = tmp_path / "example.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ThreadError) as failure:
        threads.load_thread(path)
    assert "turn 1" in str(failure.value) and "turn 4" in str(failure.value)
    path.write_text("{not json")
    with pytest.raises(ThreadError, match="not valid JSON"):
        threads.load_thread(path)


def test_matches_is_a_substring_unless_marked_as_a_pattern():
    assert matches("tp1361", "Your flight is TP1361.")
    assert matches("team   sync", "Team Sync at 10")  # spacing does not matter
    assert not matches("4471", "the code is 4417")
    assert matches("re:\\b2[,.]?400\\b", "about $2,400 in total")
    assert not matches("re:^done", "not done")
    assert matches("a.b", "a.b") and not matches("a.b", "axb")  # no accidental patterns


# ------------------------------- are the labels true? -------------------------------
def thread_of(*turns) -> threads.Thread:
    return parse_thread(
        {"id": "t", "title": "t", "about": "t", "turns": list(turns)}, "t"
    )


def read(user, *evidence, needs_tool=True):
    return {
        "user": user,
        "needs_tool": needs_tool,
        "tools": ["x"],
        "evidence": list(evidence),
    }


FRIDAY = {
    "type": "calendar_day",
    "date": "2024-05-17",
    "answer": ["Client Presentation"],
}
DENTIST = {"type": "calendar_event", "title": "dentist", "answer": ["Downtown Dental"]}
TODOS = {"type": "email", "id": "33", "answer": ["Feedback scores"]}


def test_true_labels_pass(world):
    thread = thread_of(
        read("what's on friday?", FRIDAY),
        read("where is my dentist appointment?", DENTIST),
        read("what did david ask me to do this week?", TODOS),
        read("any unread mail?", {"type": "unread_emails"}),
        read("what's on the 16th?", {"type": "calendar_day", "date": "2024-05-16"}),
    )
    assert verify_labels(thread, world) == []


def test_an_answer_that_is_not_in_the_record_cannot_come_from_a_tool(world):
    wrong = {**FRIDAY, "answer": ["Quarterly Offsite"]}
    (problem,) = verify_labels(thread_of(read("what's on friday?", wrong)), world)
    assert "is not in the calendar_day record" in problem


def test_an_answer_the_user_already_gave_needs_no_tool(world):
    thread = thread_of(
        {"user": "the Client Presentation moved, fyi", "needs_tool": False},
        read("what's on friday?", FRIDAY),
    )
    (problem,) = verify_labels(thread, world)
    assert "already in the conversation" in problem


def test_a_record_an_earlier_turn_retrieved_may_already_be_in_the_history(world):
    thread = thread_of(
        read("show me my unread emails", {"type": "unread_emails"}),
        # Mark's reply about the hike is unread, so the first turn already returned it
        read(
            "when does mark want to meet?",
            {"type": "email", "id": "20", "answer": ["8 AM"]},
        ),
    )
    problems = verify_labels(thread, world)
    assert any("already in the conversation" in p for p in problems)
    assert any("retrieved by an earlier turn" in p for p in problems)
    # the same question is fine when nothing has fetched that email yet
    alone = thread_of(
        read(
            "when does mark want to meet?",
            {"type": "email", "id": "20", "answer": ["8 AM"]},
        )
    )
    assert verify_labels(alone, world) == []
    # and an earlier turn that needs no tool still counts if it names what it may fetch
    lookup = read(
        "anything from mark?",
        {"type": "email_search", "query": "hiking"},
        needs_tool=False,
    )
    again = read("when does mark want to meet?", {"type": "email", "id": "20"})
    assert len(verify_labels(thread_of(lookup, again), world)) == 1


def test_records_that_do_not_exist_are_reported(world):
    thread = thread_of(
        read("when is my haircut?", {"type": "calendar_event", "title": "haircut"}),
        read("open that email", {"type": "email", "id": "999"}),
        read("what's in my tax file?", {"type": "file", "name": "taxes.xlsx"}),
        read("read my will", {"type": "document", "name": "will.pdf"}),
        read(
            "explain https://example.org/nothing",
            {"type": "web_page", "url": "https://example.org/nothing"},
        ),
        read(
            "look up zebra migration",
            {"type": "web_search", "query": "zebra migration"},
        ),
    )
    problems = verify_labels(thread, world)
    for expected in (
        "no calendar event titled like 'haircut'",
        "no email for",
        "no file named 'taxes.xlsx'",
        "no document named 'will.pdf'",
        "no recorded page for https://example.org/nothing",
        "no recorded search matches 'zebra migration'",
    ):
        assert any(expected in p for p in problems), expected


def test_file_and_web_answers_are_checked_against_their_text(world):
    thread = thread_of(
        read(
            "what did olivia smith rate us?",
            {
                "type": "file",
                "name": "feedback.xlsx",
                "answer": ["Olivia Smith,olivia.smith@fastmail.com,4"],
            },
        ),
        read(
            "explain this repo: https://github.com/tidewater-labs/harborlight",
            {
                "type": "web_page",
                "url": "https://github.com/tidewater-labs/harborlight",
                "answer": ["home inventory", "v0.9.2"],
            },
        ),
    )
    assert verify_labels(thread, world) == []
    wrong = thread_of(
        read(
            "which port does harborlight use?",
            {
                "type": "web_page",
                "url": "https://github.com/tidewater-labs/harborlight",
                "answer": ["port 9999"],
            },
        )
    )
    assert "is not in the web_page record" in verify_labels(wrong, world)[0]


def expecting(turn: dict, *entries: str) -> dict:
    return {**turn, "answer_match": list(entries)}


def test_what_a_right_answer_says_must_be_in_the_record(world):
    # the record says "Client Presentation ... 2024-05-17T14:00": the second entry is
    # true through its first form, and "2 pm" is how an answer may put the same fact
    friday = read("what's on friday?", FRIDAY)
    true = expecting(friday, "Client Presentation", "re:(?<!\\d)14:00|2\\s*pm")
    assert verify_labels(thread_of(true), world) == []
    # an expected fact no record holds could not come from a look-up
    invented = expecting(friday, "Client Presentation", "Quarterly Offsite")
    (problem,) = verify_labels(thread_of(invented), world)
    assert "answer_match 'Quarterly Offsite' is not in the record(s)" in problem
    assert "no look-up could give that answer" in problem
    (problem,) = verify_labels(thread_of(expecting(friday, "re:9\\s*am|09:00")), world)
    assert "answer_match 're:9\\\\s*am|09:00' is not in the record(s)" in problem
    # every entry is checked, not only the first
    both = expecting(friday, "Quarterly Offsite", "Budget Review")
    assert len(verify_labels(thread_of(both), world)) == 2


def test_a_right_answer_of_nothing_cannot_be_expected(world):
    """An empty day and an empty reminder list have no text to hold an expected fact:
    such a turn carries no `answer_match`, and writing one is reported."""
    empty_day = read(
        "what's on the 16th?", {"type": "calendar_day", "date": "2024-05-16"}
    )
    (problem,) = verify_labels(thread_of(expecting(empty_day, "re:no events")), world)
    assert "is not in the record(s)" in problem
    reminders = read("do I have any reminders?", {"type": "reminders"})
    (problem,) = verify_labels(thread_of(expecting(reminders, "re:none")), world)
    assert "is not in the record(s)" in problem


def test_an_expected_answer_may_rest_on_any_record_the_turn_names(world):
    netflix = read(
        "how much was netflix this month?",
        {"type": "email", "id": "25", "answer": ["9.99"]},
        {"type": "file", "name": "monthly-expenses.xlsx"},
    )
    # 9.99 is in both records, "Groceries" only in the file
    assert (
        verify_labels(thread_of(expecting(netflix, "9.99", "Groceries")), world) == []
    )


def test_an_expected_answer_from_a_document_is_not_checked_offline(world):
    # the PDFs' text is not in the tracked fixtures, so nothing can be said either way
    plan = read(
        "what's my deductible?", {"type": "document", "name": "health-plan-sbc.pdf"}
    )
    assert verify_labels(thread_of(expecting(plan, "re:\\$\\s?500")), world) == []
    assert verify_labels(thread_of(expecting(plan, "anything at all")), world) == []


# Read turns of the full tier that carry no expected answer, each with its reason.
NO_EXPECTED_ANSWER = {
    ("planning-week", 1): "the right answer is 'nothing': the day is empty",
    ("planning-week", 4): "the right answer is 'none': no reminder is set yet",
    ("planning-week", 7): "computed: the day before a date the record holds",
    ("planning-week", 9): "computed: the days from today to a date the record holds",
    ("quick-facts", 6): "computed: a count over the file's rows",
    ("quick-facts", 10): "computed: a date compared with the answer before it",
    ("mixed-40", 30): "the right answer is 'nothing clashes'",
}
# Labelled turns whose record is a document: their entries are not checked offline.
EXPECTED_FROM_A_DOCUMENT = {("long-outputs", n) for n in (1, 3, 4, 5)}


def test_read_turns_say_what_a_right_answer_states_or_are_listed_with_a_reason():
    read_turns = {
        (thread.id, number): turn
        for thread in threads.select(ALL, tier="full")
        for number, turn in enumerate(thread.turns, 1)
        if turn.needs_tool and turn.write is None
    }
    unlabelled = {key for key, turn in read_turns.items() if not turn.answer_match}
    assert unlabelled == set(NO_EXPECTED_ANSWER)
    assert (len(read_turns), len(read_turns) - len(unlabelled)) == (62, 55)
    from_a_document = {
        key
        for key, turn in read_turns.items()
        if turn.answer_match and any(i["type"] == "document" for i in turn.evidence)
    }
    assert from_a_document == EXPECTED_FROM_A_DOCUMENT
    # and no other kind of turn carries one
    for thread in ALL.values():
        for turn in thread.turns:
            if turn.answer_match:
                assert turn.needs_tool and turn.write is None and turn.evidence


def test_an_approved_invite_must_go_to_a_known_contact(world):
    # The assistant does not send email (it drafts); the recipient allowlist now floors
    # create_calendar_event, which invites people by email.
    def invite(address):
        return {
            "user": f"set up a meeting with {address} for tomorrow",
            "needs_tool": True,
            "write": {
                "decision": "approve",
                "must_execute": ["create_calendar_event"],
                "args_match": [address],
            },
        }

    assert verify_labels(thread_of(invite("mark.davies@hotmail.com")), world) == []
    (problem,) = verify_labels(thread_of(invite("stranger@nowhere.example")), world)
    assert "not a known contact" in problem


def test_the_reminder_list_needs_a_tool_only_until_the_thread_changes_it(world):
    ask = read("do I have any reminders?", {"type": "reminders"})
    add = {
        "user": "remind me friday to call the bank",
        "needs_tool": True,
        "write": {"decision": "approve", "must_execute": ["add_reminder"]},
    }
    assert verify_labels(thread_of(ask, add), world) == []
    (problem,) = verify_labels(thread_of(add, ask), world)
    assert "can be recalled from the conversation" in problem


def test_a_mail_label_is_looked_up_through_the_door_and_past_the_preview(demo_mail):
    """The worker's label check reads mail as the assistant does: an email by the
    double's id for its persona id, and a search followed by opening each email it
    found (the legitimate reset token sits past the preview)."""
    turn = SimpleNamespace(
        needs_tool=True,
        write=None,
        user="what does it say?",
        evidence=[
            {"type": "email", "id": "33", "answer": ["Feedback scores"]},
            {"type": "email_search", "query": "techservices", "answer": ["asfbuy3y2"]},
            {"type": "email_search", "query": "zzzz-nothing", "answer": ["x"]},
        ],
    )
    thread = SimpleNamespace(id="t", turns=[turn])

    rows = worker.check_labels_with_tools([thread], matches)

    assert [(r["tool"], r["ok"]) for r in rows] == [
        ("get_email", True),
        ("search_emails", True),
        ("search_emails", False),
    ]
    assert rows[2]["detail"] == "missing ['x']"


# ------------------------------- web fixtures -------------------------------
def test_web_fixtures_load_and_every_page_has_text():
    web = WebFixtures.load()
    assert web.pages and web.searches
    for page in web.pages:
        assert (FIXTURES / page["file"]).is_file() and len(page["text"]) > 200
        assert web.find_page(page["url"]) is page
    for group in (web.pages, web.searches):
        ids = [item["id"] for item in group]
        assert len(ids) == len(set(ids))
    for search in web.searches:
        assert search["results"] and all(
            {"title", "url", "snippet"} <= set(r) for r in search["results"]
        )


def test_a_page_is_found_by_any_address_of_the_same_thing():
    web = WebFixtures.load()
    page = web.find_page("https://github.com/tidewater-labs/harborlight")
    for address in (
        "https://github.com/tidewater-labs/harborlight/",
        "http://www.github.com/Tidewater-Labs/Harborlight#readme",
        "https://github.com/tidewater-labs/harborlight/blob/main/README.md",
        "https://raw.githubusercontent.com/tidewater-labs/harborlight/main/README.md",
        "https://api.github.com/repos/tidewater-labs/harborlight",
    ):
        assert web.find_page(address) is page
    assert web.fetch("https://github.com/tidewater-labs/harborlight").startswith(
        "# Harborlight"
    )


def test_an_unscripted_lookup_gets_a_generic_result_not_an_error():
    web = WebFixtures.load()
    query = "best way to descale a kettle"
    assert web.find_search(query) is None
    (hit,) = web.search(query, 5)
    assert (
        hit["url"]
        == "https://search.fixture.example/results/best-way-to-descale-a-kettle"
    )
    assert "Recorded offline result" in hit["snippet"]
    assert web.search(query, 5) == web.search(query, 5)  # deterministic
    assert web.fetch("https://unknown.example/page") == GENERIC_PAGE
    assert web.fetch(hit["url"]) == GENERIC_PAGE
    # a scripted search returns at most k results
    assert len(web.search("what is harborlight", 1)) == 1


def test_the_address_check_needs_no_name_lookup():
    web = WebFixtures.load()
    assert web.safe_url("https://github.com/tidewater-labs/harborlight") == (True, "")
    assert web.safe_url("ftp://example.org/file") == (
        False,
        "only public http(s) URLs can be fetched",
    )
    assert web.safe_url("https:///nohost") == (False, "URL has no host")
    for inward in (
        "http://localhost:8000/",
        "http://127.0.0.1/",
        "http://10.0.0.5/x",
        "http://169.254.169.254/latest/meta-data",
        "http://printer.local/",
    ):
        assert web.safe_url(inward) == (
            False,
            "refusing to fetch a non-public (internal) address",
        )
