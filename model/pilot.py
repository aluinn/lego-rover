"""
pilot.py: lets our own mini language model drive the rover.

The model never touches the motors. It reads an instruction and writes a plan in
the tiny code from mini_data.py, such as "f30 r90". This file checks the plan and
turns it into calls to the Rover methods, one at a time. The limits come from
safety.py, so the model cannot get past them.

The model plans every move at once, before anything happens. So if one move is
refused or cut short, the rest of the plan is dropped, because it no longer makes
sense. The model does not remember the last instruction, and it does not write its
own replies: it picks one of the six below.

To type to the model yourself, using a simulated rover:  python -m model.pilot
"""

import re

from model.mini_data import LONGEST_SENTENCE
from driving.safety import MAX_MOVES, MoveRefused, check_cm, check_degrees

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
NOT_APPROVED = "Not approved, so nothing moved."
CUT_SHORT = "I stopped there and dropped the rest of the plan."


class NoModel(Exception):
    """The model has not been trained, or PyTorch is not installed."""


class Cancelled(Exception):
    """STOP was pressed, so the rest of the plan must not happen."""


class PilotError(Exception):
    """The plan had to end early. The message says why, in plain English."""


def load():
    """Load the trained model. Returns the model, and how it was trained."""
    try:
        from model import mini_model  # here and not at the top, because it needs PyTorch
        return mini_model.load()
    except ImportError as error:
        raise NoModel("The mini model needs PyTorch: pip install -r requirements.txt") from error
    except FileNotFoundError as error:
        raise NoModel("The mini model has not been trained yet: python -m model.mini_train") from error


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


def check_plan(plan):
    """Raise MoveRefused if any part of a plan breaks the limits."""
    if len(plan) > MAX_MOVES:
        raise MoveRefused(f"That is more than {MAX_MOVES} moves.")
    for name, amount in plan:
        check_degrees(amount) if name == "turn" else check_cm(amount)


def as_command(name, amount):
    """Write a move the way it looks in Python, such as forward(30)."""
    return f"{name}({amount:g})"


def in_words(name, amount):
    """Say what a move means, such as "Turn left 90°", so it is easy to approve."""
    if name == "turn":
        return f"Turn {'right' if amount > 0 else 'left'} {abs(amount):g}°"
    return f"Go {name} {amount:g} cm"


class Pilot:
    """Drives one rover with the model."""

    def __init__(self, rover):
        self.rover = rover

    def follow(self, instruction, model, name, tell, may_move, cancelled):
        """
        Carry out one instruction. Returns the reply.

        model, name         the model, and what it is called
        tell(kind, text)    called with each thing that happens
        may_move(command, words)   asks before each move: True or False
        cancelled()         True once STOP has been pressed
        """
        def say(reply, **details):
            tell("model", reply, model=name, **details)
            return reply

        if len(instruction) > LONGEST_SENTENCE:  # it never learned to read more
            return say(TOO_LONG)
        code = model.write(instruction)
        if cancelled():
            raise Cancelled()
        if code in REPLIES:
            return say(REPLIES[code], wrote=code)
        plan = read_plan(code)
        if plan is None:
            return say(MUDDLED, wrote=code)

        tell("plan", code, model=name, calls=[as_command(*move) for move in plan], moves=plan)
        try:
            check_plan(plan)  # all of it, so a bad plan never starts
        except MoveRefused as error:
            return say(f"I can't do that. {error}")

        for method, amount in plan:
            if not self._move(method, amount, tell, may_move, cancelled):
                return say(CUT_SHORT)
        return say("Done.")

    def _move(self, method, amount, tell, may_move, cancelled):
        """Ask, then make one move. Returns True if the rover did all of it."""
        if cancelled():
            raise Cancelled()
        command = as_command(method, amount)
        tell("command", command, tool=method, inputs={"degrees" if method == "turn" else "cm": amount})

        allowed = may_move(command, in_words(method, amount))
        if cancelled():  # STOP was pressed while the move waited for an answer
            raise Cancelled()
        text, finished, tried = self._drive(method, amount, cancelled) if allowed else (NOT_APPROVED, False, False)
        tell("result", text, failed=not finished, tried=tried)

        if cancelled():
            raise Cancelled()
        if self.rover.status()["connection"] != "connected":
            raise PilotError("The rover is no longer connected, so the plan was ended.")
        return finished

    def _drive(self, method, amount, cancelled):
        """Make one move. Returns what happened, whether it did all of it, and whether it tried."""
        try:
            result = getattr(self.rover, method)(amount, still_wanted=lambda: not cancelled())
        except MoveRefused as error:  # such as something in the way
            return f"{error} Nothing moved.", False, False
        if result.danger:
            raise PilotError(f"{result.message}. Switch the hub off if it is still moving.")
        return f"{result.message}.", result.finished, True


def chat():
    """Type an instruction, and see the model's plan and what a simulated rover does with it."""
    from experiment.evaluate import WatchedRover  # a very fast simulator that remembers its moves
    from experiment.scoring import add_up, as_text
    try:
        model, about = load()
    except NoModel as error:
        raise SystemExit(str(error))
    print(f"{about['name']}: {about['parameters']:,} adjustable numbers. Press Enter on its own to finish.")
    while text := input("\nYou: ").strip():
        rover = WatchedRover()
        rover.connect()
        print(f"Model wrote: {model.write(text)}")
        reply = Pilot(rover).follow(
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
