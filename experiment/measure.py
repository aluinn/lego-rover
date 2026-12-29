"""
measure.py: the experiment on the real rover. You measure, and ordinary code scores.

evaluate.py runs the experiment by itself in the simulator. A real rover cannot
measure where it went, so here you do. For each try:

  1. you put the rover on its start mark and press Go
  2. the model writes its plan, and the rover makes one move, then waits
  3. you type how far it really went, and it goes on to the next move
  4. you check the list and save it. Only then do you see the score, so that
     knowing the score cannot change what you measure

Every try is one line of a CSV file in results/real/. Nothing is left out quietly:
if you do not count a try, it is still saved, marked "void", with your reason.

In the simulator the same screen works as practice, and nothing is saved.
"""

import csv
import math
import threading
from datetime import datetime

from experiment.results import FOLDER, read_run
from experiment.scoring import BY_HAND, EXTRA_FILE, INSTRUCTIONS_FILE, add_up, as_text, load_instructions, score

FILES = {"main": INSTRUCTIONS_FILE, "extra": EXTRA_FILE}
MOST_REPEATS = 5
BIGGEST = {"cm": 200, "°": 720}  # anything above this is a typing mistake

COLUMNS = [
    # These are the same as in evaluate.py.
    "started", "mode", "set", "driver", "model", "planned", "id", "group", "say", "expected", "try",
    "result",         # "pass", "fail", or "void" if you did not count it
    "reason",
    "did",            # what you measured, with moves in the same direction added up
    "tool_calls",     # what the model planned
    "reply",
    # These are only for the real rover.
    "plan_right",     # "yes" if the model planned the right journey, however well the rover drove it
    "asked",          # each move the rover tried, in order
    "measured",       # what you measured for each of those moves
    "saved",          # when you saved this try
    "battery", "speed", "cm_per_wheel_turn", "degrees_per_wheel_turn",
]

OPPOSITE = {"forward": "backward", "backward": "forward", "right": "left", "left": "right"}


class MeasureError(Exception):
    """That cannot be done now, or the answer cannot be used. The message says why."""


def as_way(method, amount):
    """Turn a Rover call into a direction and a size: ("turn", -90) is ("left", 90)."""
    if method == "turn":
        return ("right" if amount > 0 else "left"), abs(amount)
    return method, amount


def unit_of(way):
    return "cm" if way in ("forward", "backward") else "°"


