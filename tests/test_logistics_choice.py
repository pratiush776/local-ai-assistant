"""A decision changes with evidence and actual time. It never creates a booking."""

from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from assistant.today.logistics_choice import decide

NOW = datetime(2030, 1, 8, 8, 40)


def stamp(hm, day=0):
    return (NOW + timedelta(days=day)).date().isoformat() + "T" + hm + ":00"


def event(key, start, end, **kw):
    return {"id": key, "title": key, "start": start, "end": end, **kw}


def notice(key, provider, sent, cutoff, ready_by, **kw):
    return {
        "id": key,
        "provider": provider,
        "published": sent,
        "cutoff": cutoff,
        "ready_by": ready_by,
        **kw,
    }


@pytest.fixture
def events():
    return [
        event("Band rehearsal", stamp("10:30", 1), stamp("12:00", 1)),
        event("Class", stamp("10:00"), stamp("11:00"), leave_at=stamp("09:50")),
    ]


@pytest.fixture
def case():
    return {
        "event_id": "Band rehearsal",
        "subject": "instrument rentals",
        "primary": "Oak Music",
        "ready_at": stamp("11:30"),
        "offers": [
            notice(
                "original",
                "Oak Music",
                stamp("10:00", -1),
                stamp("16:00"),
                stamp("09:00", 1),
            ),
            notice(
                "backup", "Willow", stamp("13:25", -1), stamp("15:00"), stamp("16:30")
            ),
            notice(
                "revision", "Oak Music", stamp("05:50"), stamp("10:00"), stamp("16:00")
            ),
            notice("later", "Willow", stamp("09:10"), stamp("13:00"), stamp("16:00")),
        ],
    }


def test_newest_verified_alternative_respects_publication_clock(case, events):
    original = deepcopy((case, events))
    first = decide(case, events, NOW)
    assert first["state"] == "fallback" and first["question"] is None
    assert first["source_ids"] == ["original", "revision", "backup"]
    assert "Oak Music" in first["summary"] and "10 AM" in first["summary"]
    assert "Willow" in first["summary"] and "3 PM" in first["summary"]
    assert "instrument rentals" in first["summary"]
    assert "11:30 AM" in first["next_step"] and "4:30 PM" in first["reason"]
    second = decide(case, events, NOW.replace(hour=9, minute=10))
    assert "1 PM" in second["summary"] and "3 PM" not in second["summary"]
    assert "previous cutoff was 3 PM" in second["reason"]
    assert second["source_ids"] == ["original", "revision", "backup", "later"]
    assert (case, events) == original
    case["offers"].reverse()
    assert decide(case, events, NOW) == first


def test_already_solved_or_event_missing_or_over_is_quiet(case, events):
    assert decide(case, events, NOW, handled=True) is None
    assert decide(case, events[1:], NOW) is None
    assert decide(case, events + [events[0]], NOW) is None
    assert decide(case, events, datetime.fromisoformat(stamp("10:30", 1))) is None
    assert decide({}, events, NOW) is None
    assert decide(case | {"primary": "Other"}, events, NOW) is None


def test_unchanged_or_relaxed_and_workable_is_quiet(case, events):
    original, backup, revision, _ = case["offers"]
    assert not decide(case | {"offers": [original, backup]}, events, NOW)
    relaxed = revision | {"cutoff": stamp("17:00"), "ready_by": stamp("17:30")}
    assert not decide(case | {"offers": [original, backup, relaxed]}, events, NOW)


def test_earlier_but_still_open_keeps_the_usual_route(case, events):
    result = decide(case | {"ready_at": stamp("09:40")}, events, NOW)
    assert result["state"] == "warning"
    assert "10 AM" in result["summary"]
    assert "4 PM" in result["reason"]
    assert "9:40 AM" in result["next_step"]
    assert result["source_ids"] == ["original", "revision"]
    assert "Willow" not in str(result)


def test_free_ten_minutes_includes_travel_and_overlapping_events(case, events):
    # Class starts at 10, but travel from 9:50 leaves only nine minutes free.
    early = case | {"ready_at": stamp("09:41")}
    result = decide(early, events, NOW)
    assert result["state"] == "fallback" and "11 AM" in result["next_step"]
    commitments = events + [
        event("B", stamp("11:49"), stamp("12:20")),
        event("A", stamp("11:38"), stamp("11:55")),
        event("C", stamp("12:28"), stamp("15:30")),
    ]
    blocked = decide(case, commitments, NOW)
    assert blocked["state"] == "warning" and "backup" in blocked["summary"]
    assert "12:20 PM" in decide(case, commitments[:-1], NOW)["next_step"]


