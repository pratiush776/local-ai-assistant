"""No AppleScript, sleeping, live database, browser, or model needed."""

import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from assistant import clock
from assistant.api import app as api
from assistant.jobs import control, notify
from assistant.jobs import reminder_alerts as alerts
from assistant.jobs.notify import post as _actual_post
from assistant.tools import reminders, store

DAY = "2026-12-15"
NOW = datetime.fromisoformat(DAY + "T12:00:00-05:00")


@pytest.fixture
def post(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(store, "CALENDAR_SEED", tmp_path / "absent.json")
    monkeypatch.delenv("ASSISTANT_TODAY")
    monkeypatch.delenv("ASSISTANT_REMINDER_ALERTS", raising=False)
    monkeypatch.setattr(clock, "local_now", lambda: NOW)
    monkeypatch.setattr(notify, "supported", lambda: True)
    monkeypatch.setattr(control, "_ENABLED", True)
    post = Mock(return_value=True)
    monkeypatch.setattr(notify, "post", post)
    return post


@pytest.fixture
def poll(post):
    store.init_db()
    return lambda: alerts.poll(store.DB_PATH, Mock(away=lambda: None))


def add(at="12:00", day=DAY):
    reminders._add_reminder("Private title", day, at, "Private note")


def claims():
    with store.connect() as db:
        return [
            tuple(r)
            for r in db.execute(
                "SELECT reminder_id,due,attempts FROM reminder_alerts ORDER BY reminder_id,due"
            )
        ]


def test_due_minute_once_across_ticks_and_restart(post, poll, monkeypatch):
    add()
    before = dict(reminders._row(1))
    monkeypatch.setattr(clock, "local_now", lambda: NOW - timedelta(seconds=1))
    poll()
    post.assert_not_called()
    monkeypatch.setattr(clock, "local_now", lambda: NOW)
    poll()
    # A fresh connection and scheduler after restart must see the same claim.
    alerts.poll(store.DB_PATH, Mock(away=lambda: None))
    assert dict(reminders._row(1)) == before
    post.assert_called_once_with("Splash", "Open Splash to review your reminders.")


def test_web_scheduler_starts_with_a_check_after_each_restart(post, monkeypatch):
    store.init_db()
    add("11:45")
    observed = threading.Event()
    real_poll = alerts.poll

    def watch(*args):
        real_poll(*args)
        observed.set()

    monkeypatch.setattr(alerts, "poll", watch)
    for _ in range(2):
        observed.clear()
        keeper = Mock(away=lambda: None)
        sweeps = api._sweeps(store.DB_PATH, Mock(), Mock(), threading.Lock(), keeper)
        sweeps.start()
        try:
            assert observed.wait(timeout=3)
        finally:
            sweeps.shutdown()
    post.assert_called_once()


def test_wake_catches_up_in_one_batch_ignores_stale_untimed_and_invalid(post, poll):
    add("11:59", "2026-12-14")  # older than a local day
    add("12:00", "2026-12-14")
    add("23:59", "2026-12-14")
    add("00:00")
    add(None)
    add("12:01")
    with store.connect() as db:
        db.execute("INSERT INTO reminders(date,time) VALUES (?, '11:78')", (DAY,))
    poll()
    poll()
    post.assert_called_once()
    assert [r[0] for r in claims()] == [2, 3, 4]


def test_recheck_after_edit_completion_delete_or_removing_time(post, poll, monkeypatch):
    for _ in range(4):
        add()
    reminders._update_reminder(1, time="12:15")
    reminders._update_reminder(2, done=True)
    reminders._delete_reminder(3)
    reminders._update_reminder(4, time="")
    poll()
    post.assert_not_called()
    monkeypatch.setattr(clock, "local_now", lambda: NOW + timedelta(minutes=15))
    poll()
    post.assert_called_once()
    assert claims() == [(1, DAY + "T12:15", 1)]


def test_snoozing_rearms_once_renaming_and_rolling_back_do_not(post, poll, monkeypatch):
    add()
    poll()
    reminders._update_reminder(1, text="New title")
    poll()
    reminders._update_reminder(1, time="13:00")
    poll()
    post.assert_called_once()
    monkeypatch.setattr(clock, "local_now", lambda: NOW + timedelta(hours=1))
    poll()
    reminders._update_reminder(1, time="12:00")
    poll()
    assert post.call_count == 2
    reminders._delete_reminder(1)
    assert claims() == []


def test_concurrent_workers_share_a_claim_and_release_db_before_dispatch(post, poll):
    add()
    started = threading.Barrier(2)

    def race():
        started.wait(timeout=5)
        poll()

    def dispatch(*args):
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
        return True

    post.side_effect = dispatch
    with ThreadPoolExecutor(2) as pool:
        runs = [pool.submit(race) for _ in range(2)]
        for run in runs:
            run.result()
    post.assert_called_once()
    assert claims() == [(1, DAY + "T12:00", 1)]


@pytest.mark.parametrize("failure", [False, FileNotFoundError()])
def test_definite_failure_can_retry_then_recover(post, poll, failure):
    add()
    post.side_effect = [failure, True]
    for _ in range(5):
        poll()
    assert post.call_count == 2
    assert claims() == [(1, DAY + "T12:00", 2)]


def test_failures_are_bounded_and_do_not_suppress_a_new_alert(post, poll):
    add()
    post.return_value = False
    for _ in range(8):
        poll()
    assert post.call_count == alerts.MAX_ATTEMPTS
    post.return_value = True
    add()
    poll()
    poll()
    assert post.call_count == alerts.MAX_ATTEMPTS + 1


def test_failed_dispatch_is_rechecked_before_retry(post, poll):
    add()
    add()
    post.return_value = False
    poll()
    reminders._update_reminder(1, done=True)
    reminders._update_reminder(2, time="14:30")
    poll()
    post.assert_called_once()


def test_ambiguous_timeout_never_repeats_or_blocks_new_due_items(post, poll):
    add()
    post.side_effect = [subprocess.TimeoutExpired("fake", 1), True]
    poll()
    poll()
    post.assert_called_once()
    add()
    poll()
    assert post.call_count == 2


def test_disabled_or_away_leaves_claims_untouched_then_catches_up(
    post, poll, monkeypatch
):
    add()
    assert alerts.enabled()
    for switch in ("pause", "pinned", "disabled", "unsupported"):
        with monkeypatch.context() as patch:
            if switch == "pause":
                patch.setattr(control, "_ENABLED", False)
            elif switch == "pinned":
                patch.setenv("ASSISTANT_TODAY", DAY)
            elif switch == "disabled":
                patch.setenv("ASSISTANT_REMINDER_ALERTS", "0")
            else:
                patch.setattr(notify, "supported", lambda: False)
            assert not alerts.enabled()
            poll()
    alerts.poll(store.DB_PATH, Mock(away=lambda: {"kind": "video"}))
    post.assert_not_called()
    poll()
    post.assert_called_once()


def test_poll_does_not_create_the_database_or_seed_tool_tables(post):
    keeper = Mock(away=lambda: None)
    alerts.poll(store.DB_PATH, keeper)
    assert not store.DB_PATH.exists()
    store.DB_PATH.touch()
    alerts.poll(store.DB_PATH, keeper)
    assert store.DB_PATH.stat().st_size == 0
    post.assert_not_called()


def test_notification_adapter_reports_command_status(monkeypatch):
    run = Mock()
    monkeypatch.setattr(notify, "supported", lambda: True)
    monkeypatch.setattr(notify.subprocess, "run", run)
    run.return_value.returncode = 1
    assert not notify.post("Splash", "A reminder")
    run.return_value.returncode = 0
    assert notify.post("Splash", "A reminder")
    assert run.call_args.kwargs["timeout"] == 5


def test_terminated_notification_process_is_not_a_safe_retry(post, poll, monkeypatch):
    """A signal can arrive after delivery. Retrying risks a second banner."""
    add()
    monkeypatch.setattr(notify, "post", _actual_post)
    process = Mock(return_value=Mock(returncode=-15))
    monkeypatch.setattr(notify.subprocess, "run", process)
    for _ in range(3):
        poll()
    assert process.call_count == 1
    assert claims() == [(1, DAY + "T12:00", 1)]


@pytest.mark.parametrize(
    "day,due,following,checks",
    [
        pytest.param(
            "2026-03-08",
            "02:10",
            "03:05",
            [
                ("01:59-05:00", 0),
                ("03:00-04:00", 1),
                ("03:01-04:00", 1),
                ("03:05-04:00", 2),
            ],
            id="spring-forward-catches-skipped-minute",
        ),
        pytest.param(
            "2026-11-01",
            "01:15",
            "02:10",
            [
                ("01:14-04:00", 0),
                ("01:15-04:00", 1),
                ("01:00-05:00", 1),
                ("01:15-05:00", 1),
                ("01:59-05:00", 1),
                ("02:10-05:00", 2),
            ],
            id="fall-back-does-not-repeat-hour",
        ),
    ],
)
def test_daylight_saving_transition(
    day, due, following, checks, post, poll, monkeypatch
):
    add(due, day)
    add(following, day)
    expected = [(1, day + "T" + due, 1), (2, day + "T" + following, 1)]
    for current, deliveries in checks:
        instant = datetime.fromisoformat(day + "T" + current)
        monkeypatch.setattr(clock, "local_now", lambda moment=instant: moment)
        poll()
        assert post.call_count == deliveries, current
        assert claims() == expected[:deliveries], current
