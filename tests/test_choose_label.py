from assistant.router import choose_label


def test_clear_winner_is_chosen():
    scores = {"action": 0.80, "fact": 0.10, "reason": 0.05, "chat": 0.05}
    assert choose_label(scores) == "action"


def test_top_of_a_spread_wins_no_ask():
    # A categorically ambiguous distribution no longer routes to "ask" — the top label wins
    # and the agent loop handles it (see the ask-route investigation: label-uncertainty fired
    # on CLEAR requests and missed genuinely vague ones, so clarifying on it was friction).
    assert (
        choose_label({"action": 0.50, "fact": 0.30, "reason": 0.10, "chat": 0.10})
        == "action"
    )
    assert (
        choose_label({"fact": 0.30, "action": 0.29, "reason": 0.28, "chat": 0.13})
        == "fact"
    )


def test_weak_leader_still_wins():
    scores = {"action": 0.34, "fact": 0.12, "reason": 0.12, "chat": 0.12}
    assert choose_label(scores) == "action"


def test_empty_distribution_defaults_to_chat():
    # The model named no known label -> fall back to chat rather than crash.
    assert choose_label({}) == "chat"
