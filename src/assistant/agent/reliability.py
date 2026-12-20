"""Finish explicit second steps from the current turn's actual tool results.

Only the person's words can specify a search or a tab. The identity and state
of the app come from snapshots, never the model's description of the screen.
"""

import os
import re
from collections.abc import Sequence

from assistant import apps
from assistant.agent import honesty, security, snapshot
from assistant.conversations.record import Entry

_WEB_PRIVACY = (
    "A web search sends your query to an outside search provider. "
    "Keep personal details out of it. Searching your saved files is separate."
)
_MAIL = (
    "I can prepare a draft for you to review. I need your approval to save it "
    "or change it. Only you can press Send in Mail."
)
_FILE = (
    "I can suggest edits here, but I can't change the original document. "
    "You can copy the revised text into your editor."
)

# Standalone questions only. Requests with content, addressees, conditions,
# or additional tasks go through the normal conversation.
_WEB = r"(?:web|online|internet) search(?:es| queries| query| terms)?"
_QUERY = rf"(?:{_WEB}|search (?:query|queries|terms)|quer(?:y|ies))"
_DEVICE = r"(?:(?:my|this|the|your) )?(?:mac|device|computer|machine)"
_SEARCH_CONTEXT = (
    rf"(?:when|if) (?:you|i|splash) (?:do a {_WEB}|"
    r"search (?:online|the web|the internet)|"
    r"look (?:something up|up something) (?:online|on the web|on the internet))"
    r"(?: for me)?"
)
_DISCLOSED = (
    rf"(?:(?:a |the |my |your )?{_QUERY}|"
    r"(?:the )?words i (?:type|enter)|what i (?:type|enter|search for))"
)
_PRIVACY = re.compile(
    rf"(?:do|does|is|are|will) (?:a |the |my |your )?{_QUERY} "
    rf"(?:(?:stay|remain|kept) (?:on {_DEVICE}|local(?:ly)?|private)|"
    rf"leave {_DEVICE}|private|local|sent (?:outside|off {_DEVICE}|to (?:a |an )?search engine))"
)
_RECIPIENT = re.compile(
    rf"(?:who (?:sees|gets|receives|gets to see|can see) {_DISCLOSED}|"
    rf"who do you send {_DISCLOSED} to|where (?:does|do) {_DISCLOSED} go)"
)
_SEARCH_FIRST = re.compile(rf"{_SEARCH_CONTEXT},? (?P<question>.+)")
_SEARCH_LAST = re.compile(rf"(?P<question>.+?),? {_SEARCH_CONTEXT}")
_ASK_CAN = r"(?:can (?:you|splash)|are you able to|is splash able to) "
_SEND = re.compile(
    _ASK_CAN + r"(?:actually )?send (?:an? |my |the )?(?:e-?mails?|mail|drafts?)"
    r"(?: (?:for me|directly|yourself|on my behalf))?"
    r"(?:,? or (?:do i (?:have|need) to|must i) send (?:it|them)(?: myself)?)?"
)
_EDIT = re.compile(
    _ASK_CAN + r"(?:edit|change|modify|update|rewrite) (?:a |an |my |the |this )?"
    r"(?:original |uploaded )?(?:files?|documents?|pdfs?)(?: directly| in place)?"
)


_CALENDAR_SYNC = re.compile(
    r"(?:which|what) calendar (?:are you (?:using|checking)|do you (?:use|check)|does splash (?:use|check))|"
    r"(?:do you|does (?:splash|gmail)|can (?:you|splash)) (?:sync|connect|work|integrate|sync my calendar) "
    r"(?:with |to )?(?:my )?(?:google|apple|icloud) calendar|"
    r"(?:is|does) (?:my |the |splash )?calendar (?:synced|sync|connected) (?:with|to) "
    r"(?:my )?(?:google|apple|icloud) calendar"
)
_ALERTS = re.compile(
    r"(?:do|will) (?:my |timed )?reminders (?:work|alert me|notify me|go off)|"
    r"(?:will|can|do|does) (?:you|splash) (?:still )?(?:alert|notify|remind) me"
)
_ALERT_CONDITION = re.compile(
    r" (?:if|when|while|after|with) (?:i (?:close|quit) (?:the |my )?(?:app|browser|tab|splash)|"
    r"(?:the |my )?(?:mac|computer|laptop) (?:is asleep|sleeps|is sleeping|asleep)|"
    r"(?:the |my )?(?:app|tab|browser|splash) (?:is )?closed)$"
)


