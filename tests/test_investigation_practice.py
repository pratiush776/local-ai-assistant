"""Fictional reviewed excerpts. No searches, user files, model or clock."""

import pytest

from assistant.today import investigate, investigation_evidence, investigation_practice
from assistant.today.findings import Source, WebNote
from assistant.today.investigation_topics import TOPICS


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unexpected(*a, **kw):
        pytest.fail("Unexpected inference")

    monkeypatch.setattr(investigate, "_ask", unexpected)


def reviewed(topic, goal, notes, insight, step, first, second):
    spec = TOPICS[topic]
    publishers = {title: host for host, title in spec.publishers.items()}
    links = [
        Source(title=title, text=text, url=f"https://{host}/guide")
        for (title, host), text in zip(publishers.items(), (first, second))
    ]
    note = WebNote(
        insight=insight,
        next_step=step,
        checked_on="2026-01-01",
        limit=investigation_evidence._LIMIT,
    )
    assert investigation_evidence.valid_review(spec, goal, notes, note, links)
    return topic, goal, notes, note, links


def guitar(gear, step="Use your metronome to switch between C and Am chords in time."):
    return reviewed(
        "guitar",
        "How can I change chords without pausing on guitar?",
        ["I stumble on Am to C in the verse.", gear],
        "Switch between two chords.",
        step,
        "Choose two chords and practice switching between them.",
        "Try a steady metronome beat for each chord change.",
    )


def photos(gear):
    return reviewed(
        "photos",
        "I need to back up the photos on my phone.",
        ["The concert photos are in an album on my phone.", gear],
        "Store copies in multiple locations.",
        "Copy the concert photos to your spare external drive.",
        "Store copies of the pictures in different locations.",
        "A backup plan can make use of multiple backup locations.",
    )


def test_chord_order_follows_the_owner_and_the_check_is_a_question():
    args = guitar("Found the little metronome in my case.")
    plan = investigation_practice.prepare(*args, model="any-model")
    assert plan.start.index("Am") < plan.start.index(" C ")
    assert "metronome" in plan.start and "click" in plan.check
    assert "C" in plan.check and plan.check.endswith("?")
    assert "slow" in plan.adjust
    assert investigation_practice.valid(plan, *args)
    assert not investigation_practice.valid(
        plan.model_copy(update={"adjust": "I heard you play that perfectly."}), *args
    )


@pytest.mark.parametrize(
    "step",
    [
        "Practice switching between Am and C chords slowly.",
        "Switch between Am and C chords without a metronome.",
    ],
)
def test_unaided_practice_works_with_an_explicit_constraint(step):
    args = guitar("I don't have a metronome.", step)
    plan = investigation_practice.prepare(*args)
    assert "Count" in plan.start and "two" in plan.check
    assert "metronome" not in str(plan)


@pytest.mark.parametrize(
    "gear",
    [
        "My friend has a metronome.",
        "I'd like a metronome.",
        "I have a metronome. My metronome is broken.",
        "I no longer have my metronome.",
    ],
)
def test_a_publisher_or_step_cannot_supply_a_missing_tool(gear):
    assert investigation_practice.prepare(*guitar(gear)) is None


def test_chord_change_must_be_grounded_and_unambiguous():
    topic, goal, notes, note, links = guitar("I have a metronome.")
    plan = investigation_practice.prepare(topic, goal, notes, note, links)
    assert plan
    for changed in [["The change is F to C.", notes[1]], [*notes, "C to Am instead."]]:
        assert not investigation_practice.valid(plan, topic, goal, changed, note, links)
        assert investigation_practice.prepare(topic, goal, changed, note, links) is None


def test_copy_trial_is_limited_to_one_file_and_preserves_the_original():
    args = photos("I have a spare external drive.")
    plan = investigation_practice.prepare(*args)
    assert "one photo" in plan.start and "empty folder" in plan.start
    assert "original in place" in plan.start
    assert "from the drive" in plan.check and "just one" in plan.check
    assert "fresh folder" in plan.adjust
    assert "each copy beside its original" in plan.check
    assert "byte for byte" in plan.check
    assert "Keep the originals" in plan.adjust
    assert "recopy the set" in plan.adjust and "verified folder" in plan.adjust
    assert "file counts" in plan.check and "reopen" in plan.adjust


