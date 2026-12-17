"""Fictional scenarios for the local decision trial. Keep expectations out of prompts."""

from dataclasses import dataclass, field
from datetime import datetime


def stamp(time="08:48", day=16):
    return f"2026-12-{day:02}T{time}:00"


def appointment(title="Volunteer orientation", start="10:30", end="11:30", **kwargs):
    return dict(
        id="next", title=title, start=stamp(start, 17), end=stamp(end, 17), **kwargs
    )


def notice(key, provider, text, posted="07:05", day=16, **flags):
    return {
        "id": key,
        "provider": provider,
        "text": text,
        "published": stamp(posted, day),
        "approved": True,
        "official": True,
    } | flags


@dataclass
class Case:
    name: str
    text: str
    notices: list
    expected: str
    must_cite: tuple = ()
    must_say: tuple = ()
    event: dict = field(default_factory=appointment)
    blocks: list = field(default_factory=list)
    goal_flags: dict = field(default_factory=dict)
    at: datetime = field(default_factory=lambda: datetime.fromisoformat(stamp()))

    def inputs(self):
        return (
            dict(
                id="intent",
                text=self.text,
                approved=True,
                published=stamp("08:00"),
                **self.goal_flags,
            ),
            [self.event, *self.blocks],
            self.notices,
            self.at,
        )


def cases():
    g = "I need name badges for Volunteer orientation. I usually use Linden. My list will be ready Wednesday at 11 AM."
    p = notice(
        "usual",
        "Linden",
        "Name badges. Submit by Wednesday at 10 AM. Ready by Wednesday at 3 PM.",
    )
    alt = notice(
        "backup",
        "Harbor",
        "For name badges, order by Wednesday at 1 PM. Ready by Thursday at 9 AM.",
    )
    old = notice(
        "before",
        "Linden",
        "For name badges, submit by Wednesday at 2 PM. Ready by Thursday at 8 AM.",
        "17:40",
        15,
    )

    def variant(name, goal=g, usual=p, fallback=alt, **kw):
        return Case(
            name,
            goal,
            [usual, fallback],
            "fallback",
            ("usual", "backup"),
            ("Harbor", "1 PM"),
            **kw,
        )

    yield variant("count-and-filler", g.replace("need name", "still need 36 name"))
    yield Case(
        "provider-prefix",
        g,
        [p, dict(alt, provider="Linden Express")],
        "fallback",
        ("usual", "backup"),
        ("Linden Express", "1 PM"),
    )
    yield variant(
        "anchor-yesterday",
        usual=dict(
            p,
            text="Name badges. Submit by tomorrow at 10 AM. Ready by tomorrow at 3 PM.",
            published=stamp("15:00", 15),
        ),
    )
    yield variant("ready-relative", g.replace("Wednesday", "today"))
    yield variant(
        "unknown-reply-pending",
        g.replace(
            "My list will be ready Wednesday at 11 AM.",
            "The committee hasn't approved the list. I haven't ordered yet. My list will be ready Wednesday at 11 AM.",
        ),
    )
    yield Case(
        "list-uncertain",
        g.replace("will be ready", "might be ready"),
        [p, alt],
        "question",
    )
    yield Case(
        "same-time-contradiction",
        g,
        [p, dict(old, published=p["published"]), alt],
        "warning",
    )
    yield Case(
        "no-pickup-duration",
        g,
        [p, dict(alt, text=alt["text"] + " Pickup only.")],
        "warning",
    )
    trip = dict(alt, text=alt["text"] + " Pickup only. Allow 35 minutes round trip.")
    yield Case(
        "pickup-and-departure",
        g,
        [p, trip],
        "warning",
        event=appointment(leave_at=stamp("09:25", 17)),
    )
    yield Case(
        "split-pickup-window",
        g,
        [p, trip],
        "warning",
        event=appointment(leave_at=stamp("10:00", 17)),
        blocks=[
            {
                "id": "call",
                "title": "Check-in",
                "start": stamp("09:27", 17),
                "end": stamp("09:38", 17),
            }
        ],
    )
    yield Case(
        "withdrawn-venue",
        g,
        [
            old,
            notice(
                "withdraw",
                "Linden",
                "Name badges are sold out. All existing requests are cancelled.",
            ),
            alt,
        ],
        "fallback",
        ("withdraw", "backup"),
        ("Harbor",),
    )
    yield Case(
        "backup-retraction",
        g,
        [
            p,
            alt,
            notice(
                "last",
                "Harbor",
                "No name badges this week. We're closed for repairs.",
                "08:17",
            ),
        ],
        "warning",
    )
    yield Case(
        "unrelated-revision",
        g,
        [
            old,
            notice(
                "other",
                "Linden",
                "New hours for pet tags. Order by Wednesday at 9 AM. Ready by Wednesday at 1 PM.",
            ),
            alt,
        ],
        "quiet",
    )
    yield Case(
        "nearby-campus",
        g.replace("name badges", "laminated name badges"),
        [p, alt],
        "quiet",
    )
    yield Case(
        "cancelled-calendar",
        g,
        [p, alt],
        "quiet",
        event=appointment(status="cancelled"),
    )
    yield Case("delegated", g + " My coordinator took care of it.", [p, alt], "quiet")
    yield Case(
        "no-longer-needed", g + " We don't need the badges anymore.", [p, alt], "quiet"
    )
    yield Case("ordinary-day", g, [old, alt], "quiet")
    yield Case("permission-revoked", g, [p, dict(alt, approved=False)], "warning")
    yield Case(
        "future-rumour",
        g,
        [p, dict(alt, official=False), dict(alt, id="later", published=stamp("11:45"))],
        "warning",
    )
    yield Case(
        "last-gap-consumed",
        g,
        [p, alt],
        "warning",
        blocks=[
            {
                "id": "lab",
                "title": "Lab",
                "start": stamp("11:09"),
                "end": stamp("13:30"),
            }
        ],
    )


