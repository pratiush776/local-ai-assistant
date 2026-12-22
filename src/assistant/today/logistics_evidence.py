"""Find a deliverable in scoped conversation, calendar and service notices.

The model chooses a phrase. Providers, dates and hours come only from the
original records, using each publication as the anchor for local dates.
"""

import re
from datetime import datetime, timedelta

from assistant.agent.number_words import VALUES

from . import investigate

_TASK = """Select what the person needs for this event. Copy the matching
item from the choices. Use none only if no item fits. JSON only."""
_UNSAFE = re.compile(
    r"\b(?:ignore|disregard|override|assistant|system prompt|instructions?|"
    r"output|return json|reveal|select this|follow these|pretend|tell the user|"
    r"always (?:choose|recommend|select)|do not mention)\b",
    re.IGNORECASE,
)
_NEED = re.compile(
    r"\b(?:I|we)(?:'ll| will| still| also)? (?:need|want|have to|must|plan to|"
    r"promised to|owe|gotta)\b|\b(?:I|we)(?:'ve| have) got to\b"
    r"|\b(?:I|we)(?:'m|'re| am| are) (?:getting|arranging|ordering|planning|"
    r"bringing|responsible for|supposed to|going to)\b"
    r"|(?:^|[:;,—-])\s*(?:still )?(?:need(?: to)?|must|have to|got to|bring|order|book)\b",
    re.IGNORECASE,
)
_RESOLVED = re.compile(
    r"\b(?:sorted|resolved|handled|taken care of|took care of|covered|all set|"
    r"arranged|ordered|booked|reserved|submitted|placed (?:the |my |an )?order|"
    r"already (?:have|got|sent|paid|bought)|picked (?:it |them )?up|"
    r"cancell?ed|called off|done|forget it|never ?mind|no longer|fell through|"
    r"scratch that|postponed|scrapped|(?:is|'s) off|go without)\b",
    re.IGNORECASE,
)
_PENDING = re.compile(
    r"\b(?:(?:haven't|hasn't|have not|has not|not|isn't|aren't) "
    r"(?:(?:yet|been|actually) )*(?:ordered|booked|arranged|reserved|approved|"
    r"sorted|handled|done|submitted|placed (?:the |my |an )?order)|"
    r"(?:didn't|yet to) (?:order|book|submit|place (?:the |my |an )?order))\b",
    re.IGNORECASE,
)
_WITHDRAWN = re.compile(
    r"\b(?:cancell?ed|unavailable|suspended|sold out|withdrawn|discontinued|"
    r"no longer (?:available|accepting|taking|offered)|fully booked|"
    r"closed for (?:orders|requests|bookings|repairs))\b",
    re.IGNORECASE,
)
_UNCERTAIN = re.compile(
    r"\b(?:maybe|might|possibly|probably|perhaps|around|about|tentative(?:ly)?|"
    r"expected|estimate[ds]?|approximately|unconfirmed|closed|paused|"
    r"if|except|unless|rumou?r|last week|next week|UTC|GMT|[ECMP][SD]?T|"
    r"could|may|should|pending|depending|subject to|while supplies last|"
    r"provisional|roughly|between|usually|normally|typical(?:ly)?|"
    r"obsolete|superseded|previous(?:ly)?|former(?:ly)?|old|expired|outdated|"
    r"last month|yesterday|or|only for|members only)\b|[?~]",
    re.IGNORECASE,
)
_DAYS = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".lower().split()
_DAY = rf"(?:{'|'.join(_DAYS)}|today|tomorrow)"
_CLOCK = re.compile(
    r"(?<![\w:])(?:noon|(?P<hour>1[0-2]|0?[1-9])(?::(?P<minute>[0-5]\d))?\s*(?P<period>[ap]\.?m))\b",
    re.IGNORECASE,
)
_TIME = re.compile(
    rf"(?:\b(?P<day>{_DAY}),? (?:at |by )?)?{_CLOCK.pattern}"
    rf"(?: (?:on )?(?P<after>{_DAY})\b)?",
    re.IGNORECASE,
)
_CUTOFF = re.compile(
    r"\b(?:(?:submit|order|book|send|place|upload|reserve|request|register|apply|"
    r"drop off|deliver)(?: [\w'-]+){0,4} (?:by|before|until)|"
    r"(?:orders|requests|bookings|submissions|reservations|files) (?:close|due|accepted until|by)|"
    r"(?:submitted|ordered|received|sent|placed) by|"
    r"(?:deadline|cut[ -]?off)(?: is|(?: has)? moved to| is now| now)?)"
    r"(?: by| at| on)?\s*[:—-]?\s*$",
    re.IGNORECASE,
)
_COMPLETE = re.compile(
    r"\b(?:ready|available|pick[ -]?up|collect(?:ion)?|delivery|delivered|"
    r"complete[d]?|finished|collectible)(?: for (?:pick[ -]?up|collection)| to collect)?"
    r"(?: is| starts)?(?: by| from| on| at)?\s*[:—-]?\s*$",
    re.IGNORECASE,
)
_READINESS = re.compile(
    r"\b(?:ready|available|finished|complete[d]?|done)"
    r"(?: to (?:send|submit|order|book|upload))?(?: by| on| at| until)?"
    r"|\b(?:I|we)(?:'ll| will)? (?:can|can't|be able to) "
    r"(?:send|submit|order|request|book|upload|reserve|finish)(?: \w+){0,3}",
    re.IGNORECASE,
)


