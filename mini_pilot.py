"""
mini_pilot.py: lets our own mini model drive the rover.

The model writes a plan in the tiny code from mini_data.py. This file turns the
plan into calls to the same Rover methods that Claude uses, with the same limits.

Two differences from Claude. The mini model plans every move at once, before
anything happens, so it cannot react to a move that is cut short. And it does not
write its own replies: it picks one of the six below.

To type to the model yourself, using a simulated rover:  python mini_pilot.py
"""

import re

from safety import MAX_MOVES, MoveRefused, check_cm, check_degrees

REPLIES = {
    "?far": "How far should I go?",
    "?way": "Which way should I turn?",
    "?what": "What would you like me to do?",
    "!do": "I can't do that.",
    "!limit": f"I can't do that. It needs more than {MAX_MOVES} moves.",
    "!sensor": "I can't do that. I have no sensor to tell me when.",
}
MUDDLED = "Sorry, I got muddled."  # the model wrote something that is not a plan


class NoMiniModel(Exception):
    """The mini model has not been trained, or PyTorch is not installed."""


def load():
    """Load the trained model. Returns the model, and how it was trained."""
    try:
        import mini_model  # here and not at the top, because it needs PyTorch
        return mini_model.load()
    except ImportError as error:
        raise NoMiniModel("The mini model needs PyTorch: pip install -r requirements-mini.txt") from error
    except FileNotFoundError as error:
        raise NoMiniModel("The mini model has not been trained yet: python mini_train.py") from error


def read_plan(code):
    """Turn "f30 r90" into [("forward", 30), ("turn", 90)]. Returns None if it makes no sense."""
    plan = []
    for piece in code.split():
        match = re.fullmatch(r"([fblr])(\d+(?:\.\d+)?)", piece)
        if not match:
            return None
        letter, amount = match[1], float(match[2])
        plan.append({"f": ("forward", amount), "b": ("backward", amount),
                     "r": ("turn", amount), "l": ("turn", -amount)}[letter])
    return plan or None


def follow(text, rover, model):
    """Carry out an instruction. Returns a reply, and the calls the model asked for."""
    code = model.write(text)
    if code in REPLIES:
        return REPLIES[code], []
    plan = read_plan(code)
    if plan is None:
        return MUDDLED, []
    calls = [f"{name}({amount:g})" for name, amount in plan]
    try:
        # Check the whole plan first, so a bad one never starts.
        if len(plan) > MAX_MOVES:
            raise MoveRefused(f"That is more than {MAX_MOVES} moves.")
        for name, amount in plan:
            check_degrees(amount) if name == "turn" else check_cm(amount)
        for name, amount in plan:
            getattr(rover, name)(amount)
    except MoveRefused as error:
        return f"I can't do that. {error}", calls
    return "Done.", calls


def chat():
    """Type an instruction, and see the model's plan and what a simulated rover does with it."""
    from evaluate import WatchedRover  # a very fast simulator that remembers its moves
    from scoring import add_up, as_text
    try:
        model, about = load()
    except NoMiniModel as error:
        raise SystemExit(str(error))
    print(f"{about['name']}: {about['parameters']:,} adjustable numbers. Press Enter on its own to finish.")
    while text := input("\nYou: ").strip():
        rover = WatchedRover()
        rover.connect()
        print(f"Model wrote: {model.write(text)}")
        reply, _ = follow(text, rover, model)
        print(f"Rover did:   {as_text(add_up(rover.did)) or 'nothing'}")
        print(f"Reply:       {reply}")


if __name__ == "__main__":
    try:
        chat()
    except (KeyboardInterrupt, EOFError):
        print()
