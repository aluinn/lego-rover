"""
evaluate.py: the experiment. How well can each driver follow instructions?

Run it from the lego-rover folder:

    python -m experiment.evaluate                our mini model and the baseline, on the main 20
    python -m experiment.evaluate --extra        the 40 extra instructions instead of the main 20
    python -m experiment.evaluate --repeats 5    try each one 5 times (3 if you do not say)
    python -m experiment.evaluate --only 6 10    only instructions 6 and 10

There are two drivers. The mini model is our own tiny language model (mini_model.py).
The baseline is a simple keyword matcher (baseline.py). They only ever drive the
simulator, never the real rover. scoring.py marks each try, and every try is saved,
good or bad, as one line of a CSV file in results/simulator/.
"""

import argparse
import csv
import sys
import time
from datetime import datetime

from experiment import baseline
from model import pilot
from model.pilot import Pilot, PilotError
from experiment.results import FOLDER, read_run
from experiment.scoring import EXTRA_FILE, INSTRUCTIONS_FILE, add_up, as_text, load_instructions, score
from driving.sim import SimRover

COLUMNS = [
    "started",        # when this evaluation began, the same on every line
    "mode",           # always "simulator" here
    "set",            # "main" for instructions.json, "extra" for instructions_extra.json
    "driver",         # "mini" or "baseline"
    "model",          # which model, or empty for the baseline
    "planned",        # how many lines the file has if nothing stopped it early
    "id", "group", "say", "expected",   # from the instructions
    "try",            # 1 for the first time, 2 for the second, and so on
    "result",         # "pass" or "fail"
    "reason",
    "did",            # what the rover really did
    "tool_calls",     # what the model planned, in order. Some may have been refused
    "reply",          # the driver's last words
    "seconds",
]


class WatchedRover(SimRover):
    """A very fast simulator that writes down every move it really makes."""

    def __init__(self):
        super().__init__(cm_per_second=5000, degrees_per_second=20000)
        self.did = []

    def _run(self, kind, amount, *more, **named):
        result = super()._run(kind, amount, *more, **named)
        ways = ("forward", "backward") if kind == "drive" else ("right", "left")
        self.did.append((ways[0] if amount > 0 else ways[1], abs(result.moved)))
        return result


def one_try(instruction, driver, mini=None):
    """Give one instruction to one driver, on a fresh rover. Returns part of a CSV line."""
    rover = WatchedRover()
    rover.connect()
    tool_calls, reply, problem = [], "", None
    began = time.monotonic()

    if driver == "baseline":
        reply = baseline.follow(instruction["say"], rover)
    else:
        name, model = mini

        def tell(kind, text, **details):
            if kind == "plan":
                tool_calls.extend(details["calls"])

        try:
            reply = Pilot(rover).follow(
                instruction["say"], model, name, tell,
                may_move=lambda command, words: True, cancelled=lambda: False,
            )
        except PilotError as failure:
            problem = str(failure)

    if problem:
        result, reason = "fail", problem
    else:
        passed, reason = score(instruction, rover.did, reply)
        result = "pass" if passed else "fail"
    return {
        "result": result, "reason": reason, "did": as_text(add_up(rover.did)),
        "tool_calls": "; ".join(tool_calls), "reply": reply,
        "seconds": round(time.monotonic() - began, 2),
    }


def evaluate(instructions, drivers, repeats, folder, mini=None, which="main", say=print):
    """
    Run everything and save each try as soon as it is done. Returns the CSV file's path.

    drivers is a list of "baseline" and "mini". For "mini", also give mini: the
    model's name and the model itself, such as ("mini-0.8m", model).
    """
    now = datetime.now().astimezone()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{now:%Y-%m-%d-%H%M%S}.csv"
    planned = len(instructions) * len(drivers) * repeats

    # "x" refuses to write over a file that is already there.
    with open(path, "x", newline="", encoding="utf-8") as file:
        table = csv.DictWriter(file, COLUMNS)
        table.writeheader()
        for number in range(1, repeats + 1):
            for driver in drivers:
                say(f"\n{driver}, try {number} of {repeats}")
                for instruction in instructions:
                    line = one_try(instruction, driver, mini)
                    table.writerow({
                        "started": now.isoformat(timespec="seconds"), "mode": "simulator",
                        "set": which, "driver": driver, "planned": planned, "try": number,
                        "model": mini[0] if driver == "mini" else "",
                        **{key: instruction[key] for key in ("id", "group", "say", "expected")},
                        **line,
                    })
                    file.flush()  # so nothing is lost if you press Ctrl+C
                    say(f"  {line['result']:5}  {instruction['id']:2}. {instruction['say']}"
                        + ("" if line["result"] == "pass" else f"   [{line['reason']}]"))
    return path


def print_summary(path):
    run = read_run(path)
    print(f"\n{'':12}" + "".join(f"{driver:>12}" for driver in run["totals"]))
    for name, scores in [*run["groups"].items(), ("all", run["totals"])]:
        print(f"{name:12}" + "".join(f"{one['passed']:>7} / {one['scored']:<2}" for one in scores.values()))


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Test how well instructions are followed, in the simulator.")
    parser.add_argument("--extra", action="store_true", help="use the 40 extra instructions instead of the main 20")
    parser.add_argument("--repeats", type=int, default=3, help="how many times to try each instruction (default 3)")
    parser.add_argument("--only", type=int, nargs="+", metavar="ID", help="only these instructions")
    options = parser.parse_args(arguments)

    instructions = load_instructions(EXTRA_FILE if options.extra else INSTRUCTIONS_FILE)
    if options.only:
        unknown = set(options.only) - {each["id"] for each in instructions}
        if unknown:
            parser.error(f"there is no instruction {min(unknown)}")
        instructions = [each for each in instructions if each["id"] in options.only]
    if not 1 <= options.repeats <= 20:
        parser.error("--repeats must be from 1 to 20")

    drivers, mini = ["baseline"], None
    try:
        model, about = pilot.load()
        drivers.append("mini")
        mini = (about["name"], model)
    except pilot.NoModel as error:
        print(f"Leaving out the mini model. {error}")

    folder = FOLDER / "simulator"
    before = set(folder.glob("*.csv"))
    ending = None
    try:
        evaluate(instructions, drivers, options.repeats, folder, mini, "extra" if options.extra else "main")
    except KeyboardInterrupt:
        ending = "Stopped early, because you pressed Ctrl+C."
    for path in set(folder.glob("*.csv")) - before:
        print_summary(path)
        print(f"\nSaved in {path}")
    if ending:
        sys.exit(f"{ending} Everything up to there is saved.")
    print("To see it on the page: python app.py, then press Results.")


if __name__ == "__main__":
    main()