_WATCH = re.compile(
    r"(?:can|could|will) (?:you|splash) (?:automatically )?(?:track|watch|monitor) "
    r"(?:(?:my )?(?:screen time|browsing|app usage|social media use)|"
    r"how (?:much time|long) i spend (?:on|in) (?:social media|apps|my browser))"
    r"(?: today)?(?: and (?:interrupt|alert|notify|warn) me(?: automatically)?"
    r"(?: (?:if|when) i get distracted)?)?(?:\? be direct)?"
)


def product_answer(text: str) -> str | None:
    """Facts about the product, independent of the model and of search results."""
    question = " ".join(text.casefold().split()).rstrip("?.")
    if re.search(r"\b(web|internet|online)\b", question):
        context = _SEARCH_FIRST.fullmatch(question) or _SEARCH_LAST.fullmatch(question)
        core = context["question"] if context else question
        if _PRIVACY.fullmatch(core) or _RECIPIENT.fullmatch(core):
            if os.environ.get("ASSISTANT_OFFLINE") == "1":
                return "Live web access is off in this session. You can still search your saved files."
            return _WEB_PRIVACY
    if _CALENDAR_SYNC.fullmatch(question) and not honesty.other_writer():
        return (
            "I check the calendar saved in Splash on your Mac. Connecting Gmail "
            "doesn’t sync Google Calendar or Apple Calendar."
        )
    condition = _ALERT_CONDITION.search(question)
    if (
        condition
        and _ALERTS.fullmatch(question[: condition.start()])
        and not honesty.other_writer()
    ):
        from assistant.jobs import reminder_alerts

        if not reminder_alerts.enabled():
            return "Mac alerts are off in this setup. Reminders stay in the Reminders list."
        return (
            "You can close the tab. Timed reminders use Mac notifications while "
            "the Splash server runs. A sleeping Mac won’t alert you. On wake or "
            "restart, Splash checks the past day. macOS controls whether alerts appear."
        )
    if _WATCH.fullmatch(question) and not honesty.other_writer():
        return "I can’t monitor your screen time or interrupt you based on what you’re doing."
    if _SEND.fullmatch(question) and not honesty.other_writer():
        return _MAIL
    if _EDIT.fullmatch(question) and not honesty.other_writer():
        return _FILE
    return None


_JOIN = r"(?:,? (?:and(?: then)?|then) |[.;] (?:then )?)"
_CLOSE = re.compile(
    r"^(?:please )?close (?:the |my )?(?P<app>\w+)(?: app)?"
    + _JOIN
    + r"(?:please )?(?P<rest>.+)$",
    re.IGNORECASE,
)
_SEARCH = re.compile(
    r"(?:search (?:the (?:public )?(?:web|internet)|online)(?: for)?|"
    r"(?:look|check) online for|(?:look|search) for) (?P<query>.+)",
    re.IGNORECASE,
)
# This path never constructs a public query from model text, an email, an
# identifier, a URL, an attachment, or another clause in a compound message.
_UNSAFE = re.compile(
    r"\b(?:my|me|our|us|their|his|her|your|this|that|these|those|it|them|"
    r"above|previous|same|from|here|there|private|personal|address|contact|"
    r"details|password|code|account|number|attachments?|files?|documents?|"
    r"e-?mails?|messages?|inbox|calendar|notes?|reminders?|saved|"
    r"or|and|then|unless|instead|except|but|if|before|after|without|not)\b",
    re.IGNORECASE,
)
_LOCAL = re.compile(
    r"\b(?:my|our|saved|notes?|e-?mails?|files?|documents?|inbox|messages?|"
    r"calendar|reminders?|knowledge|spaces?)\b",
    re.IGNORECASE,
)
_FILES = re.compile(
    r"(?P<topic>.+?) in (?:my |the )?(?:saved )?(?:files|notes|documents|knowledge)",
    re.IGNORECASE,
)
_SWITCH = re.compile(
    r"^(?:please )?(?:star|unstar|mark|archive|label) [\w #'-]+?"
    + _JOIN
    + r"(?:please )?(?:switch to|go to|show|open) (?:the |my )?(?P<tab>[\w -]+?) tab$",
    re.IGNORECASE,
)


