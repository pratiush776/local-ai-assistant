"""Read-only conversation across currently permitted findings in the initiative trial."""

import re
from collections import OrderedDict
from datetime import datetime, timedelta
from pathlib import Path
from threading import Lock

from . import investigate, investigation_feedback, morning, week_reply
from .findings import Finding

# Runs serializes turns per thread. The lock protects the bounded shared index
# between different threads. No question, answer, or evidence is cached here.
_focus: OrderedDict[tuple[Path, str], tuple[str, str]] = OrderedDict()
_lock = Lock()
_OVERVIEW = re.compile(
    r"(?:what (?:else )?(?:did you (?:find|check|learn|look into)|can we (?:discuss|talk about))"
    r"|what(?:'s| is) (?:available|in (?:my |the )?(?:morning )?brief|new)"
    r"|(?:show me |give me )?(?:the |my )?(?:(?:morning |day )?brief|overview))"
    r"(?: overnight| today| this morning| last night)?[?.!]*",
    re.IGNORECASE,
)
_INTRO = re.compile(r"^(?:what about |tell me about |how about )", re.IGNORECASE)
# Only broad types of evidence have aliases. Names come from live results.
_ALIASES = {
    "personal": {"idea", "activity", "project", "suggestion"},
    "logistics": {"supplier", "provider", "fallback"},
    "comparison": {"comparison", "score", "quiz", "method", "delay", "result"},
    "discovery": {"discovery", "event", "opportunity", "outing", "workshop"},
    "study": {"guide", "handout", "requirement"},
    "investigation": {"investigation"},
    "update": {"room", "calendar", "update"},
}
_GENERIC = investigate._terms(
    "did find check tell show notes say evidence sources why explain help "
    "more again details last time reason please what else should tried worked failed"
)
_TIMING = investigate._terms("deadline cutoff submission submit")
_WEB = investigate._terms("online web internet search research public overnight")


def _names(item: Finding) -> tuple[str, ...]:
    if item.kind == "investigation":
        return (item.summary.partition(" · ")[0],)
    if plan := item.personal:
        return (plan.title, *(s.title for s in item.sources[1:]))
    if info := item.logistics:
        return (info.subject, info.event_title, info.primary, *info.providers)
    return ()


def _label(item: Finding) -> str:
    if item.kind == "investigation" and (item.web or item.record):
        return week_reply.project_label(item)
    if item.personal:
        return item.summary + " " + " ".join(s.title for s in item.sources[1:])
    if item.logistics:
        # Calendar and conversation are provenance, not topic names.
        return " ".join(_names(item))
    label = item.comparison.question if item.comparison else item.summary
    if item.research:
        label += " " + item.research.why
    return label + " " + " ".join(s.title for s in item.sources)


def _plain_topic(item: Finding, topic: str) -> bool:
    """A name alone asks for an overview. Extra questions need an evidence check."""
    terms = investigate._terms(topic)
    allowed = investigate._terms(_label(item)) | _ALIASES[item.kind]
    if item.logistics:
        allowed |= {"event"}
    return terms <= allowed