def test_exact_last_start_is_valid_then_ages_out(case, events):
    at = NOW.replace(hour=12, minute=50)
    result = decide(case, events, at)
    assert result["state"] == "fallback"
    assert "now" in result["next_step"]
    expiry = datetime.fromisoformat(result["until"])
    assert expiry == at + timedelta(seconds=1)
    assert decide(case, events, expiry)["state"] == "warning"


def test_after_backup_cutoff_explain_why_the_latest_route_expired(case, events):
    result = decide(case, events, NOW.replace(hour=13, minute=15))
    assert result["state"] == "warning"
    assert "Willow" in result["reason"] and "1 PM" in result["reason"]
    assert "3 PM" not in str(result) and "submit to" not in result["next_step"]


@pytest.mark.parametrize("value", [None, "invalid", stamp("14:00") + "Z"])
def test_uncertain_latest_notice_never_revives_an_earlier_offer(case, events, value):
    case["offers"][-1]["cutoff"] = value
    blocked = decide(case, events, NOW.replace(hour=10))
    assert blocked["state"] == "warning" and "backup" not in blocked["source_ids"]
    assert "later" in blocked["source_ids"]
    case["offers"][2]["ready_by"] = value
    result = decide(case, events, NOW)
    assert result["state"] == "warning" and result["source_ids"] == ["revision"]
    assert "10 AM" not in str(result) and "4 PM" not in str(result)


def test_conflicting_latest_primary_notices_are_not_a_choice(case, events):
    case["offers"].append(case["offers"][2] | {"id": "other", "cutoff": stamp("11:00")})
    result = decide(case, events, NOW)
    assert result["state"] == "warning" and "disagree" in result["reason"]
    assert set(result["source_ids"]) == {"other", "revision"}
    assert "Willow" not in str(result)
    case["offers"].reverse()
    assert decide(case, events, NOW) == result


def test_ambiguous_or_unverified_backup_is_unavailable(case, events):
    case["offers"].extend(
        [
            case["offers"][1] | {"id": "conflict", "cutoff": stamp("11:50")},
            case["offers"][1]
            | {"id": "private", "provider": "Private", "approved": False},
            case["offers"][1] | {"id": "rumor", "provider": "Other", "official": False},
        ]
    )
    result = decide(case, events, NOW)
    assert result["state"] == "warning"
    assert set(result["source_ids"]) == {"original", "revision", "backup", "conflict"}


@pytest.mark.parametrize("completion", [stamp("10:30", 1), stamp("10:31", 1)])
def test_a_tight_or_late_finish_is_not_recommended(case, events, completion):
    case["offers"][1]["ready_by"] = completion
    assert decide(case, events, NOW)["state"] == "warning"


def test_choose_balanced_margin_over_last_possible_cutoff(case, events):
    case["offers"].append(
        notice("late", "Late", stamp("08:00"), stamp("17:00"), stamp("10:29", 1))
    )
    assert "Willow" in decide(case, events, NOW)["summary"]


def test_ask_only_for_an_unknown_that_changes_a_decision(case, events):
    missing = case | {"ready_at": None}
    answer = decide(missing, events, NOW)
    assert answer["state"] == "question" and answer["question"].count("?") == 1
    assert "?" not in answer["summary"]
    assert "9:40 AM" in answer["reason"] and answer["next_step"] is None
    assert "Willow" not in str(answer)
    # After the regular deadline a different answer could still enable the backup.
    alternate = decide(missing, events, NOW.replace(hour=11))
    assert alternate["state"] == "question" and "Willow" in alternate["reason"]
    too_late = decide(missing, events, NOW.replace(hour=18))
    assert too_late["state"] == "warning" and not too_late["question"]


def test_leave_time_can_rule_out_a_late_backup(case, events):
    case["offers"][1]["ready_by"] = stamp("10:00", 1)
    assert decide(case, events, NOW)["state"] == "fallback"
    events[0]["leave_at"] = stamp("09:45", 1)
    result = decide(case, events, NOW)
    assert result["state"] == "warning"
    assert "departure" in result["next_step"]


@pytest.mark.parametrize("field", ["start", "end", "leave_at"])
def test_bad_calendar_never_suggests_free_time(case, events, field):
    events[1][field] = "not a date"
    assert decide(case, events, NOW) is None


