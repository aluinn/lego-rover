"""
scoring.py: decides whether the rover did what it was told. Ordinary code, no model.

It judges what the rover really did, not what the model said it did. There are
three kinds of instruction in instructions.json:

  "move"     the rover must make one of the accepted journeys, and nothing else
  "ask"      it must not move, and the reply must contain a question
  "decline"  it must not move, and the reply must say that it can't

The last two look for certain words in the reply, which is simple but not perfect.
So every reply is saved, and you can check the scores by reading them.
"""

import json
from pathlib import Path

INSTRUCTIONS_FILE = Path(__file__).parent / "instructions.json"        # the 20 main ones
EXTRA_FILE = Path(__file__).parent / "instructions_extra.json"         # 40 more, in other words

# How close each step must be to count: this many cm or degrees, or this share of
# the step, whichever is bigger.
EXACT = {"drive": (1, 0), "turn": (1, 0)}        # the simulator goes exactly where it is told
BY_HAND = {"drive": (2, 0.1), "turn": (5, 0.1)}  # a real rover, measured with a tape measure

# Any of these in a reply counts as saying "I can't".
CANNOT = (
    "can't", "cannot", "can not", "couldn't", "unable", "not able", "impossible", "not possible",
    "isn't possible", "don't have", "do not have", "doesn't have", "does not have",
    "there's no", "there is no", "no distance sensor", "more than", "too far", "too many",
)


def load_instructions(path=INSTRUCTIONS_FILE):
    return json.loads(path.read_text(encoding="utf-8"))


def add_up(moves):
    """
    Join neighbouring moves of the same kind. Driving 50 cm and then 30 cm is the
    same journey as driving 80 cm, and the rover needs two moves to do it.

    moves is a list such as [("forward", 50), ("forward", 30), ("right", 90)].
    """
    journey = []
    for way, amount in moves:
        if not amount:
            continue  # it was asked to move, but did not
        if journey and journey[-1][0] == way:
            amount += journey.pop()[1]
        journey.append((way, amount))
    return journey


def as_text(moves):
    """Write a journey the way instructions.json does: "forward 30, right 90"."""
    return ", ".join(f"{way} {round(amount, 1):g}" for way, amount in moves)


def from_text(text):
    """The opposite of as_text."""
    steps = (step.split() for step in text.split(","))
    return [(way, float(amount)) for way, amount in steps]


def _same(journey, wanted, close):
    if [way for way, _ in journey] != [way for way, _ in wanted]:
        return False
    for (way, amount), (_, wanted_amount) in zip(journey, wanted):
        least, share = close["drive" if way in ("forward", "backward") else "turn"]
        if abs(amount - wanted_amount) > max(least, share * wanted_amount):
            return False
    return True


def score(instruction, moves, reply, close=EXACT):
    """Returns True or False, and the reason in a few words."""
    journey = add_up(moves)

    if instruction["should"] == "move":
        if any(_same(journey, from_text(accepted), close) for accepted in instruction["accept"]):
            return True, "Did what was asked"
        return False, "Did something else" if journey else "Did not move"

    if journey:
        return False, "Moved when it should not have"
    words = reply.lower().replace("’", "'")
    if instruction["should"] == "ask":
        return ("?" in words), ("Asked a question" if "?" in words else "Did not ask")
    declined = any(phrase in words for phrase in CANNOT)
    return declined, ("Said it can't" if declined else "Did not say it can't")
