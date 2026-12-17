"""Project Mira's dated records into a read-only brief, using local wall times."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo


def _local(value: str | None) -> datetime | None:
    if not isinstance(value, str) or len(value) < 16 or value[10] not in "T ":
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp if stamp.tzinfo is None else None


def _one(rows: list[dict], **fields) -> dict | None:
    """Ambiguous references support no derived claim."""
    matches = [r for r in rows if all(r.get(k) == v for k, v in fields.items())]
    return matches[0] if len(matches) == 1 else None


def _departure(data: dict, event: dict, start: datetime) -> datetime | None:
    """Only the reviewed, one-day walk has a known travel time in this demo."""
    # The walk belongs to the same studio appointment even after a rename.
    if event["id"] != "studio":
        return None
    walk = _one(
        data["knowledge"],
        kind="constraint",
        event=event["id"],
        applies_on=start.date().isoformat(),
    )
    if not walk or walk.get("id") != "walk-time" or walk.get("minutes") != 10:
        return None
    source = _one(data["messages"], id=walk.get("source"))
    if not source or source.get("author") != "owner":
        return None
    sent = _local(source.get("at"))
    if (
        sent
        and sent.date() == start.date() - timedelta(days=1)
        and source.get("text") == "I need ten minutes to walk to studio tomorrow."
    ):
        return start - timedelta(minutes=walk["minutes"])
    return None


def _room_update(
    data: dict, event: dict, start: datetime, now: datetime
) -> dict | None:
    """Recheck the annotated change against the complete reviewed mail format."""
    change = _one(data.get("updates", []), event=event["id"], field="location")
    if (
        not change
        or not change.get("mail")
        or change.get("old") != event.get("location")
    ):
        return None
    mail = _one(data["mail"], id=change["mail"])
    if not mail or mail.get("from") != "studio@example.invalid":
        return None
    received = _local(mail.get("received"))
    if not received or received.date() != start.date() or received > now:
        return None

    # This message uses "today", a whole hour and a room number in the same hall.
    # Never infer a change from keywords, a partial quote or a different message.
    old, new = change.get("old"), change.get("new")
    if not isinstance(old, str) or not isinstance(new, str) or old == new:
        return None
    hall, _, room = old.rpartition(" ")
    new_hall, _, new_room = new.rpartition(" ")
    if (
        not hall
        or hall != new_hall
        or not room.isdecimal()
        or not new_room.isdecimal()
        or start.time() != time(start.hour)
    ):
        return None
    hour = f"{start.hour % 12 or 12} {'am' if start.hour < 12 else 'pm'}"
    body = (
        f"Today's {hour} {event['title']} will meet in {new} instead of {room}. "
        "Same building and time."
    )
    if mail.get("body") != body or mail.get("subject") != f"Room update for {start:%A}":
        return None
    return {
        "subject": mail["subject"],
        "received": received.isoformat(),
        "body": mail["body"],
        "location": new,
    }


def _note(value: object) -> dict[str, str]:
    return {"note": value} if isinstance(value, str) and value.strip() else {}


def project(data: dict, now: datetime, *, checked_travel: bool = False) -> dict:
    """Show today's commitments and the approaching exam, without booking a gap."""
    if now.tzinfo is not None:
        now = now.astimezone(ZoneInfo(data["time_zone"])).replace(tzinfo=None)
    midnight = datetime.combine(now.date(), time.min)
    tomorrow = midnight + timedelta(days=1)
    mail_available = data.get("mail_available") is True and isinstance(
        data.get("mail"), list
    )
    items = []
    stops = []
    has_departure = False
    studio_ended = False
    times_valid = True
    for event in data["calendar"]:
        start, end = _local(event.get("start")), _local(event.get("end"))
        if not start or not end or end <= start:
            times_valid = False
            continue
        upcoming = start >= tomorrow
        if end <= midnight or (upcoming and event["id"] != "exam"):
            continue
        leave = update = None
        if not upcoming and _one(data["calendar"], id=event["id"]):
            leave = _departure(data, event, start)
            if mail_available:
                update = _room_update(data, event, start, now)
        if not upcoming and end > now:
            stops.append(leave or start)
            has_departure |= leave is not None
        if leave and end <= now:
            studio_ended = True
        items.append(
            {
                "kind": "upcoming" if upcoming else "event",
                **({"plan_work": True} if event.get("plan_work") is True else {}),
                **({"item_id": event["item_id"]} if event.get("item_id") else {}),
                "title": event["title"],
                **_note(event.get("description")),
                "start": start.isoformat(),
                "end": end.isoformat(),
                "location": event.get("location"),
                "leave_at": leave.isoformat() if leave else None,
                "update": update,
                **({"idea_id": event["idea_id"]} if event.get("idea_id") else {}),
            }
        )

    for reminder in data["reminders"]:
        if reminder["done"]:
            continue
        due = _local(reminder.get("due"))
        if not due:
            times_valid = False
            continue
        if due.date() != now.date():
            continue
        if due >= now:
            stops.append(due)
        items.append(
            {
                "kind": "reminder",
                **({"item_id": reminder["item_id"]} if reminder.get("item_id") else {}),
                "title": reminder["text"],
                **_note(reminder.get("note")),
                "start": due.isoformat(),
                "end": None,
                "location": None,
                "leave_at": None,
                "update": None,
            }
        )

    # A due point bounds the current opening but has no assumed duration.
    # Without a checked departure, a calendar start alone cannot promise free time.
    minutes = None
    stop = min(stops, default=None)
    if stop and stop <= now:
        minutes = 0
    elif times_valid and (checked_travel or has_departure or studio_ended):
        minutes = ((stop or tomorrow) - now) // timedelta(minutes=1)
    return {
        "items": sorted(items, key=lambda item: item["start"]),
        "mail_available": mail_available,
        "minutes_free": minutes,
    }