class Measuring:
    """
    One sitting at the scoring screen. step says which part is showing:

    setup -> ready -> driving <-> measure -> check or stopped -> scored -> ready ...
    and finished at the end.
    """

    def __init__(self, model, folder=FOLDER / "real", conditions=dict):
        self.model = model            # the model's name
        self.folder = folder          # where to save, or None to practise
        self.conditions = conditions  # called for each try, for the last four columns
        self.step = "setup"
        self.which = "main"
        self.repeats = 0
        self.started = None
        self.path = None
        self.instructions = []
        self.lines = []               # every try saved so far
        self.instruction = None       # the one being tried
        self.unfinished = self._find_unfinished()
        self._skipped = set()
        self._answered = threading.Event()
        self._clear()

    def _clear(self):
        self.plan = []                # what the model planned
        self.calls = []               # the same, written as Python
        self.moves = []               # each move tried: what was asked, and what you measured
        self.reply = ""
        self.problem = None           # why the try ended early, if it did

    def _must_be(self, *steps):
        if self.step not in steps:
            raise MeasureError("That button is for a different step.")

    # ---- starting, or carrying on -------------------------------------------

    def _find_unfinished(self):
        """Runs that were stopped early and used this same model, newest first."""
        found = []
        for path in sorted(self.folder.glob("*.csv"), reverse=True) if self.folder else []:
            try:
                run = read_run(path)
            except (OSError, ValueError):
                continue  # the results page reports damaged files
            if run["done"] < run["planned"] and run["models"].get("mini") == self.model:
                found.append({key: run[key] for key in ("file", "started", "set", "done", "planned")})
        return found

    def begin(self, which, repeats):
        """Start a new run."""
        self._must_be("setup")
        if which not in FILES:
            raise MeasureError("Choose the main or the extra instructions.")
        if type(repeats) is not int or not 1 <= repeats <= MOST_REPEATS:
            raise MeasureError(f"Choose from 1 to {MOST_REPEATS} tries of each.")
        now = datetime.now().astimezone()
        self.which, self.repeats = which, repeats
        self.started = now.isoformat(timespec="seconds")
        self.instructions = load_instructions(FILES[which])
        if self.folder:
            self.path = self.folder / f"{now:%Y-%m-%d-%H%M%S}.csv"
        self.next()

    def carry_on(self, file):
        """Go on with a run that was stopped early. New tries go in the same file."""
        self._must_be("setup")
        run = next((run for run in self.unfinished if run["file"] == file), None)
        if run is None:
            raise MeasureError("That run cannot be continued.")
        self.path = self.folder / run["file"]
        with open(self.path, newline="", encoding="utf-8-sig") as table:
            self.lines = list(csv.DictReader(table))
        self.which, self.started = run["set"], run["started"]
        self.instructions = load_instructions(FILES[self.which])
        self.repeats = run["planned"] // len(self.instructions)
        self.next()

    # ---- which instruction is next ------------------------------------------

    def _tries(self, instruction):
        """How many tries of this instruction have counted so far."""
        return sum(line["id"] == str(instruction["id"]) and line["result"] != "void" for line in self.lines)

    @property
    def done(self):
        return sum(line["result"] != "void" for line in self.lines)

    @property
    def planned(self):
        return len(self.instructions) * self.repeats

    def next(self):
        """Move on. Everything is tried once before anything is tried twice."""
        self._must_be("setup", "scored", "ready")
        self._clear()
        left = [one for one in self.instructions if self._tries(one) < self.repeats]
        if left and all(one["id"] in self._skipped for one in left):
            self._skipped.clear()  # only skipped ones are left, so offer them again
        left = [one for one in left if one["id"] not in self._skipped]
        self.instruction = min(left, key=self._tries, default=None)  # min keeps the order
        self.step = "ready" if self.instruction else "finished"

    def skip(self):
        """Leave this instruction for later."""
        self._must_be("ready")
        self._skipped.add(self.instruction["id"])
        self.next()

    # ---- one try -------------------------------------------------------------

    def go(self):
        """The try is about to start. app.py drives it, and calls hear() and ended()."""
        self._must_be("ready")
        self._clear()
        self.step = "driving"

    def hear(self, kind, text, details, cancelled):
        """
        Hears everything the pilot reports, on the pilot's own thread. After each
        move it waits here for your measurement, so the next move cannot begin.
        """
        if kind == "plan":
            self.plan, self.calls = [as_way(*move) for move in details["moves"]], details["calls"]
        elif kind == "command":
            (amount,) = details["inputs"].values()
            self.moves.append({"asked": as_way(details["tool"], amount), "measured": None})
        elif kind == "model":
            self.reply = text
        elif kind == "result":
            if details["failed"]:
                self.problem = text
            if not details["tried"]:
                self.moves.pop()  # it was refused, so there is nothing to measure
            elif not cancelled():
                self._answered.clear()
                self.step = "measure"
                while not self._answered.wait(0.05) and not cancelled():
                    pass

    def measured(self, saw, amount=None):
        """What you measured for the move that has just finished."""
        self._must_be("measure")
        move = self.moves[-1]
        way = move["asked"][0]
        if saw == "still":
            saw, amount = way, 0
        elif saw not in (way, OPPOSITE[way]):
            raise MeasureError("Say which way it went.")
        else:
            biggest = BIGGEST[unit_of(way)]
            is_number = isinstance(amount, (int, float)) and not isinstance(amount, bool)
            if not is_number or not math.isfinite(amount) or not 0 < amount <= biggest:
                raise MeasureError(f"Type what you measured first, as a number up to {biggest}.")
        move["measured"] = (saw, amount)
        self.step = "driving"
        self._answered.set()

    def ended(self, problem=None):
        """The try is over. problem says why, if it ended early."""
        self.problem = problem or self.problem
        self.step = "stopped" if self.problem else "check"

    # ---- scoring and saving ---------------------------------------------------

    def _judge(self):
        """Returns "pass" or "fail", and the reason. A pass needs the right plan and a close enough drive."""
        asked = [move["asked"] for move in self.moves]
        plan_right, reason = score(self.instruction, asked, self.reply)
        if not plan_right:
            return "fail", reason
        measured = [move["measured"] for move in self.moves]
        if not score(self.instruction, measured, self.reply, BY_HAND)[0]:
            return "fail", "The plan was right, but the rover did not drive it closely enough"
        return "pass", reason

    def _plan_was_right(self):
        # If the try ended early, judge the whole plan and not just the part that was driven.
        moves = self.plan if self.problem else [move["asked"] for move in self.moves]
        return score(self.instruction, moves, self.reply)[0]

    def save(self):
        """Score this try and save it."""
        self._must_be("check")
        self._write(*self._judge())

    def count_as_fail(self):
        """The try ended early because the rover was going wrong."""
        self._must_be("stopped")
        self._write("fail", f"Ended early. {self.problem}")

    def do_not_count(self, reason):
        """Save this try as "void". The same instruction comes round again."""
        self._must_be("check", "stopped")
        reason = reason.strip() if isinstance(reason, str) else ""
        if not 3 <= len(reason) <= 200:
            raise MeasureError("Say why in a few words. It is saved with your results.")
        self._write("void", reason)

    def _write(self, result, reason):
        measured = [move["measured"] for move in self.moves if move["measured"]]
        line = {
            "started": self.started, "mode": "real", "set": self.which, "driver": "mini",
            "model": self.model, "planned": self.planned,
            **{key: self.instruction[key] for key in ("id", "group", "say", "expected")},
            "try": self._tries(self.instruction) + 1, "result": result, "reason": reason,
            "did": as_text(add_up(measured)), "tool_calls": "; ".join(self.calls), "reply": self.reply,
            "plan_right": "yes" if self._plan_was_right() else "no",
            "asked": as_text(move["asked"] for move in self.moves),
            "measured": ", ".join(as_text([move["measured"]]) if move["measured"] else "not measured"
                                  for move in self.moves),
            "saved": datetime.now().astimezone().isoformat(timespec="seconds"),
            **self.conditions(),
        }
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                is_new = not self.path.exists()
                with open(self.path, "a", newline="", encoding="utf-8-sig") as file:  # "sig" helps Excel
                    table = csv.DictWriter(file, COLUMNS)
                    if is_new:
                        table.writeheader()
                    table.writerow(line)
            except OSError as error:
                raise MeasureError(f"It could not be saved, so press the button again. {error}") from error
        self.lines.append({key: "" if value is None else str(value) for key, value in line.items()})
        self.step = "scored"

    def close(self):
        """The screen is closing. A try that has begun but not been saved is kept as void."""
        if self.step in ("driving", "measure", "check", "stopped"):
            try:
                self._write("void", "The scoring screen was closed before this try was saved")
            except MeasureError:
                pass  # the disk is full, and the log in logs/ still has it

    # ---- what the page shows ----------------------------------------------------

    def status(self):
        last = self.lines[-1] if self.step == "scored" else None
        return {
            "step": self.step,
            "practice": self.folder is None,
            "unfinished": self.unfinished if self.step == "setup" else [],
            "done": self.done, "planned": self.planned,
            "instruction": {key: self.instruction[key] for key in ("id", "say")} if self.instruction else None,
            "try": self._tries(self.instruction) + 1 if self.instruction else None,
            "moves": [{"asked": as_text([move["asked"]]), "unit": unit_of(move["asked"][0]), "way": move["asked"][0],
                       "measured": as_text([move["measured"]]) if move["measured"] else None} for move in self.moves],
            "reply": self.reply,
            "problem": self.problem,
            "scored": {key: last[key] for key in ("result", "reason", "plan_right")} if last else None,
        }
