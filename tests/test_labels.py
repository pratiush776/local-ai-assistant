"""What the screen says of a tool's work (`labels`): the sentence while it runs, the
line it leaves once done or failed, written by code from the request's arguments, and
the arguments shown as plain text only, whatever the model put in them."""

import pytest

from assistant.api import labels
from assistant.tools import menu

LONG = {"write_email", "picture"}  # the changes with a long text to write

# A request whose arguments name what it works on: its sentence, its line once done,
# its line once failed.
NAMED = [
    (
        "web_search",
        {"query": "tide times"},
        (
            "Searching the web: tide times…",
            "Searched the web: tide times",
            "Could not search the web: tide times",
        ),
    ),
    (
        "web_fetch",
        {"url": "https://www.bbc.co.uk/news"},
        (
            "Reading www.bbc.co.uk…",
            "Read www.bbc.co.uk",
            "www.bbc.co.uk: could not be read",
        ),
    ),
    (
        "list_events",
        {"date": "2024-05-16"},
        (
            "Checking your calendar for Thursday, May 16…",
            "Checked your calendar for Thursday, May 16",
            "Could not check your calendar for Thursday, May 16",
        ),
    ),
    (
        "list_events",
        {"date": "2024-05-16", "until": "2024-05-17"},
        (
            "Checking your calendar from Thursday, May 16 to Friday, May 17…",
            "Checked your calendar from Thursday, May 16 to Friday, May 17",
            "Could not check your calendar from Thursday, May 16 to Friday, May 17",
        ),
    ),
    (
        "find_event",
        {"title": "Dentist"},
        (
            "Looking for Dentist in your calendar…",
            "Looked for Dentist in your calendar",
            "Could not look for Dentist in your calendar",
        ),
    ),
    (
        "add_event",
        {"title": "Dentist", "date": "2024-05-16"},
        (
            'Adding "Dentist" to your calendar…',
            'Added "Dentist" to your calendar',
            'Could not add "Dentist" to your calendar',
        ),
    ),
    (
        "create_calendar_event",
        {"title": "Team lunch", "date": "2024-05-16"},
        (
            'Adding "Team lunch" and sending the invitations…',
            'Added "Team lunch" and sent the invitations',
            'Could not add "Team lunch"',
        ),
    ),
    (
        "list_reminders",
        {"date": "2024-05-16"},
        (
            "Checking your reminders for Thursday, May 16…",
            "Checked your reminders for Thursday, May 16",
            "Could not check your reminders for Thursday, May 16",
        ),
    ),
    (
        "add_reminder",
        {"text": "buy milk", "date": "2024-05-16"},
        (
            'Adding the reminder "buy milk"…',
            'Added the reminder "buy milk"',
            'Could not add the reminder "buy milk"',
        ),
    ),
    (
        "add_reminder_from_now",
        {"text": "call Sam", "minutes": 10},
        (
            'Adding the reminder "call Sam"…',
            'Added the reminder "call Sam"',
            'Could not add the reminder "call Sam"',
        ),
    ),
    (
        "find_emails",
        {"words": "invoice", "sender": "Northwind"},
        (
            "Searching your email: invoice from Northwind…",
            "Searched your email: invoice from Northwind",
            "Could not search your email: invoice from Northwind",
        ),
    ),
    (
        "find_emails",
        {"sender": "Northwind", "which": "unread"},
        (
            "Searching your email: from Northwind…",
            "Searched your email: from Northwind",
            "Could not search your email: from Northwind",
        ),
    ),
    (
        "find_emails",
        {"which": "starred"},
        ("Showing Starred…", "Showed Starred", "Could not show Starred"),
    ),
    (
        "find_emails",
        {"label": "starred"},
        ("Showing Starred…", "Showed Starred", "Could not show Starred"),
    ),
    (
        "find_emails",
        {"label": "Taxes", "which": "unread"},
        ("Showing Taxes…", "Showed Taxes", "Could not show Taxes"),
    ),
    (
        "read_email",
        {"number": 4},
        ("Opening email 4…", "Opened email 4", "Could not open email 4"),
    ),
    (
        "screen",
        {"action": "back"},
        ("Going back…", "Went back to the list", "Could not go back"),
    ),
    (
        "screen",
        {"action": "close", "app": "Calendar"},  # a close acts on what is on screen
        ("Closing the app…", "Closed the app", "Could not close the app"),
    ),
    (
        "screen",
        {"action": " Tab ", "tab": "Unread"},
        ("Switching to Unread…", "Switched to Unread", "Could not switch to Unread"),
    ),
    (
        "screen",
        {"action": "open", "app": "Mail"},
        ("Opening Mail…", "Opened Mail", "Could not open Mail"),
    ),
    (
        "draft_email",
        {"to": "mark@example.com", "subject": "Saturday", "body": "8 works."},
        (
            'Writing the draft "Saturday"…',
            'Wrote the draft "Saturday"',
            'Could not write the draft "Saturday"',
        ),
    ),
    (
        "search_knowledge",
        {"query": "lease"},
        (
            "Searching your files: lease…",
            "Searched your files: lease",
            "Could not search your files: lease",
        ),
    ),
    (
        "deep_search",
        {"query": "lease"},
        (
            "Searching your files: lease…",
            "Searched your files: lease",
            "Could not search your files: lease",
        ),
    ),
    (
        "find_people",
        {"query": "Mark"},
        (
            "Looking for Mark in People…",
            "Looked for Mark in People",
            "Could not look for Mark in People",
        ),
    ),
    (
        "add_person",
        {"name": "Mark"},
        (
            "Adding Mark to People…",
            "Added Mark to People",
            "Could not add Mark to People",
        ),
    ),
]