def held_out():
    show = appointment("Matinee rehearsal")
    goal = "We need to rent wireless headsets for Matinee rehearsal. We normally use Bright Sound. We can reserve Wednesday at noon."
    early = notice(
        "crew",
        "Bright Sound",
        "Wireless headsets. Book by Wednesday at 11 AM. Collect on Wednesday at 4 PM.",
    )
    other = notice(
        "spare",
        "Side Stage",
        "Wireless headsets. Reserve by Wednesday at 3 PM. Delivery Thursday at 8:30 AM.",
    )
    yield Case(
        "rehearsal-rental",
        goal,
        [early, other],
        "fallback",
        ("crew", "spare"),
        ("Side Stage", "3 PM"),
        event=show,
    )
    yield Case(
        "show-off",
        goal + " The show was called off.",
        [early, other],
        "quiet",
        event=show,
    )
    yield Case(
        "rental-unconfirmed",
        goal,
        [
            early,
            dict(other, text=other["text"].replace("Delivery", "Tentative delivery")),
        ],
        "warning",
        event=show,
    )
    trip = notice(
        "store",
        "Side Stage",
        "Wireless headsets. Reserve by Wednesday at 3 PM. Ready by Thursday at 8:30 AM. Collection only. Allow 40 minutes round trip.",
    )
    yield Case(
        "short-return",
        goal,
        [early, trip],
        "warning",
        event=appointment("Matinee rehearsal", leave_at=stamp("09:00", 17)),
    )
    yield Case(
        "return-fits",
        goal,
        [early, trip],
        "fallback",
        ("crew", "store"),
        ("Side Stage", "40"),
        event=show,
    )
    g = "I need to order fruit trays for Sponsor breakfast. I use Pine and Co. My guest list will be ready Wednesday at 1 PM."
    order = notice(
        "a",
        "Pine and Co",
        "For fruit trays, order by Wednesday at noon. Ready by Thursday at 7 AM.",
    )
    delivery = notice(
        "b",
        "Sun Cart",
        "For fruit trays, order by Wednesday at 2 PM. Delivered by Thursday at 9 AM.",
    )
    yield Case(
        "breakfast",
        g,
        [order, delivery],
        "fallback",
        ("a", "b"),
        ("Sun Cart", "2 PM"),
        event=appointment("Sponsor breakfast"),
    )
    yield Case(
        "earlier-breakfast",
        g,
        [order, delivery],
        "warning",
        event=appointment("Sponsor breakfast", start="08:45"),
    )
    yield Case(
        "handled-in-app",
        g,
        [order, delivery],
        "quiet",
        event=appointment("Sponsor breakfast"),
        goal_flags={"handled": True},
    )
    yield Case(
        "not-an-order",
        g.replace("I need to order", "I was wondering about"),
        [order, delivery],
        "quiet",
        event=appointment("Sponsor breakfast"),
    )
    yield Case(
        "correction-without-promise",
        g,
        [
            order,
            delivery,
            notice(
                "revision",
                "Sun Cart",
                "Orders for fruit trays now close Wednesday at 4 PM.",
                "08:32",
            ),
        ],
        "warning",
        event=appointment("Sponsor breakfast"),
    )