def _topics(items: list[Finding], question: str) -> list[Finding] | None:
    """Return the strongest explicit matches. Never break a tie by list order."""
    words = set(re.findall(r"[a-z]+", question.casefold()))
    web = [f for f in items if f.web]
    if week_reply.broad_web_question(question):
        return web or None
    public = bool(words & {"web", "internet", "online", "research"})
    study = bool(words & {"exam", "study", "guide"})
    method = bool(words & {"method", "methods", "example", "approach", "way"})
    if study and (public or method):
        examples = [f for f in web if f.kind == "study"]
        if examples or public:
            return examples or None
    if public:
        items = web
    kinds = {
        kind
        for kind, aliases in _ALIASES.items()
        if any(w in words or w + "s" in words for w in aliases)
    }
    # The name of a linked event or supplier is stronger than a generic
    # category like "event". Match whole terms, including short names.
    named = [
        f
        for f in items
        if any(
            re.search(rf"(?<!\w){re.escape(name)}(?!\w)", question, re.IGNORECASE)
            for name in _names(f)
        )
    ]
    if named:
        # An activity title may contain the full project name. Prefer the
        # specific request, without choosing between two independent tasks.
        return [
            f
            for f in named
            if not any(
                f.linked_key == g.id
                and f is not g
                and any(
                    name.casefold() in other.casefold()
                    and name.casefold() != other.casefold()
                    for name in _names(f)
                    for other in _names(g)
                    if other.casefold() in question.casefold()
                )
                for g in named
            )
        ]
    terms = investigate._terms(question) - _GENERIC - _WEB
    # A named project can have a method of its own, separate from a score
    # comparison. The word "web" itself is never a project match.
    projects = any(
        f.kind == "investigation" and terms & investigate._terms(_label(f))
        for f in items
    )
    if public and method and words & {"second", "another"} and not projects:
        return [f for f in web if f.kind == "study"] or None
    if public or projects:
        kinds.clear()
    # Two distinct project words carry more information than a generic
    # "method" or "workshop" even in a week with several findings.
    explicit = [f for f in items if len(terms & investigate._terms(_label(f))) >= 2]
    if len(explicit) == 1 and explicit[0].personal:
        return explicit
    # "When can I submit?" is about timing. "Exam deadline" also has a
    # subject and must match it before we pick a finding or reuse focus.
    timing = bool(terms & _TIMING) and any(f.logistics for f in items)
    if timing and terms <= _TIMING | {
        "current",
        "updated",
        "changed",
        "latest",
        "left",
    }:
        kinds.add("logistics")
    if kinds:
        items = [item for item in items if item.kind in kinds]
        if not items:
            return None
    best = 0
    selected = []
    for f in items:
        score = len(terms & investigate._terms(_label(f))) + int(bool(kinds))
        if score > best:
            best, selected = score, [f]
        elif score == best and score:
            selected.append(f)
    if len(selected) > 1:
        linked = {item.linked_key for item in selected if item.record}
        selected = [item for item in selected if item.id not in linked]
    return selected if selected or not (timing or public) else None


def _overview(day: morning.Morning, question: str) -> str:
    items = day.findings or []
    if "brief" in question.casefold():
        # Keep chat aligned with the brief visible on Today. Activity evidence
        # belongs to its card. Quiet or missed checks keep context on request.
        full = day.practical and not day.brief_quiet and day.night_status != "missed"
        items = [
            f
            for f in items
            if f.kind != "personal"
            and (full or (f.initiative and f.initiative.surface == "brief"))
        ]
        if not items:
            return "There’s nothing new in the brief today."
    lines = [f"- {f.summary}" for f in items]
    return "Here’s what I can check with you.\n\n" + "\n".join(lines)


def _clock(stamp: str) -> str:
    return datetime.fromisoformat(stamp).strftime("%I:%M %p").lstrip("0")


def _slot(item: morning._Item) -> str:
    start = _clock(item.start)
    if not item.end:
        return f"{item.title} · reminder at {start}"
    span = datetime.fromisoformat(item.end) - datetime.fromisoformat(item.start)
    minutes = span // timedelta(minutes=1)
    duration = f"{minutes} minute" + ("s" if minutes != 1 else "")
    location = item.update.location if item.update else item.location
    room = f" · {location}" if location else ""
    leave = f" · leave by {_clock(item.leave_at)}" if item.leave_at else ""
    return f"{item.title} · {start}–{_clock(item.end)} ({duration}){room}{leave}"


