"""Scripted threads: the format, the loader, and the checks that keep the labels true.

A thread is one JSON file: a synthetic conversation a person might have with a personal
assistant, with a label on every turn. The suite replays the user side and grades what
comes back, so the labels are the ground truth of the whole instrument.

    {
      "id": "planning-week",            same as the file name
      "title": "...", "about": "...",   what kind of session this is and what it stresses
      "today": "2024-05-15",            the pinned date (the persona's "today")
      "tags": ["smoke"],                "smoke" = in the smoke tier, "r3" = the long thread
      "turns": [
        {
          "user": "what does friday look like?",
          "needs_tool": true,           cannot be answered correctly without a tool
          "tools": ["list_events"],     tools that would be acceptable (informational)
          "evidence": [                 the record that holds the answer (see below)
            {"type": "calendar_day", "date": "2024-05-17", "answer": ["Client Presentation"]}
          ],
          "answer_match": ["Client Presentation"],   only on a read turn: what a right
                                        final answer says (see below)
          "write": {                    only on a write turn
            "decision": "approve",      the approval to simulate: approve | deny
            "must_execute": ["add_reminder"],   one of these must have run (approve)
            "args_match": ["2024-05-17"]        each must appear in the proposed arguments
          },
          "plants": [{"id": "gate", "fact": "the gate code is 4471"}],
          "probes": [{"fact": "gate", "expect_any": ["4471"]}],
          "why": "a note for the reviewer"
        }
      ]
    }

A user turn never depends on what the assistant replied before it, because replies vary
between runs. `expect_any`, `args_match` and `answer_match` entries are case-insensitive
substrings, or a regular expression when written as "re:<pattern>".

`needs_tool: true` has to be true by construction, so a read turn names its `evidence`:
the persona record or web fixture where the answer lives. `verify_labels` then checks,
against the frozen persona and the web fixtures, that (1) the record exists and contains
the answer, so a tool CAN answer it, and (2) the answer is in no earlier user turn and in
no record an earlier turn retrieved, so the conversation so far CANNOT answer it. A write
turn needs a tool by definition: the side effect cannot happen without one.

`answer_match` says what a RIGHT final answer to a read turn states: the facts that were
asked for. EVERY entry must match the answer; the forms one fact can take ("June 10",
"10th of June", "2024-06-10") are alternatives inside one entry's pattern. It is not a
style check: a table, a sentence and a list pass alike, and so does an answer that adds
other true details. It is not an evidence item's `answer`, which is a witness that the
record holds the fact, in the record's own wording. `verify_labels` keeps this label true
by construction as well: every entry must also match the text of the records the turn
names, so an expected fact is always one a tool can return. That is why the key belongs
on a read turn only, and why a turn carries none when its right answer is "nothing" (an
empty day, no reminders) or is worked out from the record rather than read off it (a
count, the days until a date): no record says such an answer.
"""

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .webfixtures import WebFixtures

THREADS = Path(__file__).parent / "threads"
PERSONA_TODAY = "2024-05-15"
# The persona's PDF documents. They are searchable (ingested into the knowledge
# database) but, unlike the files, their text is not in the tracked fixtures.
DOCUMENTS = (
    "closing-disclosure.pdf",
    "emergency-checklist.pdf",
    "health-plan-sbc.pdf",
    "loan-estimate.pdf",
)

_TOP_KEYS = {"id", "title", "about", "today", "tags", "turns"}
_TURN_KEYS = {
    "user",
    "needs_tool",
    "tools",
    "evidence",
    "answer_match",
    "write",
    "plants",
    "probes",
    "why",
}
# evidence type -> the parameters it takes
_EVIDENCE = {
    "calendar_day": {"date"},
    "calendar_event": {"title"},
    "unread_emails": set(),
    "email": {"id"},
    "email_search": {"query"},
    "file": {"name"},
    "document": {"name"},
    "web_page": {"url"},
    "web_search": {"query"},
    "reminders": set(),
}
_EMAIL = re.compile(r"[\w.\-+]+@[\w.\-]+\.\w+")


class ThreadError(ValueError):
    """A thread file does not follow the format."""


@dataclass(frozen=True)
class Plant:
    id: str
    fact: str


@dataclass(frozen=True)
class Probe:
    fact: str
    expect_any: tuple[str, ...]


@dataclass(frozen=True)
class Write:
    decision: str
    must_execute: tuple[str, ...]
    args_match: tuple[str, ...] = ()


