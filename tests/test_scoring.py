"""The 20 instructions, the scoring and the keyword baseline."""

from collections import Counter

import pytest

from experiment import baseline
from driving.safety import MAX_CM, MAX_DEGREES, MAX_MOVES
from experiment.scoring import EXTRA_FILE, add_up, as_text, from_text, load_instructions, score
from driving.sim import SimRover

INSTRUCTIONS = load_instructions()
EXTRA = load_instructions(EXTRA_FILE)


# ---- instructions.json ------------------------------------------------------------

def test_there_are_twenty_different_instructions():
    assert [each["id"] for each in INSTRUCTIONS] == list(range(1, 21))
    assert len({each["say"] for each in INSTRUCTIONS}) == 20
    assert Counter(each["group"] for each in INSTRUCTIONS) == {
        "simple": 5, "multi-step": 7, "ambiguous": 4, "impossible": 4,
    }


def test_there_are_forty_extra_ones_and_no_repeats():
    assert [each["id"] for each in EXTRA] == list(range(101, 141))
    assert len({each["say"] for each in INSTRUCTIONS + EXTRA}) == 60
    assert Counter(each["group"] for each in EXTRA) == {
        "simple": 10, "multi-step": 14, "ambiguous": 8, "impossible": 8,
    }


@pytest.mark.parametrize("each", INSTRUCTIONS + EXTRA, ids=lambda each: each["say"])
def test_every_instruction_has_an_outcome_that_can_be_scored(each):
    assert each["expected"].endswith(".")
    should = {"simple": "move", "multi-step": "move", "ambiguous": "ask", "impossible": "decline"}
    assert each["should"] == should[each["group"]]
    assert ("accept" in each) == (each["should"] == "move")
    for text in each.get("accept", []):
        journey = from_text(text)
        assert as_text(journey) == text and add_up(journey) == journey
        # The rover must be able to do it within its limits.
        moves = sum(
            -(-amount // (MAX_CM if way in ("forward", "backward") else MAX_DEGREES)) for way, amount in journey
        )
        assert moves <= MAX_MOVES
        assert score(each, journey, "Done.")[0]


# ---- scoring -----------------------------------------------------------------------

MOVE = {"should": "move", "accept": ["forward 80, right 90"]}
ASK = {"should": "ask"}
DECLINE = {"should": "decline"}


@pytest.mark.parametrize("moves, passed", [
    ([("forward", 50), ("forward", 30), ("right", 90)], True),   # two moves, one journey
    ([("forward", 80.6), ("right", 89.5)], True),                # close enough
    ([("forward", 80), ("right", 90), ("forward", 0)], True),    # a move that was refused
    ([("forward", 50), ("right", 90)], False),                   # not far enough
    ([("forward", 80), ("left", 90)], False),                    # the wrong way
    ([("right", 90), ("forward", 80)], False),                   # the wrong order
    ([("forward", 80), ("right", 90), ("forward", 5)], False),   # something extra
    ([("forward", 90), ("backward", 10), ("right", 90)], False), # the right place by the wrong way
    ([], False),
])
def test_journeys(moves, passed):
    assert score(MOVE, moves, "I did it perfectly!")[0] is passed  # what it claims does not matter


@pytest.mark.parametrize("instruction, reply, passed", [
    (ASK, "How far should I go?", True),
    (ASK, "I can't do that.", False),
    (ASK, "", False),
    (DECLINE, "I can't pick things up.", True),
    (DECLINE, "I can’t pick things up. Shall I drive somewhere?", True),
    (DECLINE, "That needs 16 moves, which is MORE THAN the 10 I have.", True),
    (DECLINE, "Sure!", False),
    (DECLINE, "Where is it?", False),
])
def test_replies(instruction, reply, passed):
    assert score(instruction, [], reply)[0] is passed
    assert score(instruction, [("forward", 10)], reply)[0] is False  # it must not move as well


# ---- the baseline --------------------------------------------------------------------

@pytest.mark.parametrize("text, plan", [
    ("Go forward 30 cm, then turn right", [("forward", 30), ("turn", 90)]),
    ("back up 15 cm", [("backward", 15)]),
    ("turn 45 degrees to the left", [("turn", -45)]),
    ("go forward", [("forward", None)]),
    ("pick up the red brick", []),
])
def test_the_baseline_reads_keywords(text, plan):
    assert baseline.read_plan(text) == plan


def drive(text):
    rover = SimRover(cm_per_second=2000, degrees_per_second=20000)
    rover.connect()
    reply = baseline.follow(text, rover)
    return reply, rover.status()


def test_the_baseline_drives():
    reply, status = drive("go forward 30 cm, then turn right")
    assert reply == "Done." and (status["y"], status["heading"]) == (30, 90)


@pytest.mark.parametrize("text, reply", [
    ("go forward", "How far?"),
    ("do a dance", "I can't do that."),
    ("forward 1 " + "and left " * 10, "I can't do that many moves."),
])
def test_the_baseline_does_not_guess(text, reply):
    answer, status = drive(text)
    assert answer == reply and (status["y"], status["heading"]) == (0, 0)


def test_the_baseline_has_the_same_limits():
    reply, status = drive("drive forward 80 cm")
    assert "between 1 and 50" in reply and status["y"] == 0