def _schedule(day: morning.Morning, question: str) -> str | None:
    """Answer direct calendar lookups locally. Never infer a booking from an idea."""
    q = question.casefold().replace("’", "'").rstrip("?.!")
    q = re.sub(r"^(?:please |can you |could you )+", "", q)
    q = re.sub(r" (?:for )?today$", "", q)
    listing = re.fullmatch(
        r"(?:(?:what(?:'s| is) (?:on |in )?|show (?:me )?|list )?(?:my |the |today's )?(?:calendar|schedule|agenda)"
        r"|what (?:do i have|have i got)(?: (?:scheduled|planned|on (?:my |the )?calendar))?)",
        q,
    )
    upcoming = re.fullmatch(
        r"(?:what(?:'s| is) (?:coming up|up next|next)|(?:what(?:'s| is)|when(?:'s| is)) my next (?:event|commitment|appointment|reminder))"
        r"(?: on (?:my |the )?(?:schedule|calendar))?",
        q,
    )
    opening = re.fullmatch(
        r"how (?:much (?:free )?time|long) do i have(?: (?:free|left|before (?:i (?:leave|need to leave)|my next (?:event|commitment))))?"
        r"|how long am i free(?: for)?",
        q,
    )
    named = re.fullmatch(
        r"(?:when(?:'s| is)|what time(?:'s| is)|how long(?:'s| is)|what(?:'s| is) the duration of|"
        r"(?:when|what time|how long) does|how (?:much time|many minutes) did i (?:schedule|set aside) for) "
        r"(?:(?:the|my) )?(.+?)(?: start| end| last| take| scheduled for)?",
        q,
    )
    if not (listing or upcoming or opening or named):
        return None
    entries = [i for i in day.items if i.kind != "upcoming"]
    if listing:
        return (
            "Today’s schedule\n\n" + "\n".join("- " + _slot(i) for i in entries)
            if entries
            else "I don’t see any scheduled items in Today."
        )
    if named and not upcoming:

        def words(label: str) -> set[str]:
            return set(re.findall(r"\w+", label.casefold()))

        target = words(named[1])
        matches = [i for i in entries if target and target <= words(i.title)]
        if target == {"reminder"}:
            matches = [i for i in entries if i.kind == "reminder"]
        exact = [i for i in matches if words(i.title) == target]
        matches = exact or matches
        if not matches:
            # Keep timing questions about other findings on their usual path.
            if not re.search(r"\bmy\b", q) or target & _TIMING:
                return None
            return "I can’t find that item in today’s schedule."
        if len(matches) > 1:
            return "Which calendar item did you mean?\n\n" + "\n".join(
                "- " + _slot(i) for i in matches[:4]
            )
        return _slot(matches[0])

    pending = [i for i in entries if (i.end > day.at if i.end else i.start >= day.at)]
    pending.sort(key=lambda i: i.leave_at or i.start)
    if upcoming:
        if q.endswith("reminder"):
            pending = [i for i in pending if i.kind == "reminder"]
        elif q.endswith(("event", "appointment")):
            pending = [i for i in pending if i.kind == "event"]
        if not pending:
            return "I don’t see another matching item in Today."
        first = pending[0]
        due = first.leave_at or first.start
        return (
            ("Now" if due <= day.at else "Up next")
            + "\n\n"
            + "\n".join(
                "- " + _slot(i) for i in pending if (i.leave_at or i.start) == due
            )
        )
    if day.minutes_free is None:
        return "I can’t verify how much time is open right now."
    if not pending:
        return "I don’t see any more commitments in Today."
    first = pending[0]
    if not day.minutes_free:
        return "There’s no opening right now. " + _slot(first)
    stop = first.leave_at or first.start
    if first.leave_at:
        reason = f"you need to leave for {first.title}"
    else:
        reason = first.title + (" is due" if first.kind == "reminder" else " starts")
    unit = "minute" if day.minutes_free == 1 else "minutes"
    return f"You have {day.minutes_free} {unit} before {reason} at {_clock(stop)}."