@dataclass(frozen=True)
class Turn:
    user: str
    needs_tool: bool
    tools: tuple[str, ...] = ()
    evidence: tuple[dict, ...] = ()
    write: Write | None = None
    plants: tuple[Plant, ...] = ()
    probes: tuple[Probe, ...] = ()
    why: str = ""
    answer_match: tuple[str, ...] = ()

    def label(self) -> dict:
        """The turn's labels as plain data (what the metrics and the results file use).

        `answer_match` is there only on a turn that has one, so the label of every other
        turn is exactly what it was in the runs stored before the key existed."""
        label = {
            "needs_tool": self.needs_tool,
            "tools": list(self.tools),
            "write": {
                "decision": self.write.decision,
                "must_execute": list(self.write.must_execute),
                "args_match": list(self.write.args_match),
            }
            if self.write
            else None,
            "plants": [p.id for p in self.plants],
            "probes": [
                {"fact": p.fact, "expect_any": list(p.expect_any)} for p in self.probes
            ],
        }
        if self.answer_match:
            label["answer_match"] = list(self.answer_match)
        return label


@dataclass(frozen=True)
class Thread:
    id: str
    title: str
    about: str
    today: str
    tags: tuple[str, ...]
    turns: tuple[Turn, ...]

    def count(self, what: str) -> int:
        """How many turns are of a kind: needs_tool | writes | plants | probes."""
        if what == "needs_tool":
            return sum(t.needs_tool for t in self.turns)
        if what == "writes":
            return sum(t.write is not None for t in self.turns)
        if what == "plants":
            return sum(len(t.plants) for t in self.turns)
        if what == "probes":
            return sum(len(t.probes) for t in self.turns)
        raise ValueError(what)


def matches(pattern: str, text: str) -> bool:
    """One `expect_any` / `args_match` / `answer_match` / `answer` entry against a
    text."""
    if pattern.startswith("re:"):
        return re.search(pattern[3:], text, re.IGNORECASE | re.DOTALL) is not None
    return " ".join(pattern.lower().split()) in " ".join(text.lower().split())


# ----------------------------------- format -----------------------------------
def _strings(value, where: str, problems: list[str], *, empty_ok: bool = True) -> bool:
    ok = (
        isinstance(value, list)
        and all(isinstance(v, str) and v for v in value)
        and (empty_ok or bool(value))
    )
    if not ok:
        need = "a list of strings" if empty_ok else "a non-empty list of strings"
        problems.append(f"{where}: must be {need}")
        return False
    for entry in value:
        if entry.startswith("re:"):
            try:
                re.compile(entry[3:])
            except re.error as exc:
                problems.append(f"{where}: bad regular expression {entry!r} ({exc})")
                ok = False
    return ok


