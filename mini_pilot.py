"""
mini_pilot.py: lets our own mini model drive the rover.

The model writes a plan in the tiny code from mini_data.py. This file turns the
plan into calls to the same Rover methods that Claude uses. Each move then goes
through the same code as Claude's, in pilot.py: approval, limits, STOP and the log.

Two differences from Claude. The mini model plans every move at once, before
anything happens. So if one move is refused or cut short, the rest of the plan is
dropped, because it no longer makes sense. And the model does not write its own
replies or remember the last instruction: it picks one of the six replies below.

To type to the model yourself, using a simulated rover:  python mini_pilot.py
"""

import re

from mini_data import LONGEST_SENTENCE
from pilot import Cancelled, Pilot
from safety import MAX_MOVES, MoveRefused, check_cm, check_degrees

REPLIES = {
    "?far": "How far should I go? Please type the whole instruction again.",
    "?way": "Which way should I turn? Please type the whole instruction again.",
    "?what": "What would you like me to do?",
    "!do": "I can't do that.",
    "!limit": f"I can't do that. It needs more than {MAX_MOVES} moves.",
    "!sensor": "I can't do that. I have no sensor to tell me when.",
}
MUDDLED = "Sorry, I got muddled."  # the model wrote something that is not a plan
TOO_LONG = f"I can't do that. I can only read {LONGEST_SENTENCE} letters at a time."
CUT_SHORT = "I stopped there and dropped the rest of the plan."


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


class MiniPilot(Pilot):
    """Drives one rover with the mini model."""

    NOT_APPROVED = "Not approved, so nothing moved."

    def follow(self, instruction, client, model, tell, may_move, cancelled):
        """
        Carry out one instruction. Returns the reply.

        This is used exactly like Pilot.follow. Here, client is the mini model
        itself, and model is its name.
        """
        self._moves = 0

        def say(reply, **details):
            tell("model", reply, model=model, **details)
            return reply

        if len(instruction) > LONGEST_SENTENCE:  # it never learned to read more
            return say(TOO_LONG)
        code = client.write(instruction)
        if cancelled():
            raise Cancelled()
        if code in REPLIES:
            return say(REPLIES[code], wrote=code)
        plan = read_plan(code)
        if plan is None:
            return say(MUDDLED, wrote=code)

        tell("plan", code, model=model, calls=[f"{name}({amount:g})" for name, amount in plan])
        try:
            # Check the whole plan first, so a bad one never starts.
            if len(plan) > MAX_MOVES:
                raise MoveRefused(f"That is more than {MAX_MOVES} moves.")
            for name, amount in plan:
                check_degrees(amount) if name == "turn" else check_cm(amount)
        except MoveRefused as error:
            return say(f"I can't do that. {error}")

        for name, amount in plan:
            inputs = {"degrees" if name == "turn" else "cm": amount}
            _, failed = self._use(name, inputs, tell, may_move, cancelled)
            if failed:
                return say(CUT_SHORT)
        return say("Done.")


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
        reply = MiniPilot(rover).follow(
            text, model, about["name"], tell=lambda kind, words, **details: None,
            may_move=lambda command, words: True, cancelled=lambda: False,
        )
        print(f"Rover did:   {as_text(add_up(rover.did)) or 'nothing'}")
        print(f"Reply:       {reply}")


if __name__ == "__main__":
    try:
        chat()
    except (KeyboardInterrupt, EOFError):
        print()