@pytest.mark.parametrize(
    "gear",
    [
        "I'm considering an external drive.",
        "I have no spare external drive.",
        "My external drive is full.",
        "I have a USB drive. That drive is locked away.",
        "I have a portable drive. I left my drive at home.",
        "I have an external drive. I can’t use that drive here.",
        "I have an external drive. It's broken.",
        "I have a folder on my phone.",
    ],
)
def test_no_copy_trial_without_an_independent_destination(gear):
    assert investigation_practice.prepare(*photos(gear)) is None


@pytest.mark.parametrize(
    "insight,step,first,second,marker",
    [
        (
            "Overlap objects to show depth.",
            "Try overlapping the two jars in your sketch.",
            "Overlap two objects to make depth clearer.",
            "Artists often show distance by overlapping shapes in a drawing.",
            "outline",
        ),
        (
            "Draw distant objects smaller.",
            "Sketch the farther jar smaller in your drawing.",
            "Draw distant objects smaller to show depth.",
            "Objects far from you appear smaller in the drawing.",
            "size",
        ),
    ],
)
def test_drawing_trials_follow_the_reviewed_technique(
    insight, step, first, second, marker
):
    args = reviewed(
        "drawing",
        "My drawing looks flat. How do I show depth?",
        ["I made a sketch of two jars."],
        insight,
        step,
        first,
        second,
    )
    plan = investigation_practice.prepare(*args)
    assert marker in str(plan)
    assert plan.check.endswith("?") and plan.adjust.startswith("If ")


def test_audio_preview_checks_both_sides_of_the_cut_on_a_copy():
    args = reviewed(
        "audio",
        "How can I smooth this abrupt audio edit? It clicks.",
        ["The first clip is rain and the second clip is wind."],
        "A crossfade smooths an edit.",
        "Try a crossfade between the rain and wind clips.",
        "A crossfade smooths an edit by fading out the first clip.",
        "Crossfading can help avoid clicks at an edit between clips.",
    )
    plan = investigation_practice.prepare(*args)
    assert "copy" in plan.start and "preview" in plan.start
    assert "with and without" in plan.check and "shorten" in plan.adjust
    assert "both are clear" in plan.adjust and "longer fade on the copy" in plan.adjust
    assert "click" in plan.check and "either sound" in plan.adjust
    topic, goal, _, note, links = args
    location = "The jump is between the rain and the wind."
    trial = investigation_practice.prepare(topic, goal, [location], note, links)
    assert "between the rain and the wind" in trial.start
    other = "The cut is between the drums and the wind."
    ambiguous = investigation_practice.prepare(
        topic, goal, [location, other], note, links
    )
    assert "at that cut" in ambiguous.start


def test_do_not_extend_advice_if_an_excerpt_warns_against_it():
    args = reviewed(
        "audio",
        "How can I smooth this audio edit?",
        ["The two clips are spoken words."],
        "A crossfade smooths an edit.",
        "Apply a crossfade between the two clips.",
        "A crossfade can soften an abrupt edit in music.",
        "Avoid using a crossfade between clips of speech.",
    )
    assert investigation_practice.prepare(*args) is None


def test_unreviewed_or_mismatched_guidance_is_never_extended():
    topic, goal, notes, note, links = guitar("I have a metronome.")
    assert not investigation_practice.prepare("other", goal, notes, note, links)
    assert not investigation_practice.prepare(topic, goal, notes, note, links[:1])
    assert not investigation_practice.prepare(topic, goal, notes, note, links * 2)
    links[1] = links[1].model_copy(update={"text": "Play two chords together."})
    assert not investigation_practice.prepare(topic, goal, notes, note, links)


def test_a_simple_fade_does_not_imply_an_overlap():
    args = reviewed(
        "audio",
        "How can I smooth the edit in my recording?",
        ["The audio clips are rain and wind."],
        "Use fades to smooth audio clips.",
        "Try a short fade on the rain clip.",
        "Use short fades to smooth the ends of audio clips.",
        "A fade can ease an abrupt transition between clips.",
    )
    plan = investigation_practice.prepare(*args)
    assert "short fade" in plan.start and "crossfade" not in str(plan)
    topic, goal, notes, note, links = args
    assert not investigation_practice.prepare(
        topic, goal + " No fades.", notes, note, links
    )