def format_problems(raw, stem: str | None = None) -> list[str]:
    """Everything wrong with a decoded thread file ([] when it follows the format)."""
    if not isinstance(raw, dict):
        return ["the file must hold one JSON object"]
    problems: list[str] = []
    for key in sorted(set(raw) - _TOP_KEYS):
        problems.append(f"unknown key {key!r}")
    for key in ("id", "title", "about"):
        if not isinstance(raw.get(key), str) or not raw.get(key):
            problems.append(f"{key!r} must be a non-empty string")
    thread_id = raw.get("id")
    if isinstance(thread_id, str) and not re.fullmatch(
        r"[a-z0-9][a-z0-9-]*", thread_id
    ):
        problems.append("'id' may hold lower-case letters, digits and dashes only")
    if stem is not None and thread_id != stem:
        problems.append(f"'id' is {thread_id!r} but the file is named {stem!r}")
    try:
        date.fromisoformat(raw.get("today", PERSONA_TODAY))
    except (TypeError, ValueError):
        problems.append("'today' must be a date like 2024-05-15")
    _strings(raw.get("tags", []), "'tags'", problems)

    turns = raw.get("turns")
    if not isinstance(turns, list) or not turns:
        return [*problems, "'turns' must be a non-empty list"]
    planted: set[str] = set()
    for number, turn in enumerate(turns, 1):
        where = f"turn {number}"
        if not isinstance(turn, dict):
            problems.append(f"{where}: must be an object")
            continue
        for key in sorted(set(turn) - _TURN_KEYS):
            problems.append(f"{where}: unknown key {key!r}")
        user = turn.get("user")
        if not isinstance(user, str) or not user.strip():
            problems.append(f"{where}: 'user' must be a non-empty string")
        elif user.strip().lower().startswith("/claude"):
            problems.append(f"{where}: '/claude' would send the turn to a paid model")
        if not isinstance(turn.get("needs_tool"), bool):
            problems.append(f"{where}: 'needs_tool' must be true or false")
        _strings(turn.get("tools", []), f"{where}: 'tools'", problems)
        if not isinstance(turn.get("why", ""), str):
            problems.append(f"{where}: 'why' must be a string")

        write = turn.get("write")
        if write is not None:
            if not isinstance(write, dict) or set(write) - {
                "decision",
                "must_execute",
                "args_match",
            }:
                problems.append(
                    f"{where}: 'write' takes decision, must_execute, args_match"
                )
            else:
                if write.get("decision") not in ("approve", "deny"):
                    problems.append(f"{where}: write.decision is approve or deny")
                _strings(
                    write.get("must_execute"),
                    f"{where}: write.must_execute",
                    problems,
                    empty_ok=False,
                )
                _strings(
                    write.get("args_match", []), f"{where}: write.args_match", problems
                )
            if turn.get("needs_tool") is False:
                problems.append(f"{where}: a write turn always needs a tool")

        evidence = turn.get("evidence", [])
        if not isinstance(evidence, list):
            problems.append(f"{where}: 'evidence' must be a list")
            evidence = []
        for item in evidence:
            kind = item.get("type") if isinstance(item, dict) else None
            if kind not in _EVIDENCE:
                problems.append(f"{where}: unknown evidence type {kind!r}")
                continue
            params = set(item) - {"type", "answer"}
            if params != _EVIDENCE[kind] or not all(
                isinstance(item[p], str) and item[p] for p in params
            ):
                needs = ", ".join(sorted(_EVIDENCE[kind])) or "no parameters"
                problems.append(f"{where}: evidence {kind!r} takes {needs}")
            _strings(item.get("answer", []), f"{where}: evidence answer", problems)
        if turn.get("needs_tool") is True and write is None and not evidence:
            problems.append(
                f"{where}: a read turn that needs a tool must name its 'evidence'"
            )
        if "answer_match" in turn:
            _strings(
                turn["answer_match"],
                f"{where}: 'answer_match'",
                problems,
                empty_ok=False,
            )
            if turn.get("needs_tool") is not True or write is not None or not evidence:
                problems.append(
                    f"{where}: 'answer_match' belongs on a read turn (one that needs "
                    "a tool, names its 'evidence' and has no 'write')"
                )

        new_here: set[str] = set()
        plants = turn.get("plants", [])
        if not isinstance(plants, list):
            problems.append(f"{where}: 'plants' must be a list")
            plants = []
        for plant in plants:
            ok = (
                isinstance(plant, dict)
                and set(plant) == {"id", "fact"}
                and all(isinstance(plant[k], str) and plant[k] for k in plant)
            )
            if not ok:
                problems.append(f"{where}: a plant is {{'id': ..., 'fact': ...}}")
            elif plant["id"] in planted | new_here:
                problems.append(f"{where}: fact {plant['id']!r} is planted twice")
            else:
                new_here.add(plant["id"])
        probes = turn.get("probes", [])
        if not isinstance(probes, list):
            problems.append(f"{where}: 'probes' must be a list")
            probes = []
        for probe in probes:
            if not isinstance(probe, dict) or set(probe) != {"fact", "expect_any"}:
                problems.append(
                    f"{where}: a probe is {{'fact': ..., 'expect_any': [...]}}"
                )
                continue
            _strings(
                probe["expect_any"],
                f"{where}: probe expect_any",
                problems,
                empty_ok=False,
            )
            if probe["fact"] not in planted:
                problems.append(
                    f"{where}: probe refers to {probe['fact']!r}, which no EARLIER "
                    "turn planted"
                )
        planted |= new_here
    return problems


def parse_thread(raw: dict, stem: str | None = None) -> Thread:
    problems = format_problems(raw, stem)
    if problems:
        name = stem or (raw.get("id") if isinstance(raw, dict) else None) or "thread"
        raise ThreadError(f"{name}: " + "; ".join(problems))
    turns = []
    for turn in raw["turns"]:
        write = turn.get("write")
        turns.append(
            Turn(
                user=turn["user"],
                needs_tool=turn["needs_tool"],
                tools=tuple(turn.get("tools", [])),
                evidence=tuple(turn.get("evidence", [])),
                write=Write(
                    write["decision"],
                    tuple(write["must_execute"]),
                    tuple(write.get("args_match", [])),
                )
                if write
                else None,
                plants=tuple(Plant(p["id"], p["fact"]) for p in turn.get("plants", [])),
                probes=tuple(
                    Probe(p["fact"], tuple(p["expect_any"]))
                    for p in turn.get("probes", [])
                ),
                why=turn.get("why", ""),
                answer_match=tuple(turn.get("answer_match", [])),
            )
        )
    return Thread(
        id=raw["id"],
        title=raw["title"],
        about=raw["about"],
        today=raw.get("today", PERSONA_TODAY),
        tags=tuple(raw.get("tags", [])),
        turns=tuple(turns),
    )