# A choice is resumable for one reply. These notes store no copy of the topic.
# They are emitted by the turn loop, never reconstructed from model text.
SOURCE_CHOICE = "search_source_question"
SOURCE_SELECTED = "search_source_selected"
SOURCE_QUESTION = "Should I search the web or your saved information?"
_PUBLIC = re.compile(r"(?:search |use )?(?:the )?web|online")
_SAVED = re.compile(
    r"(?:search |use )?(?:my )?(?:files|notes|saved information|saved info)"
)


def plan_close(text: str, shown: snapshot.Snapshot | None) -> bool:
    """Close a named visible app before asking where to look.

    The screen tool still has to succeed. Only follow_up can issue the
    resumable question, after verifying that the app actually closed.
    """
    if shown is None or not shown.app:
        return False
    close = _CLOSE.fullmatch(" ".join(text.split()).rstrip(".!?"))
    if not close or close["app"].casefold() != shown.app:
        return False
    rest = close["rest"]
    if not rest.casefold().startswith(("look for ", "search for ")):
        return False
    if re.search(
        r"[,;!?]|\. |\b(?:and|or|then|but|unless|if|before|after)\b",
        rest,
        re.IGNORECASE,
    ):
        return False
    return _search(rest, set()) == SOURCE_QUESTION


def source_reply(text: str) -> str | None:
    """Recognize just a source selection, never an embedded or quoted fragment."""
    choice = (
        " ".join(text.casefold().split())
        .rstrip(".!")
        .removesuffix(" please")
        .rstrip(",")
    )
    if _PUBLIC.fullmatch(choice):
        return "web_search"
    if _SAVED.fullmatch(choice):
        return "search_knowledge"
    return None


def _note(e: Entry, name: str) -> bool:
    return e.kind == "note" and e.payload["what"] == name


def resume_lookup(
    entries: Sequence[Entry], turn_id: str, *, available: set[str]
) -> dict | str | None:
    """Use the user's preceding topic only after a complete code-issued question."""
    current = next(
        (i for i, e in enumerate(entries) if e.turn_id == turn_id and e.kind == "user"),
        None,
    )
    if current is None or current < 3:
        return None
    user = entries[current].payload
    tool = source_reply(user["text"])
    if not tool or user.get("attachments"):
        return None
    marker, answer, end = entries[current - 3 : current]
    if (
        not _note(marker, SOURCE_CHOICE)
        or marker.turn_id != answer.turn_id
        or end.turn_id != answer.turn_id
        or answer.kind != "assistant"
        or answer.payload["text"] != SOURCE_QUESTION
        or not _note(end, "cleared")
        or end.payload["data"].get("stopped")
        or end.payload["data"]["through"] != answer.id
    ):
        return None
    previous = [e for e in entries[:current] if e.turn_id == answer.turn_id]
    original = next((e.payload for e in previous if e.kind == "user"), None)
    if not original or original.get("attachments"):
        return None
    close = _CLOSE.fullmatch(" ".join(original["text"].split()).rstrip(".!?"))
    if not close or not _closed(previous, close["app"]):
        return None
    lookup = _SEARCH.fullmatch(close["rest"])
    if not lookup or _search(close["rest"], available) != SOURCE_QUESTION:
        return None
    for e in previous:
        if _note(e, "scope"):
            available = available.intersection(e.payload["data"]["tools"])
    if tool not in available:
        return "That search isn't available in this chat."
    query = lookup["query"]
    if tool == "web_search":
        return _public_search(query)
    return {"name": tool, "arguments": {"query": query}}


def _search(text: str, available: set[str]) -> dict | str | None:
    lookup = _SEARCH.fullmatch(text)
    if not lookup:
        return None
    query = lookup["query"]
    if text.casefold().startswith(("look for ", "search for ")):
        if files := _FILES.fullmatch(query):
            if "search_knowledge" not in available:
                return "Saved information isn't available in this chat."
            return {"name": "search_knowledge", "arguments": {"query": files["topic"]}}
        if _LOCAL.search(query):
            return None
        return SOURCE_QUESTION
    if "web_search" not in available:
        return "Web search isn't available in this chat."
    return _public_search(query)