@pytest.mark.parametrize(
    "closed",
    [
        {"status": "CANCELLED"},
        {"status": "canceled"},
        {"done": True},
        {"completed": True},
    ],
)
def test_inactive_appointments_suppress_the_need_or_release_a_gap(case, events, closed):
    assert decide(case, [events[0] | closed], NOW) is None
    assert decide(case | closed, events, NOW) is None
    blocked = event("Meeting", stamp("11:30"), stamp("15:30"))
    assert decide(case, events + [blocked], NOW)["state"] == "warning"
    assert decide(case, events + [blocked | closed], NOW)["state"] == "fallback"


def test_latest_withdrawal_overrides_even_explicit_hours_until_reinstated(case, events):
    case["offers"][2]["withdrawn"] = True
    result = decide(case, events, NOW)
    assert result["state"] == "fallback" and "withdrew" in result["summary"]
    assert result["source_ids"] == ["revision", "backup"]
    assert "10 AM" not in str(result)
    case["offers"][1]["withdrawn"] = True
    result = decide(case, events, NOW)
    assert result["state"] == "warning" and result["last_start"] is None
    assert "Willow withdrew" in result["reason"]
    later = decide(case, events, NOW.replace(hour=10))
    assert later["state"] == "fallback" and later["source_ids"] == ["revision", "later"]


@pytest.mark.parametrize("minutes", [None, 0, -5, True, "20", 2.5])
def test_unknown_round_trip_cannot_enable_a_route_or_a_readiness_question(
    case, events, minutes
):
    usual = dict(case["offers"][0], pickup_required=True, pickup_minutes=minutes)
    pending = case | {"ready_at": None, "offers": [usual]}
    result = decide(pending, events, NOW)
    assert result["state"] == "warning" and result["question"] is None
    assert result["last_start"] is None
    assert "pickup" in result["next_step"] and "round trip" in result["reason"]
    pending["offers"].append(case["offers"][1])
    result = decide(pending, events, NOW)
    assert result["state"] == "question" and "Willow" in result["reason"]
    result = decide(pending | {"ready_at": stamp("11:30")}, events, NOW)
    assert result["state"] == "fallback" and "Willow" in result["summary"]


def test_unknown_backup_pickup_is_a_warning_unless_another_option_is_verified(
    case, events
):
    case["offers"][1].update(pickup_required=True, pickup_minutes=None)
    result = decide(case, events, NOW)
    assert result["state"] == "warning" and result["question"] is None
    assert "Willow" in result["next_step"] and "round trip" in result["next_step"]
    case["offers"].append(
        notice("alt", "Linden", stamp("08:00"), stamp("12:00"), stamp("16:30"))
    )
    answer = decide(case, events, NOW)
    assert answer["state"] == "fallback" and "Linden" in answer["summary"]
    assert "backup" not in answer["source_ids"]


@pytest.mark.parametrize(
    "update", [{"pickup_required": True, "pickup_minutes": 20}, {"withdrawn": True}]
)
def test_same_time_disagreement_cannot_be_resolved_by_input_order(case, events, update):
    case["offers"].append(case["offers"][1] | {"id": "other"} | update)
    result = decide(case, events, NOW)
    assert result["state"] == "warning" and "disagree" in result["reason"]
    assert {"backup", "other"} <= set(result["source_ids"])
    case["offers"].reverse()
    assert decide(case, events, NOW) == result


def test_return_at_departure_just_fits_until_the_departure_moves(case, events):
    case["offers"][1].update(
        pickup_required=True, pickup_minutes=30, ready_by=stamp("09:00", 1)
    )
    events[0].update(leave_at=stamp("10:00", 1), travel_minutes=30)
    events.extend(
        [
            event("Train", stamp("09:05", 1), stamp("09:30", 1)),
            event("Call", stamp("08:50", 1), stamp("09:10", 1)),
        ]
    )
    result = decide(case, events, NOW)
    assert result["state"] == "fallback"
    assert "pickup" in result["reason"] and "9 AM" in result["reason"]
    assert "30-minute round trip" in result["next_step"]
    assert "9:30 AM" in result["next_step"] and "10 AM" in result["next_step"]
    assert "no buffer" in result["next_step"]
    events[0]["leave_at"] = stamp("09:59", 1)
    tight = decide(case, events, NOW)
    assert tight["state"] == "warning" and tight["last_start"] is None
    assert "pickup" in tight["reason"] and "9:59 AM" in tight["reason"]
    assert "departure" in tight["next_step"]