def said(name, args):
    return (
        labels.label(name, args),
        labels.line(name, args, True),
        labels.line(name, args, False),
    )


@pytest.mark.parametrize(("name", "args", "expected"), NAMED)
def test_a_request_is_named_from_its_arguments(name, args, expected):
    assert said(name, args) == expected


# A request that names nothing, by tool: one with no arguments, except a picture's,
# which is started from its description (one with none is the stand-in while pictures
# are switched off).
NOTHING_NAMED = {"make_picture": {"description": "A red fox in the snow at dawn."}}


@pytest.mark.parametrize("name", sorted(labels.WORDS))
def test_every_tool_has_its_plain_words_while_and_after(name):
    plain = labels.WORDS[name]
    # with nothing to name, a request is said in its tool's plain words
    args = NOTHING_NAMED.get(name, {})
    assert said(name, args) == (plain.doing, plain.done, plain.failed)
    assert plain.doing.endswith("…") and plain.doing.count("…") == 1
    assert not plain.done.endswith("…") and not plain.failed.endswith("…")
    assert len({plain.doing, plain.done, plain.failed}) == 3


@pytest.mark.parametrize(
    "name, what, sentence",
    [
        ("find", "events", "Checking your calendar…"),
        ("find", "emails", "Searching your email…"),
        ("find", "notes", "Searching your files…"),
        ("find", "something", "Looking for it…"),
        ("open", "email 2", "Opening it…"),
        ("day", None, "Checking your day…"),
        ("web", None, "Looking on the web…"),
        ("work_out", None, "Working it out…"),
        ("write_email", None, "Writing a draft…"),
        ("picture", None, "Describing your picture…"),
        *((name, None, None) for name in sorted(menu.CHANGES - LONG)),
    ],
)
def test_a_request_still_being_written_is_named(name, what, sentence):
    """With no more than its tool, and its `what`; a change that will ask is silent."""
    assert labels.naming(name, what) == sentence


def test_a_picture_or_a_video_is_said_as_started_in_the_background():
    fox = {"description": "A red fox in the snow at dawn.", "size": "large"}
    assert said("make_picture", fox) == (
        "Starting your picture…",
        "Started your picture",
        "Could not start your picture",
    )
    assert said("make_video", {"description": "Waves on a beach.", "seconds": 15}) == (
        "Starting your video…",
        "Started your video",
        "Could not start your video",
    )


def test_the_picture_stand_in_while_pictures_are_off_is_any_work():
    # recorded with no arguments, it starts nothing: it is not said to start a picture
    assert said("make_picture", {}) == said("something_new", {})


def test_a_tool_not_in_the_table_is_any_work():
    assert said("something_new", {"query": "x"}) == (
        "Working…",
        "Finished a step",
        "A step did not work",
    )
    assert labels.WORKING == "Working…"


def test_a_step_is_its_name_its_line_and_whether_it_was_done():
    assert labels.step("read_email", {"number": 4}, False) == {
        "name": "read_email",
        "line": "Could not open email 4",
        "ok": False,
    }


# ---------- arguments the model wrote, as they are shown ----------