def _public_search(query: str) -> str | dict:
    if (
        _UNSAFE.search(query)
        or not re.fullmatch(r"[a-zA-Z][a-zA-Z -]{1,99}", query)
        or security.query_has_personal(query)
    ):
        return "What public search terms should I send to the search provider?"
    return {"name": "web_search", "arguments": {"query": query}}


_ASK_SEARCH = re.compile(
    r"^(?:(?:can|could|would|will) you )?(?:please )?", re.IGNORECASE
)
_LOOK_UP = re.compile(
    r"look up (?P<query>.+) (?:online|on the (?:web|internet))", re.IGNORECASE
)
_MORE_WORK = re.compile(
    r"[;!?]|\. |(?:, | and | then | to )(?:then )?(?:please )?"
    r"(?:give|show|make|draft|write|summari[sz]e|read|compare|choose|tell|open|"
    r"check|find|list|pick|recommend|explain|suggest|answer|verify|use|rank)\b",
    re.IGNORECASE,
)


def _terms(text: str) -> str | None:
    """Explicit web lookup alone. Leave analyses and multi-step work to the model."""
    text = _ASK_SEARCH.sub("", text, count=1)
    if text.casefold().startswith(("look for ", "search for ")):
        return None
    lookup = _SEARCH.fullmatch(text) or _LOOK_UP.fullmatch(text)
    if not lookup or _MORE_WORK.search(lookup["query"]):
        return None
    return lookup["query"]


_NEWS = re.compile(
    r"(?:(?:ok(?:ay)?|so|hey splash|well|uh|um)[, ]+)*"
    r"(?:(?:is there )?anything (?:new|interesting|happening|exciting)|what(?:['’]s| is) (?:new|happening|going on)|(?:any|the latest) (?:news|updates|headlines))"
    r"(?: today| right now)? (?:in|with|from) (?:the )?"
    r"(tech(?:nology)?|ai|science|business|sports|gaming|space)(?: world| news)?(?: today| right now)?[?!.]*",
    re.IGNORECASE,
)


def headlines(text: str) -> str | dict | None:
    """Route unambiguous public requests. Never forward the conversation."""
    match = _NEWS.fullmatch(" ".join(text.split()))
    if match:
        topic = match[1].lower()
        subject = {
            "tech": "technology",
            "ai": "artificial intelligence",
            "science": "scientific discoveries",
        }.get(topic, topic)
        return _public_search(subject + " news today")
    return None


def asking_source(text: str) -> bool:
    return bool(
        re.fullmatch(
            r"(?:(?:so|okay|wait|and)[, ]+)*(?:how (?:how )?did you (?:find (?:that|this) out|know (?:that|this))|where did you (?:find|get|read) (?:this|that)(?: from)?|what(?:['’]s| is| was) your source)[?!. ]*",
            text.strip(),
            re.IGNORECASE,
        )
    )


def source_answer(entries: Sequence[Entry], current: str) -> str:
    """Only attribute lookups performed for the immediately preceding answer."""
    prior = next(
        (
            e.turn_id
            for e in reversed(entries)
            if e.turn_id != current and e.kind == "user"
        ),
        None,
    )
    labels = {
        "web_search": "web search",
        "web_fetch": "a web page",
        "read_today": "Today",
    }
    tools = dict.fromkeys(
        labels.get(e.payload["tool_name"], e.payload["tool_name"].replace("_", " "))
        for e in entries
        if prior and e.turn_id == prior and e.kind == "tool" and _ran(e.payload)
    )
    if not tools:
        return "I didn’t look up a source for my last reply. Treat it as unverified."
    return "For my last reply I used " + " and ".join(tools) + "."


def search_only(text: str) -> bool:
    """Hold any proposed result narration until we have actual sources."""
    text = " ".join(text.split()).rstrip(".!?")
    close = _CLOSE.fullmatch(text)
    return _terms(close["rest"] if close else text) is not None


def unverified_search(own: Sequence[Entry]) -> str | None:
    """A model-only reply cannot claim it searched or opened a page."""
    user = next((e.payload for e in own if e.kind == "user"), None)
    if not user or not search_only(user["text"]):
        return None
    if any(
        e.kind == "tool" and e.payload["tool_name"] == "web_search" and _ran(e.payload)
        for e in own
    ):
        return None
    if any(
        _note(e, "scope") and "web_search" not in e.payload["data"]["tools"]
        for e in own
    ):
        return "Web search isn't available in this chat."
    return "I didn't run a web search, so I don't have verified results."