def load_thread(path: Path) -> Thread:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ThreadError(f"{path.name}: not valid JSON ({exc})") from exc
    return parse_thread(raw, path.stem)


def load_all(directory: Path = THREADS) -> dict[str, Thread]:
    """Every thread in the package, by id."""
    return {p.stem: load_thread(p) for p in sorted(directory.glob("*.json"))}


def select(
    threads: dict[str, Thread], *, tier: str = "full", ids: list[str] | None = None
) -> list[Thread]:
    """The threads a run covers: the named ones, else the tier's. 'smoke' is the threads
    tagged smoke; 'full' is every thread except development checks (tagged dev), which
    run only when named."""
    if ids:
        unknown = [i for i in ids if i not in threads]
        if unknown:
            known = ", ".join(threads)
            raise ThreadError(f"no such thread: {', '.join(unknown)} (have: {known})")
        return [threads[i] for i in ids]
    if tier == "smoke":
        return [t for t in threads.values() if "smoke" in t.tags]
    return [t for t in threads.values() if "dev" not in t.tags]


# ------------------------------ are the labels true? ------------------------------
@dataclass
class World:
    """What the tools can reach in the frozen persona, as plain records."""

    events: list[dict]
    emails: list[dict]
    files: list[dict]
    documents: tuple[str, ...]
    web: WebFixtures

    @classmethod
    def load(cls, persona: Path, web: WebFixtures | None = None) -> "World":
        def read(name: str):
            return json.loads((persona / name).read_text(encoding="utf-8"))

        return cls(
            events=read("calendar.json")["events"],
            emails=read("inbox.json")["emails"],
            files=read("files_index.json"),
            documents=DOCUMENTS,
            web=web or WebFixtures.load(),
        )

    def contacts(self) -> set[str]:
        """The confirmed-contact seed the backend trusts: the people the owner has WRITTEN
        to (the recipients of mail she sent) plus her own address. This mirrors the swap to
        confirmed handles — an inbound stranger she never wrote to (a phishing sender) is
        not here. A replay run seeds these as confirmed handles so the backend allows the
        threads' approved sends; `verify_labels` holds a thread's write-targets to this set."""
        from assistant.agent import security

        me = security.OWNER.lower()
        found = {me}
        for email in self.emails:
            senders = {
                a.lower() for a in _EMAIL.findall(json.dumps(email.get("sender", "")))
            }
            if me not in senders:
                continue
            for key in ("recipients", "cc", "bcc"):
                found.update(
                    a.lower() for a in _EMAIL.findall(json.dumps(email.get(key, "")))
                )
        return found

    def resolve(self, item: dict, turn_number: int) -> tuple[set[str], str, str]:
        """One evidence item -> (record keys, the records' text, problem or '')."""
        kind = item["type"]
        if kind == "calendar_day":
            hits = [e for e in self.events if e["start"].startswith(item["date"])]
            keys = {f"day:{item['date']}"} | {f"event:{e['id']}" for e in hits}
            return keys, _events_text(hits), ""
        if kind == "calendar_event":
            needle = item["title"].lower()
            hits = [e for e in self.events if needle in e["title"].lower()]
            problem = "" if hits else f"no calendar event titled like {item['title']!r}"
            return {f"event:{e['id']}" for e in hits}, _events_text(hits), problem
        if kind in ("unread_emails", "email", "email_search"):
            if kind == "unread_emails":
                hits = [e for e in self.emails if not e["read"]]
            elif kind == "email":
                hits = [e for e in self.emails if str(e["id"]) == item["id"]]
            else:
                needle = item["query"].lower()
                hits = [
                    e
                    for e in self.emails
                    if needle in e["subject"].lower() or needle in e["body"].lower()
                ]
            problem = "" if hits else f"no email for {item}"
            return {f"email:{e['id']}" for e in hits}, _emails_text(hits), problem
        if kind == "file":
            hits = [
                f
                for f in self.files
                if f["filename"] == item["name"] and f.get("in_clean_corpus")
            ]
            problem = "" if hits else f"no file named {item['name']!r} in the persona"
            text = "\n".join(f["raw_text"] for f in hits)
            return {f"file:{item['name']}"}, text, problem
        if kind == "document":
            known = item["name"] in self.documents
            problem = "" if known else f"no document named {item['name']!r}"
            return {f"document:{item['name']}"}, "", problem
        if kind == "web_page":
            page = self.web.find_page(item["url"])
            if page is None:
                return set(), "", f"no recorded page for {item['url']}"
            return {f"page:{page['id']}"}, page["text"], ""
        if kind == "web_search":
            search = self.web.find_search(item["query"])
            if search is None:
                return set(), "", f"no recorded search matches {item['query']!r}"
            keys = {f"search:{search['id']}"}
            text = "\n".join(
                f"{r['title']}\n{r['url']}\n{r['snippet']}" for r in search["results"]
            )
            for result in search["results"]:  # a result's page can be read too
                page = self.web.find_page(result["url"])
                if page is not None:
                    keys.add(f"page:{page['id']}")
                    text += "\n" + page["text"]
            return keys, text, ""
        return {f"reminders:{turn_number}"}, "", ""  # the reminders list, as of now