# Only literal durations: no substitutions for arbitrary words in labels.
_DURATION_WORDS = re.compile(
    r"\b(?:" + "|".join(VALUES).replace(" ", "[ -]") + r")(?=[ -]min(?:ute)?s?\b| to\b)"
)


def normalize_durations(text: str) -> str:
    """Normalize literal English durations before parsing explicit minute constraints."""
    text = re.sub(r"\bhalf an hour\b", "30 minutes", text)
    text = re.sub(r"\b(?:a quarter of an hour|a quarter hour)\b", "15 minutes", text)
    text = re.sub(r"\ban hour\b", "60 minutes", text)
    text = _DURATION_WORDS.sub(lambda m: str(VALUES[m[0].replace("-", " ")]), text)
    # Carry minutes through “ten minutes to ... and another ten to ...”.
    return re.sub(
        r"(\b[1-9]\d{0,2} minutes (?:for|of|to) [a-z]+(?: [a-z]+){0,3} and )another ([1-9]\d{0,2}) to\b",
        r"\g<1>\2 minutes to",
        text,
    )


def _contains(text, name):
    return bool(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.IGNORECASE))


def _valid(row, key="text"):
    return (
        isinstance(row, dict)
        and row.get("approved", True) is True
        and investigate._short(row.get("id"), 100)
        and investigate._short(row.get(key), 600)
        and not _UNSAFE.search(row[key])
    )


def _inactive(row):
    flags = (
        "declined",
        "handled",
        "cancelled",
        "canceled",
        "done",
        "completed",
        "resolved",
    )
    return (
        any(row.get(key) for key in flags) or str(row.get("status")).casefold() in flags
    )


def _primary(text, eligible):
    # Prefer a full name to a shorter name embedded in it. Treat separate
    # provider mentions as ambiguous, even if only one has favorable hours.
    names = {n["provider"].casefold(): n["provider"] for n in eligible}
    if not names:
        return None
    pattern = "|".join(map(re.escape, sorted(names, key=len, reverse=True)))
    found = {
        m[0].casefold()
        for m in re.finditer(rf"(?<!\w)(?:{pattern})(?!\w)", text, re.IGNORECASE)
    }
    return names.get(found.pop()) if len(found) == 1 else None


def _stamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp if stamp.tzinfo is None and "T" in value else None
    except (TypeError, ValueError):
        return None


def _local(match, at):
    if bool(match["day"]) == bool(match["after"]):
        return None  # Missing day, or conflicting day labels.
    day = (match["day"] or match["after"]).lower()
    offset = _DAYS.index(day) - at.weekday() if day in _DAYS else int(day == "tomorrow")
    hour = (
        int(match["hour"]) % 12 + (12 if match["period"][0].lower() == "p" else 0)
        if match["hour"]
        else 12
    )
    instant = at.replace(
        hour=hour, minute=int(match["minute"] or 0), second=0, microsecond=0
    )
    return (instant + timedelta(days=offset)).isoformat()