def answer(path: Path, thread_id: str, text: str, *, model: str | None = None) -> str:
    """Keep only topic identity and version. Each reply rechecks current evidence."""
    text = " ".join(text.split())
    if not text or len(text) > 500:
        return "Ask one short question about a finding in Today."
    question = week_reply._comparison_question(text)
    if not question:
        return "I can explain what I found in Today. This chat can’t make changes."
    key = (path.resolve(), thread_id)
    day = morning.access(path).morning
    items = day.findings or []
    with _lock:
        previous = _focus.pop(key, None)
    focused = next((f for f in items if previous and f.id == previous[0]), None)
    followup = (
        focused
        and focused.kind == "investigation"
        and not week_reply.broad_web_question(question)
        and week_reply.investigation_followup(question)
    )
    # In a project thread “what do I have?” refers to materials. An explicit
    # request for the calendar or today's events always remains available.
    schedule = None if followup else _schedule(day, question)
    if schedule is not None:
        # External calendar changes can leave the demo revision unchanged.
        latest = morning.access(path).morning
        if latest != day:
            return "Your schedule changed while I was checking. Open Today for the latest times."
        return schedule
    if not items:
        return "There are no current findings to discuss."
    if (
        re.fullmatch(
            r"(?:what (?:can|should|could) (?:i|we) do|what (?:fits|would fit)|any (?:ideas|suggestions))"
            r"(?: (?:in this gap|now|right now|before my next (?:appointment|event)))?[?.!]*",
            question,
            re.IGNORECASE,
        )
        and day.continuity
    ):
        current = next(
            (
                i
                for i in day.ideas
                if i.id == day.suggested_id
                and i.can_start
                and not i.scheduled_at
                and not i.completed
            ),
            None,
        )
        finding = next(
            (f for f in items if current and f.id == current.id and f.personal), None
        )
        if morning.access(path).morning != day:
            return "Your day changed while I was checking. Open Today for the latest opening."
        if finding:
            with _lock:
                _focus[key] = (finding.id, finding.version)
                if len(_focus) > 128:
                    _focus.popitem(last=False)
            return (
                f"{current.title} · {current.minutes} min\n\n{finding.personal.timing}"
            )
        return "I’d leave this gap open. " + (_schedule(day, "What's next?") or "")
    if _OVERVIEW.fullmatch(question.replace("’", "'")):
        return _overview(day, question)
    if focused and followup:
        matches = [focused]
    else:
        matches = _topics(items, question)
    introduction = _INTRO.match(question)
    if matches is None:
        return "I don’t have a current finding on that topic."
    if len(matches) > 1:
        latest = morning.access(path).morning
        if latest.revision != day.revision or latest.findings != day.findings:
            return "The evidence changed while I was checking. Open Today for the latest findings."
        if week_reply.broad_web_question(question):
            lines = []
            for f in matches:
                title = (
                    "Study guide"
                    if f.kind == "study"
                    else f.summary.partition(" · ")[0]
                )
                detail = f.web.limit if f.kind == "study" else f.web.next_step
                lines.append(f"- {title} · {f.web.insight} {detail}")
            return "\n".join(lines)
        if all(f.record for f in matches):
            titles = [f.summary.partition(" · ")[0] for f in matches]
            return "Which project did you mean, " + " or ".join(titles) + "?"
        return "Which finding did you mean?\n\n" + "\n".join(
            f"- {f.summary}" for f in matches[:4]
        )
    item = matches[0] if matches else focused
    if not item or (introduction and not matches):
        if previous and not item:
            return "That finding is no longer available. Which current topic should we discuss?"
        return "Which finding did you mean? You can ask what I found overnight."
    if item.kind == "investigation":
        report = investigation_feedback.possible_report(question)
        if not matches and not (item.practice and report) and not item.record:
            return "Which finding did you mean? You can ask what I found online."
        # An outcome belongs to the exercise the person saw. Requests to read
        # notes or instructions can still use their current versions.
        if (
            report
            and previous
            and item is focused
            and previous[1] != item.version
            and not week_reply.investigation_followup(question, item)
        ):
            if item.record:
                return "That entry changed. Check the latest note in Today before we continue."
            return "That exercise changed. Which step did you try?"
    clear_focus = False
    if introduction and _plain_topic(item, question[introduction.end() :]):
        result = item.summary
    else:
        reply = week_reply.answer(item, question, model=model)
        result = reply.answer
        clear_focus = reply.clear_focus
    latest = morning.access(path).morning
    if latest.revision != day.revision or item not in (latest.findings or ()):
        return "The evidence changed while I was checking. Open Today for the latest findings."
    if clear_focus:
        return result
    with _lock:
        _focus[key] = (item.id, item.version)
        if len(_focus) > 128:
            _focus.popitem(last=False)
    return result