def search_answer(own: Sequence[Entry], pieces: Sequence[dict]) -> str | None:
    """Cite only this search's linked results. Never copy a provider's title,
    snippet, address or source markers into a trusted assistant message.
    The native source records keep the original passages and links.
    """
    user = next((e.payload for e in own if e.kind == "user"), None)
    if not user or user.get("attachments"):
        return None
    text = " ".join(user["text"].split()).rstrip(".!?")
    results = [e.payload for e in own if e.kind == "tool"]
    names = [result["tool_name"] for result in results]
    if headlines(text) and names == ["web_search"]:
        if issue := _search_status(results[-1]):
            return issue
        if not any(p.get("kind") == "web" and p.get("url") for p in pieces):
            return "I couldn’t verify any headlines from that search."
        return None
    if close := _CLOSE.fullmatch(text):
        if (
            names != ["screen", "web_search"]
            or not _closed(own, close["app"])
            or not _terms(close["rest"])
        ):
            return None
    else:
        resumed = source_reply(text) == "web_search" and any(
            _note(e, SOURCE_SELECTED) and e.payload["data"].get("tool") == "web_search"
            for e in own
        )
        if names != ["web_search"] or not (resumed or _terms(text)):
            return None
    if status := _search_status(results[-1]):
        return status
    # The engine deduplicates by URL and assigns stable chat-wide numbers.
    tags = [f"S{p['n']}" for p in pieces if p["kind"] == "web" and p.get("url")]
    if not tags:
        return "The search returned no results with a usable link."
    count = "one web result" if len(tags) == 1 else f"{len(tags)} web results"
    return f"I found {count}. [{', '.join(tags)}]"


def web_pause(own: Sequence[Entry], name: str, args: dict) -> str | None:
    """Check model-proposed web calls too, even alongside a screen call.

    For a direct or compound lookup, a model can put both
    requests in a single step, or try a public query after searching locally.
    In neither case can it expand what the user chose to send.
    """
    user = next((e.payload for e in own if e.kind == "user"), None)
    if not user:
        return None
    if planned := headlines(user["text"]):
        if isinstance(planned, str):
            return planned
        if (
            name == planned["name"]
            and args == planned["arguments"]
            and not any(e.kind == "tool" for e in own)
        ):
            return None
        return "I can only look up the public topic you asked about."
    if source_reply(user["text"]):
        # No free-form follow-on web call can borrow a previous topic. Only
        # the single request built by resume_lookup may leave the Mac.
        if (
            name == "web_search"
            and not any(e.kind == "tool" for e in own)
            and any(
                _note(e, SOURCE_SELECTED) and e.payload["data"].get("tool") == name
                for e in own
            )
        ):
            return None
        return "I stopped a web request. What public terms should I search for?"
    text = " ".join(user["text"].split()).rstrip(".!?")
    close = _CLOSE.fullmatch(text)
    if close and re.match(
        r"(?:don't|do not|never) (?:search|look|check)\b",
        close["rest"].casefold().replace("’", "'"),
    ):
        return "I stopped the web request."
    if close and _SEARCH.fullmatch(close["rest"]):
        plan = _search(close["rest"], {"web_search", "search_knowledge"})
    else:
        terms = _terms(close["rest"] if close else text)
        if not terms:
            return None
        # This is a proposed search, never permission for a new one. Preserve
        # dates and spelling in explicitly typed queries.
        if any(
            m[0].casefold() not in ("and", "or", "without", "not")
            for m in _UNSAFE.finditer(terms)
        ) or security.query_has_personal(terms):
            return "What public search terms should I send to the search provider?"
        plan = {"name": "web_search", "arguments": {"query": terms}}
    if isinstance(plan, str):
        return plan
    if not plan or plan["name"] != "web_search":
        return "I stopped a web request because you asked about your saved information."
    previous = next(
        (
            e.payload
            for e in reversed(own)
            if e.kind == "tool" and e.payload["tool_name"] == "web_search"
        ),
        None,
    )
    if previous is not None:
        return (
            _search_status(previous)
            or "I ran the requested search and stopped before making another web request."
        )
    query = args.get("query")
    if (
        name != "web_search"
        or not isinstance(query, str)
        or " ".join(query.split()) != plan["arguments"]["query"]
    ):
        return "What exact search terms should I send to the public web?"
    if user.get("attachments"):
        return "What public search terms should I send to the search provider?"
    if close and not _closed(own, close["app"]):
        return "I couldn't confirm the app closed. Should I still search the web?"
    # Send only the normalized words supplied by the person. In particular
    # don't forward the model's spacing or control characters to the provider.
    args["query"] = plan["arguments"]["query"]
    return None