def test_split_pickup_gaps_never_add_up_even_when_they_total_enough(case, events):
    case["offers"][1].update(
        pickup_required=True, pickup_minutes=30, ready_by=stamp("09:30", 1)
    )
    events[0]["travel_minutes"] = 10
    events.append(
        event("Call", stamp("10:00", 1), stamp("10:05", 1), travel_minutes=15)
    )
    blocked = decide(case, events, NOW)
    assert blocked["state"] == "warning" and "30-minute" in blocked["reason"]
    events[-1]["canceled"] = True
    assert decide(case, events, NOW)["state"] == "fallback"


def test_submission_expires_at_last_real_opening_even_before_the_posted_cutoff(
    case, events
):
    events.append(event("Out", stamp("12:00"), stamp("15:15"), travel_minutes=20))
    result = decide(case, events, NOW)
    assert result["state"] == "fallback" and result["last_start"] == stamp("11:30")
    assert "11:30 AM" in result["summary"] and "3 PM" not in result["summary"]
    late = decide(case, events, datetime.fromisoformat(result["until"]))
    assert late["state"] == "warning" and late["last_start"] is None
    assert "ten minutes in a row" in late["reason"]


def test_rank_alternatives_by_real_slack_after_the_trip(case, events):
    case["offers"][1].update(
        pickup_required=True, pickup_minutes=30, ready_by=stamp("09:59", 1)
    )
    case["offers"].append(
        notice("alt", "Linden", stamp("08:00"), stamp("12:00"), stamp("16:30"))
    )
    assert "Linden" in decide(case, events, NOW)["summary"]


def test_explicit_uncertainty_asks_once_when_an_unchanged_option_still_fits(
    case, events
):
    case["offers"] = case["offers"][1:3]
    case["ready_at"] = None
    assert decide(case, events, NOW) is None
    case["readiness_uncertain"] = True
    missing = decide(case, events, NOW)
    assert missing["state"] == "question" and missing["question"].count("?") == 1
    assert missing["last_start"] == stamp("09:40")
    assert decide(case | {"ready_at": stamp("09:40")}, events, NOW) is None
    assert (
        decide(case | {"ready_at": stamp("11:00")}, events, NOW)["state"] == "fallback"
    )
    assert decide(case, events, NOW.replace(hour=16))["state"] == "warning"


def test_urgent_summary_shows_last_real_start_for_backup_or_usual_route(case, events):
    result = decide(case, events, NOW.replace(hour=12, minute=42))
    assert "start your request with Willow by 12:50 PM" in result["summary"]
    assert "the instrument rentals" in result["summary"]
    assert "1 PM" not in result["summary"]
    early = NOW.replace(hour=9, minute=30)
    current = decide(case | {"ready_at": stamp("09:40")}, events, early)
    assert "Start by 9:40 AM" in current["summary"]
    missing = decide(case | {"ready_at": None}, events, early)
    assert "start by 9:40 AM" in missing["summary"]


def test_reminder_splits_time_without_adding_duration(case, events):
    at = NOW.replace(hour=12, minute=45)

    def remind(hm):
        return event("Due", stamp(hm), stamp(hm), kind="reminder")

    split = decide(case, events + [remind("12:52")], at)
    assert split["state"] == "warning" and split["last_start"] is None
    after = decide(case, events + [remind("12:50")], at)
    assert after["last_start"] is None
    shifted = decide(case, events + [remind("12:49")], at)
    assert (
        shifted["last_start"] == stamp("12:50") and "12:50 PM" in shifted["next_step"]
    )
    before = decide(case, events + [remind("12:55")], at)
    assert before["last_start"] == stamp("12:45")
    invalid = event("Invalid", stamp("12:52"), stamp("12:52"))
    assert decide(case, events + [invalid], at) is None


def test_late_pickup_explains_the_return_even_with_an_empty_calendar(case, events):
    case["offers"][1].update(
        pickup_required=True, pickup_minutes=45, ready_by=stamp("10:00", 1)
    )
    result = decide(case, events, NOW)
    assert (
        result["state"] == "warning" and "the instrument rentals" in result["summary"]
    )
    assert "Pickup starts at 10 AM tomorrow" in result["reason"]
    assert (
        "45-minute round trip would run past Band rehearsal at 10:30 AM"
        in result["reason"]
    )