def test_a_long_argument_is_cut_with_one_ellipsis():
    query = "word " * 40
    doing, done, failed = said("web_search", {"query": query})
    shown = " ".join(query.split())[: labels.CUT].rstrip() + "…"
    assert doing == f"Searching the web: {shown}"  # the cut's ellipsis, not a second
    assert done == f"Searched the web: {shown}"
    assert failed == f"Could not search the web: {shown}"
    assert len(shown) <= labels.CUT + 1
    # exactly at the length: nothing cut
    exact = "x" * labels.CUT
    assert (
        labels.label("web_search", {"query": exact}) == f"Searching the web: {exact}…"
    )


def test_an_argument_is_one_plain_line():
    hostile = "tide\ntimes\r\n\t today\u2028now\u202e\u200b  please\x00\x1b[31m"
    assert labels.label("web_search", {"query": hostile}) == (
        "Searching the web: tide times today now please [31m…"
    )


def test_markup_in_an_argument_is_text_never_rendered():
    # the page shows the line as text: the characters stay as they were written
    args = {"text": "<img src=x onerror=alert(1)> **bold** [a](http://x.y)"}
    assert labels.label("add_reminder", args) == (
        'Adding the reminder "<img src=x onerror=alert(1)> **bold** [a](http://x.y)"…'
    )


@pytest.mark.parametrize(
    ("url", "host"),
    [
        (
            "https://user:secret@news.example.com:8443/a/b?token=abc#top",
            "news.example.com",
        ),
        ("http://Example.COM/path", "example.com"),
        ("https://www.bbc.co.uk./", "www.bbc.co.uk"),
        ("  https://example.org/x  ", "example.org"),
    ],
)
def test_a_web_address_shows_its_host_alone(url, host):
    assert said("web_fetch", {"url": url}) == (
        f"Reading {host}…",
        f"Read {host}",
        f"{host}: could not be read",
    )


@pytest.mark.parametrize(
    "url",
    [
        "example.com/page",  # no scheme: the tool would not read it
        "javascript:alert(1)",
        "ftp://files.example.com/a",
        "file:///etc/passwd",
        "https://localhost/admin",
        "https://[::1]/x",
        "http://[bad",
        "https://exa<b>mple.com/",
        "",
        42,
        None,
        ["https://example.com"],
    ],
)
def test_a_web_address_with_no_readable_host_is_the_page(url):
    assert said("web_fetch", {"url": url}) == (
        "Reading the page…",
        "Read the page",
        "The page could not be read",
    )


def test_a_long_host_is_cut():
    host = "a" * 70 + ".example.com"
    assert labels.label("web_fetch", {"url": f"https://{host}/"}) == (
        f"Reading {host[: labels.CUT]}…"
    )


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("web_search", {"query": 12}),
        ("web_search", {"query": ["tides"]}),
        ("web_search", {"query": {"q": "tides"}}),
        ("web_search", {"query": None}),
        ("web_search", {"query": " \n\t "}),
        ("web_search", "tides"),  # arguments that are no object
        ("web_search", None),
        ("read_email", {"number": True}),
        ("read_email", {"number": "4"}),
        ("read_email", {"number": 0}),
        ("read_email", {"number": 4.0}),
        ("list_events", {"date": "tomorrow"}),
        ("list_events", {"date": "2024-02-30"}),
        ("list_events", {"date": 20240516}),
        ("list_reminders", {"done": True}),
        ("add_reminder", {"text": 7, "date": "2024-05-16"}),
        ("find_emails", {"which": "all"}),
        ("find_emails", {"which": "spam"}),
        ("find_emails", {"newer_than_days": 7}),
        ("screen", {"action": "tab"}),
        ("screen", {"action": "open", "app": 3}),
        ("screen", {"action": "fly"}),
        ("screen", {"action": None}),
    ],
)
def test_an_argument_that_names_nothing_keeps_the_plain_words(name, args):
    plain = labels.WORDS[name]
    assert said(name, args) == (plain.doing, plain.done, plain.failed)


def test_a_last_day_that_is_no_day_or_the_same_is_one_day():
    for until in ("next week", "2024-05-16", None):
        assert labels.label("list_events", {"date": "2024-05-16", "until": until}) == (
            "Checking your calendar for Thursday, May 16…"
        )


def test_a_failure_never_says_the_errors_words():
    # the line is the tool's: nothing from the result reaches it
    assert labels.line("web_fetch", {"url": "https://a.example.com/x"}, False) == (
        "a.example.com: could not be read"
    )
