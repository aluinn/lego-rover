"""
baseline.py: drives by spotting keywords, with no language model at all.

This is what the model is compared with. If a few lines of code can follow an
instruction just as well, then the model is not adding anything.

It splits the sentence at commas, "then" and "and". In each part it looks for
"forward", "back", "left" or "right", and the first number. It knows nothing
about units, repeats, or what the rest of the words mean.
"""

import re

from driving.safety import MAX_MOVES, MoveRefused

USUAL_TURN = 90  # degrees, when no number is given


def read_plan(text):
    """Turn a sentence into a list such as [("forward", 30), ("turn", 90)]."""
    plan = []
    for part in re.split(r",|\bthen\b|\band\b", text.lower()):
        number = re.search(r"\d+(\.\d+)?", part)
        amount = float(number.group()) if number else None
        if "forward" in part:
            plan.append(("forward", amount))
        elif "back" in part:
            plan.append(("backward", amount))
        elif "left" in part:
            plan.append(("turn", -(amount or USUAL_TURN)))
        elif "right" in part:
            plan.append(("turn", amount or USUAL_TURN))
    return plan


def follow(text, rover):
    """Carry out an instruction. Returns a reply, as the language model does."""
    plan = read_plan(text)
    if not plan:
        return "I can't do that."
    if len(plan) > MAX_MOVES:
        return "I can't do that many moves."
    if any(amount is None for _, amount in plan):
        return "How far?"
    try:
        for name, amount in plan:
            getattr(rover, name)(amount)  # rover.forward, rover.backward or rover.turn
    except MoveRefused as error:
        return f"I can't do that. {error}"
    return "Done."