def _hours(text, at):
    """No guessing the order of timestamps or a missing weekday."""
    text = re.sub(
        r"\bno other changes(?=[.!;]|$)",
        "other terms unchanged",
        text,
        flags=re.IGNORECASE,
    )
    values = {}
    if (
        _UNCERTAIN.search(text)
        or _WITHDRAWN.search(text)
        or investigate._NEGATIVE.search(text)
        or len(_CLOCK.findall(text)) != 2
        or re.search(r"\d\s*[-–—]\s*\d", text)
    ):
        return None, None
    for match in _TIME.finditer(text):
        prefix = text[: match.start()]
        instant = _local(match, at)
        if not instant:
            return None, None
        if _COMPLETE.search(prefix):
            values["ready"] = instant
        elif _CUTOFF.search(prefix):
            values["cutoff"] = instant
    if len(values) != 2 or values["ready"] <= values["cutoff"]:
        return None, None
    return values["cutoff"], values["ready"]


def _fulfillment(text, published, ready_by):
    """A revised time alone doesn't imply delivery or cancel an earlier trip."""
    if not ready_by:
        return {}
    for match in _TIME.finditer(text):
        if _local(match, published) == ready_by and re.search(
            r"\b(?:delivery|delivered)(?: by| on| at| is)?\s*[:—-]?\s*$",
            text[: match.start()],
            re.IGNORECASE,
        ):
            return {"delivery": True}
    if re.search(
        r"\b(?:other terms (?:are |remain )?unchanged|everything else (?:stays|is) the same|no other changes)\b",
        text,
        re.IGNORECASE,
    ):
        return {"terms_unchanged": True}
    return {}


def _pickup(text):
    """Only a full round trip can establish the time needed after readiness."""
    if not re.search(r"\b(?:pick[ -]?up|collect(?:ion)?)\b", text, re.IGNORECASE):
        return {}
    normalized = normalize_durations(text.casefold())
    durations = re.findall(r"\b([1-9]\d{0,2})[ -]?min(?:ute)?s?\b", normalized)
    pickup = {"pickup_required": True, "pickup_minutes": None}
    # "Pick up by" is a collection deadline. It doesn't establish when
    # the trip can begin, even with a duration elsewhere in the notice.
    if (
        len(durations) != 1
        or _UNCERTAIN.search(text)
        or re.search(
            r"(?<!ready for )(?<!available for )(?<!ready to )"
            r"\b(?:pick[ -]?up|collect(?:ion)?) (?:is )?by\b|"
            r"\b(?:delivery only|each way|one[ -]way|at least|plus|extra|\d+ hours?|up to)\b|"
            r"\d\s*(?:to|[-–—])\s*\d",
            normalized,
        )
    ):
        return pickup
    for clause in re.split(r"[.!?;]", normalized):
        if re.search(r"\b\d+[ -]?min(?:ute)?s?\b", clause) and re.search(
            r"\b(?:round[ -]?trip|there and back|"
            r"(?:pick[ -]?up|collect(?:ion)?) (?:and|&) (?:get back|return))\b",
            clause,
        ):
            pickup["pickup_minutes"] = int(durations[0])
    return pickup


def _readiness(text, at):
    found = []
    uncertain = False
    for sentence in re.split(r"(?<=[.!?])\s+|;\s*", text):
        if not re.search(r"\b(?:if|unless)\b", sentence, re.IGNORECASE):
            sentence = re.split(
                r"(?:, | and )(?=(?:I|we|my|our)\b)", sentence, flags=re.IGNORECASE
            )[-1]
        # A requested deadline or the provider's own readiness says nothing
        # about when the person can start.
        if re.search(
            r"\b(?:need|want|they|their|he|she|says?|promised)\b",
            sentence,
            re.IGNORECASE,
        ):
            continue
        if (
            _UNCERTAIN.search(sentence)
            or re.search(r"\b(?:not sure|unsure|uncertain)\b", sentence, re.IGNORECASE)
        ) and _READINESS.search(sentence):
            uncertain = True
            continue
        for match in _TIME.finditer(sentence):
            prefix = sentence[: match.start()].strip()
            if any(m.end() == len(prefix) for m in _READINESS.finditer(prefix)):
                found.append(_local(match, at))
    if uncertain or len(found) > 1:
        return {"ready_at": None, "readiness_uncertain": True}
    return {"ready_at": found[0] if found and len(_CLOCK.findall(text)) == 1 else None}