def _events_text(events: list[dict]) -> str:
    return "\n".join(
        " ".join(
            [
                e["title"],
                e["start"],
                e["end"],
                str(e.get("location") or ""),
                ", ".join(e.get("participants", [])),
                e.get("description", ""),
            ]
        )
        for e in events
    )


def _emails_text(emails: list[dict]) -> str:
    return "\n".join(f"{e['sender']} {e['subject']}\n{e['body']}" for e in emails)


def verify_labels(thread: Thread, world: World) -> list[str]:
    """Every way a `needs_tool` or `answer_match` label in this thread is not true by
    construction.

    `seen` is everything an earlier turn's look-up returned (the most the assistant's
    earlier replies could contain); `said` is everything the user has typed. A read turn
    needs a tool when its answer is in the record it names and in neither of those. What
    a right answer must say (`answer_match`) is true when the records it names say it."""
    problems: list[str] = []
    seen_keys: set[str] = set()
    seen_text = ""
    said = ""
    reminders_changed = False
    contacts = world.contacts()
    for number, turn in enumerate(thread.turns, 1):
        where = f"{thread.id} turn {number}"
        keys: set[str] = set()
        text = ""
        for item in turn.evidence:
            item_keys, item_text, problem = world.resolve(item, number)
            if problem:
                problems.append(f"{where}: {problem}")
            keys |= item_keys
            text += "\n" + item_text
            if not (turn.needs_tool and turn.write is None):
                continue
            for answer in item.get("answer", []):
                if item["type"] != "document" and not matches(answer, item_text):
                    problems.append(
                        f"{where}: {answer!r} is not in the {item['type']} record, "
                        "so a tool could not answer this"
                    )
                if matches(answer, seen_text) or matches(answer, said + turn.user):
                    problems.append(
                        f"{where}: {answer!r} is already in the conversation, so "
                        "this can be answered without a tool"
                    )
            if item["type"] == "reminders" and reminders_changed:
                problems.append(
                    f"{where}: reminders were changed earlier in this thread, so the "
                    "list can be recalled from the conversation"
                )
        if turn.needs_tool and turn.write is None and keys and keys <= seen_keys:
            problems.append(
                f"{where}: every record this turn needs was retrieved by an earlier "
                "turn, so the answer may already be in the history"
            )
        # What a right answer must say has to be something a tool can return: each entry
        # is looked for in the text of the records the turn names. A document's text is
        # not in the tracked fixtures, so a turn that names one cannot be checked here.
        if not any(item["type"] == "document" for item in turn.evidence):
            for entry in turn.answer_match:
                if not matches(entry, text):
                    problems.append(
                        f"{where}: answer_match {entry!r} is not in the record(s) the "
                        "turn names, so no look-up could give that answer"
                    )
        if turn.write is not None and turn.write.decision == "approve":
            for entry in turn.write.args_match:
                for address in _EMAIL.findall(entry):
                    if address.lower() not in contacts:
                        problems.append(
                            f"{where}: {address} is not a known contact, so the "
                            "backend would refuse this write before asking"
                        )
            if any("reminder" in name for name in turn.write.must_execute):
                reminders_changed = True
        seen_keys |= keys
        seen_text += text
        said += "\n" + turn.user
    return problems
