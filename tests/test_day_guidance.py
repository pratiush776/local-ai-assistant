"""Selection only. Answer quality needs an independent model comparison."""

import pytest

from assistant.agent import day_guidance


@pytest.mark.parametrize(
    "text",
    [
        "I'm learning to bind books. Plan my day around a fixed 2 pm class.",
        "Could you give me a realistic plan for tomorrow, with time for research?",
        "Please re-plan the rest of my afternoon. I still need to check two estimates.",
        "I lost an hour scrolling. Help me get back on track.",
        "I got distracted, how can I restart now?",
        "Map out the rest of today until 5. Don't move my appointments.",
    ],
)
def test_direct_request_selects_only_the_fixed_guide(text):
    assert day_guidance.select(text) == day_guidance.GUIDE


@pytest.mark.parametrize(
    "text",
    [
        "I lost an hour scrolling again.",
        "I got distracted. How much time is left before dinner?",
        "What’s on my schedule today?",
        "Should I plan my day around that meeting?",
        "Plan my day trip to the coast.",
        "Remind me to plan my day.",
        "Help me restart my laptop after scrolling.",
        "I got distracted. No coaching, please. Help me get back on track.",
        "Plan my day. Actually, scratch that.",
        "Copy this note. “I got distracted. Help me get back on track.”",
        "Draft a reply saying thanks. Please plan my day.",
        "I don't want coaching. Help me plan my day.",
        "Plan my day. Actually, don’t.",
        "The note said, plan my day.",
        "Proofread this. Plan my day.",
        "The file reads\n> Plan my day.",
    ],
)
def test_mentions_other_tasks_and_declines_keep_the_default(text):
    assert day_guidance.select(text) is None
