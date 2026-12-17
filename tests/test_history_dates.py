"""Model input only. Invented records, no network or model."""

import time
from dataclasses import replace
from datetime import date

import pytest

from assistant import clock
from assistant.context import builder, history
from assistant.conversations import record

# These two UTC instants straddle New York midnight before the DST change.
BEFORE = "2026-03-08T04:57:00Z"
AFTER = "2026-03-08T05:02:00+00:00"
SETTINGS = builder.Settings(window=16384)


@pytest.fixture(autouse=True)
def local_day(monkeypatch):
    class LocalDate(date):
        @classmethod
        def today(cls):
            return date(2026, 3, 8)

    try:
        with monkeypatch.context() as patch:
            patch.setenv("TZ", "America/New_York")
            time.tzset()
            patch.setattr(history, "date", LocalDate)
            with clock.pinned("2032-03-01"):
                yield
    finally:
        time.tzset()


def user(i, text, at=BEFORE):
    return record.Entry(i, "chat", str(i), "user", {"text": text, "surface": "gui"}, at)


def test_back_to_rehearsal_after_midnight_and_a_topic_change(tmp_path):
    db = tmp_path / "history.db"
    first = "Dress rehearsal is Tomorrow at six."
    record.append_user("chat", "a", first, surface="voice", now=BEFORE, db_path=db)
    record.append_assistant(
        "chat",
        "a",
        "Got it.",
        stop_reason="stop",
        tokens_read=320,
        now=BEFORE,
        db_path=db,
    )
    record.append_user(
        "chat", "b", "What is 7 squared?", surface="gui", now=AFTER, db_path=db
    )
    record.append_assistant(
        "chat", "b", "49.", stop_reason="stop", tokens_read=370, now=AFTER, db_path=db
    )
    record.append_user(
        "chat", "c", "Is rehearsal today?", surface="gui", now=AFTER, db_path=db
    )
    entries = record.entries("chat", db_path=db)
    options = {"instructions": clock.date_line(), "tools": None, "settings": SETTINGS}
    prior = builder.build(entries, **options)
    hints = history.day_hints(entries, current_turn="c")
    built = builder.build(entries, day_hints=hints, **options)
    assert built.fits
    assert built.messages[1]["content"] == (
        '[Sent 2032-02-29. Relative to that date, "tomorrow" = 2032-03-01.]\n'
        + prior.messages[1]["content"]
    )
    assert built.messages[0] == prior.messages[0]
    assert built.messages[2:] == prior.messages[2:]
    assert record.entries("chat", db_path=db) == entries
    assert built.sizes.measured == 370
    # Read-ahead before the first new message must see the same prefix.
    old = entries[:2]
    ahead = builder.build(old, day_hints=history.day_hints(old), **options)
    assert ahead.messages == built.messages[:3]
    assert ahead.sizes.measured == 0  # yesterday's count predates the hint


def test_relative_words_use_each_local_send_date():
    # 04:57 UTC is the preceding day under EST, the same day under EDT.
    older = user(1, "Yesterday, today, tonight.", "2026-03-07T04:57:00Z")
    later = user(2, "The day after tomorrow and the day before yesterday.")
    hints = history.day_hints([older, later])
    assert "Sent 2032-02-28" in hints.lines[1]
    assert '"yesterday" = 2032-02-27' in hints.lines[1]
    assert '"today" = 2032-02-28' in hints.lines[1]
    assert '"tonight" = 2032-02-28' in hints.lines[1]
    assert '"day after tomorrow" = 2032-03-02' in hints.lines[2]
    assert '"day before yesterday" = 2032-02-27' in hints.lines[2]
    assert '"tomorrow"' not in hints.lines[2]


def test_no_hint_on_current_same_day_unknown_or_foreign_messages():
    rows = [
        replace(user(1, "Tomorrow"), thread_id="other"),
        user(2, "This spring. Notomorrows."),
        user(3, "Tomorrow", "bad"),
        user(4, "Tomorrow", "2026-03-07T12:00:00"),
        user(5, "Tomorrow", "2026-03-09T21:00:00Z"),
        user(6, "Tomorrow", AFTER),
        user(7, "Later today", "2026-03-09T02:00:00Z"),  # still Mar 8 in New York
    ]
    assert history.day_hints(rows) is None
    assert history.day_hints([user(1, "Tomorrow")], current_turn="1") is None


def test_plan_includes_the_extra_cost_but_never_rewrites_or_revives_history():
    rows = [user(1, "Tomorrow"), user(2, "When?", AFTER)]
    hints = history.day_hints(rows)
    options = {"instructions": "", "tools": None, "settings": SETTINGS}
    plain = builder.build(rows, **options)
    dated = builder.build(rows, day_hints=hints, **options)
    options["settings"] = replace(
        SETTINGS, summarise_above=plain.sizes.before_current_turn, summarise_down_to=100
    )
    assert builder.plan_summary(rows, **options) is None
    plan = builder.plan_summary(rows, day_hints=hints, **options)
    assert plan.before == dated.sizes.before_current_turn
    assert plan.entries == (rows[0],)
    summary = {"what": "summary", "data": {"text": "Digest", "through": 1}}
    rows.append(record.Entry(3, "chat", None, "note", summary, AFTER))
    assert history.day_hints(rows) is None


def test_same_word_used_on_two_days_has_two_distinct_keys():
    old = user(1, "Reading group tomorrow.")
    new = user(2, "What is tomorrow now?", AFTER)
    hints = history.day_hints([old, new], current_turn="2")
    assert '"tomorrow" = 2032-03-01' in hints.lines[1]
    assert '"tomorrow" = 2032-03-02' in hints.lines[2]
    assert history.day_hints([old, new]).lines == hints.lines
    assert history.day_hints([new]) is None


def test_direct_comparison_uses_only_the_matching_user_message():
    old = user(1, "Concert tomorrow.")
    other = user(2, "Tomorrow is when I get the keys.", AFTER)
    q = "I said 'tomorrow' about the concert earlier. Which date did I mean then, and which date is tomorrow now?"
    assert history.date_comparison(q, lambda: [old, other], "3") == (
        "In your message from 2032-02-29, “tomorrow” meant 2032-03-01. Today it means 2032-03-02."
    )
    assert history.date_comparison(q, lambda: [other], "3") is None
    assert (
        history.date_comparison(q + " Move it to Monday.", lambda: [old], "3") is None
    )


def test_conflicting_days_need_one_question_and_unusable_records_are_skipped():
    early = user(1, "Notes yesterday.")
    late = user(2, "Lunch yesterday.", AFTER)
    q = "When I wrote yesterday, what day was that and what day is yesterday now?"
    assert (
        history.date_comparison(q, lambda: [early, late], "3")
        == "Which earlier message with “yesterday” do you mean?"
    )
    assert (
        history.date_comparison(q, lambda: [replace(early, created_at="bad")], "3")
        is None
    )
    assert (
        history.date_comparison(
            q, lambda: [replace(early, thread_id="other"), user(3, q, AFTER)], "3"
        )
        is None
    )
    assert (
        history.date_comparison(q, lambda: [user(1, "The day before yesterday.")], "3")
        is None
    )