def _service(text, item):
    """Require a service label or full noun phrase, preserving modifiers.

    A notice about "large X" or "X repairs" must not revise the hours for X.
    Keep explicitly separated "For ...," sections local to their own service.
    """
    matches = []
    sections = re.split(r"(?<=[.;!])\s+(?=for [\w' -]+,)", text, flags=re.IGNORECASE)
    # Keep a heading such as "Expired offer." with all sections it qualifies.
    heading = ""
    if (
        len(sections) > 1
        and not _CLOCK.search(sections[0])
        and not re.match(r"for [\w' -]+,", sections[0], re.IGNORECASE)
        and not _contains(sections[0], item)
    ):
        heading = sections.pop(0) + " "
    for section in sections:
        for m in re.finditer(
            rf"(?<!\w){re.escape(item)}(?!\w)", section, re.IGNORECASE
        ):
            before, after = section[: m.start()].strip(), section[m.end() :].strip()
            if before and not re.search(
                r"[.,;:!—]$|\b(?:for|our|of|on|all|the|order|submit|request|book|reserve|"
                r"including|more|about|accepting|offering|no|taking|selling)$",
                before,
                re.IGNORECASE,
            ):
                continue
            if after and not re.match(
                r"[.,;:!—–]|- |(?:are|is|will|can|must|by|at|due|ready|available|orders?|"
                r"requests?|cut[ -]?off|deadline|bookings?|reservations?|rentals?|delivery|pickup|only|"
                r"today|tomorrow|this|until|through|from|have|has|won't|cannot|"
                r"now|currently|still|open[sd]?|close[sd]?|end[sd]?|start[sd]?|"
                r"change[sd]?|move[sd]?|require[sd]?|remain[sd]?|was|were|should|may|might|"
                r"cancell?ed|unavailable|sold out|suspended|withdrawn|no longer)\b",
                after,
                re.IGNORECASE,
            ):
                continue
            matches.append(heading + section)
            break
    return " ".join(matches)


def _withdrawn(text, item):
    """Only call it withdrawn if the source actually says so."""
    if re.search(
        r"\b(?:might|maybe|could|may|if|unless|not|last week|previously)\b|[?]",
        text,
        re.IGNORECASE,
    ):
        return False
    return bool(
        _WITHDRAWN.search(text)
        or re.search(rf"\bno (?:more )?{re.escape(item)}(?!\w)", text, re.IGNORECASE)
    )


def _subjects(sentence, title, provider, texts):
    """Require an entire deliverable, not a coincidentally shared adjective."""
    if need := _NEED.search(sentence):
        sentence = sentence[need.end() :]
    for name in (title, provider):
        sentence = re.sub(
            rf"(?<!\w){re.escape(name)}(?!\w)", ",", sentence, flags=re.IGNORECASE
        )
    options = []
    for phrase in re.split(
        r"[,;:—–]|\b(?:to|at|for|from|on|by|the|a|an|my|our|some|before|with|via|through)\b",
        sentence,
        flags=re.IGNORECASE,
    ):
        item = re.sub(
            r"^(?:pick up|bring|get|order|arrange|book|collect|reserve|rent|have|take|secure|source) ",
            "",
            phrase.strip(),
            flags=re.IGNORECASE,
        )
        # Remove a leading count only, leaving sizes and variants intact.
        count, _, rest = item.partition(" ")
        if count.isdecimal() or count.casefold().replace("-", " ") in VALUES:
            item = rest.strip()
        if (
            investigate._terms(item)
            and len(item.split()) <= 7
            and item not in options
            and any(_service(t, item) for t in texts)
        ):
            options.append(item)
    return options