def _search_status(result: dict) -> str | None:
    if not _ran(result):
        return "The web search failed. I couldn't verify the answer."
    if result["result"].startswith("No web results for "):
        return "The web search returned no results."
    return None


def _closed(own: Sequence[Entry], app: str) -> bool:
    """Verify the original app and the latest screen after a successful close."""
    snapshots = [
        e.payload["data"]
        for e in own
        if e.kind == "note" and e.payload["what"] == snapshot.NOTE
    ]
    if len(snapshots) < 2 or snapshots[0]["app"] != app.casefold():
        return False
    latest = snapshots[-1]
    return (
        latest["source"] == "tool"
        and latest["app"] is None
        and any(
            e.kind == "tool"
            and e.payload["request_id"] == latest["request_id"]
            and e.payload["tool_name"] == "screen"
            and _ran(e.payload)
            for e in own
        )
    )


def _ran(tool: dict) -> bool:
    # A refused or declined call can have a result without having run.
    return tool["ms"] is not None and not tool["is_error"]


def follow_up(
    own: Sequence[Entry], turn_id: str, *, available: set[str]
) -> dict | str | None:
    """A single ordinary tool request, a grounded ending, or normal conversation.

    Called after the screen step or approval and once after the extra request.
    A previous attempt, even a failure, spends the second step.
    """
    user = next((e.payload for e in own if e.kind == "user"), None)
    if not user or user.get("attachments"):
        return None
    if any(_note(e, SOURCE_SELECTED) for e in own):
        result = next((e.payload for e in own if e.kind == "tool"), None)
        if result and result["tool_name"] == "web_search":
            return _search_status(result)
        if result and not _ran(result):
            return "I couldn't search your saved information."
        return None
    text = " ".join(user["text"].split()).rstrip(".!?")
    close = _CLOSE.fullmatch(text)
    switch = _SWITCH.fullmatch(text)
    if not (close or switch):
        return None
    results = [e.payload for e in own if e.kind == "tool"]
    seen = snapshot.latest_in(own, turn_id)
    if not results or seen is None:
        return None

    if close:
        if not _closed(own, close["app"]):
            if (
                len(results) == 1
                and results[0]["tool_name"] == "screen"
                and plan_close(text, seen)
            ):
                return "I couldn't confirm the app closed, so I didn't start a search."
            return None
        searches = [e for e in results if e["tool_name"] == "web_search"]
        if searches:
            return _search_status(searches[-1])
        if len(results) == 1:
            return _search(close["rest"], available)
        return None

    marks = [e for e in results if e["tool_name"] == "mark_emails"]
    if len(marks) != 1 or seen.app != "mail":
        return None
    mark = marks[0]
    confirmed = any(
        e.kind == "note"
        and e.payload["what"] == "confirmed"
        and e.payload["data"]["request_id"] == mark["request_id"]
        for e in own
    )
    if not confirmed or not _ran(mark):
        return "I didn't switch tabs."
    tabs = dict(apps.PROVIDERS[seen.app].tabs)
    wanted = switch["tab"].casefold()
    tab = next((k for k, v in tabs.items() if wanted in (k, v.casefold())), None)
    if tab is None:
        return "I couldn't find that tab in Mail."
    if seen.what and seen.what.tab == tab and not seen.what.q and not seen.open:
        return f"Mail is showing {tabs[tab]}."
    if "screen" not in available or any(e["tool_name"] == "screen" for e in results):
        return f"I couldn't switch Mail to {tabs[tab]}."
    return {"name": "screen", "arguments": {"action": "tab", "tab": tab}}