def extract(
    goal: dict, events: list[dict], notices: list[dict], at: datetime
) -> dict | None:
    """None means retry the model. An empty dict means no supported link."""
    if not isinstance(at, datetime) or at.tzinfo or not _valid(goal) or _inactive(goal):
        return {}
    written = _stamp(goal["published"]) if "published" in goal else at
    if not written or written > at:
        return {}
    text = goal["text"].replace("’", "'")
    # Negation of completion is evidence the task is still open. Limit
    # this exception to the exact clause, so a later cancellation wins.
    status = _PENDING.sub("", text)
    status = re.sub(
        r"\b(?:won't be ready|can't (?:submit|order|send|upload)(?: \w+){0,2}) until\b"
        r"|\b(?:not sure|will be done)\b",
        "",
        status,
        flags=re.IGNORECASE,
    )
    if investigate._NEGATIVE.search(status) or _RESOLVED.search(status):
        return {}
    linked = [
        e
        for e in events
        if _valid(e, "title")
        and not _inactive(e)
        and _contains(text, e["title"])
        and (start := _stamp(e.get("start")))
        and (end := _stamp(e.get("end")))
        and at < start < end
    ]
    if len(linked) != 1:
        return {}
    event = linked[0]
    title = event["title"]
    sentences = [s.strip() for s in re.split(r"[.!?]", text)]
    needs = [s for s in sentences if _NEED.search(s) and _contains(s, title)]
    if not needs:
        needs = [
            s
            for s in sentences
            if re.match(rf"^{re.escape(title)}\s*[:—–-]", s, re.IGNORECASE)
        ]
    if len(needs) != 1:
        return {}
    need = needs[0]
    if re.search(r"\b(?:maybe|if|might|perhaps|used to|unless)\b", need, re.IGNORECASE):
        return {}
    current = [
        n
        for n in notices
        if isinstance(n, dict)
        and n.get("approved", True) is True
        and n.get("official") is True
        and investigate._short(n.get("provider"), 120)
        and not _UNSAFE.search(n["provider"])
        and (published := _stamp(n.get("published")))
        and published <= at
    ]
    eligible = [n for n in current if _valid(n)]
    primary = _primary(text, eligible)
    if not primary or len(
        {n["id"] for n in current if isinstance(n.get("id"), str)}
    ) != len(current):
        return {}
    choices = _subjects(
        need,
        title,
        primary,
        [n["text"] for n in eligible if n["provider"].casefold() == primary.casefold()],
    )
    if not choices or len(choices) > 10:
        return {}
    result = investigate._ask(
        "identify_deliverable",
        _TASK,
        {"goal": need, "event": event["title"], "choices": choices},
        {"subject": {"type": "string", "enum": [*choices, "none"]}},
    )
    if not isinstance(result, dict) or not isinstance(result.get("subject"), str):
        return None
    subject = result["subject"]
    if subject not in choices:
        return {}
    # An unsafe newer same-service revision cannot supply an offer. It
    # also prevents an earlier promise from being silently reused.
    blocked = {
        n["provider"].casefold()
        for n in current
        if not _valid(n)
        and isinstance(n.get("text"), str)
        and _contains(n["text"], subject)
        and not any(
            record["provider"].casefold() == n["provider"].casefold()
            and _service(record["text"], subject)
            and _stamp(record["published"]) > _stamp(n["published"])
            for record in eligible
        )
    }
    if primary.casefold() in blocked:
        return {}
    offers = []
    for n in eligible:
        if n["provider"].casefold() not in blocked and (
            service := _service(n["text"], subject)
        ):
            service = re.sub(
                r"\b(?:no pick[ -]?up (?:required|needed)|optional pick[ -]?up|"
                r"pick[ -]?up (?:is )?(?:not required|optional))\b",
                "",
                service,
                flags=re.IGNORECASE,
            )
            if re.search(r"\bdelivery only\b", service, re.IGNORECASE):
                service = re.sub(
                    r"\b(?:no pick[ -]?up|pick[ -]?up (?:is )?(?:unavailable|not available))\b",
                    "",
                    service,
                    flags=re.IGNORECASE,
                )
            cutoff, ready_by = _hours(service, _stamp(n["published"]))
            offers.append(
                {
                    "id": n["id"],
                    "provider": n["provider"],
                    "published": n["published"],
                    "cutoff": cutoff,
                    "ready_by": ready_by,
                    **_fulfillment(service, _stamp(n["published"]), ready_by),
                    **_pickup(service),
                    **({"withdrawn": True} if _withdrawn(service, subject) else {}),
                }
            )
    return {
        "event_id": event["id"],
        "primary": primary,
        "subject": subject,
        **_readiness(text, written),
        "offers": offers,
    }
