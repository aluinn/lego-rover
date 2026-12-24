"""
evaluate.py: the experiment. How well can each driver follow instructions?

Run it from the lego-rover folder:

    python evaluate.py                our mini model and the baseline: free, no key
    python evaluate.py --claude       Claude as well, charged to your Anthropic account
    python evaluate.py --extra        the 40 extra instructions instead of the main 20
    python evaluate.py --repeats 5    try each one 5 times (3 if you do not say)
    python evaluate.py --only 6 10    only instructions 6 and 10

There are three drivers. Claude is a very large language model. The mini model is
our own tiny one (mini_model.py). The baseline is a simple keyword matcher
(baseline.py). They only ever drive the simulator, never the real rover. scoring.py
marks each try, and every try is saved, good or bad, as one line of a CSV file in
results/simulator/.
"""

import argparse
import csv
import sys
import time
from datetime import datetime

import anthropic

import baseline
import config
import mini_pilot
from help_text import model_problem
from mini_pilot import MiniPilot
from pilot import EFFORT, NoKey, Pilot, PilotError, make_client
from results import FOLDER, read_run
from scoring import EXTRA_FILE, INSTRUCTIONS_FILE, add_up, as_text, load_instructions, score
from sim import SimRover

COLUMNS = [
    "started",        # when this evaluation began, the same on every line
    "mode",           # always "simulator" here
    "set",            # "main" for instructions.json, "extra" for instructions_extra.json
    "driver",         # "claude", "mini" or "baseline"
    "model",          # which model, or empty for the baseline
    "effort",         # how hard Claude was asked to think
    "planned",        # how many lines the file has if nothing stopped it early
    "id", "group", "say", "expected",   # from the instructions
    "try",            # 1 for the first time, 2 for the second, and so on
    "result",         # "pass", "fail", or "error" if Claude could not be reached
    "reason",
    "did",            # what the rover really did
    "tool_calls",     # what the model asked for, in order. Some may have been refused
    "reply",          # the driver's last words
    "seconds", "input_tokens", "output_tokens",
]

# With these errors every later try would fail as well, so give up at once.
HOPELESS = (
    anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.PaymentRequiredError,
    anthropic.NotFoundError, anthropic.BadRequestError,
)
MOST_ERRORS_IN_A_ROW = 3


class GiveUp(Exception):
    """There is no point carrying on. The message says why."""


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


def one_try(instruction, driver, models):
    """Give one instruction to one driver, on a fresh rover. Returns part of a CSV line."""
    rover = WatchedRover()
    rover.connect()
    tool_calls, reply, problem, error = [], "", None, None
    tokens = {"input": 0, "output": 0}
    began = time.monotonic()

    if driver == "baseline":
        reply = baseline.follow(instruction["say"], rover)
    else:
        name, client = models[driver]

        def tell(kind, text, **details):
            if kind == "plan":  # the mini model asks for everything at once
                tool_calls.extend(details["calls"])
            elif kind == "command" and driver == "claude":
                tool_calls.append(text)

        # A new pilot each time, so it remembers nothing.
        pilot = MiniPilot(rover) if driver == "mini" else Pilot(rover)
        try:
            reply = pilot.follow(
                instruction["say"], client, name, tell,
                may_move=lambda command, words: True, cancelled=lambda: False,
            )
        except PilotError as failure:
            problem = str(failure)  # the model's own fault, so it counts as a fail
        except anthropic.APIError as failure:
            error = failure         # not the model's fault, so it is not scored
        tokens = pilot.tokens

    if error:
        result, reason = "error", model_problem(error)
    elif problem:
        result, reason = "fail", problem
    else:
        passed, reason = score(instruction, rover.did, reply)
        result = "pass" if passed else "fail"
    return {
        "result": result, "reason": reason, "did": as_text(add_up(rover.did)),
        "tool_calls": "; ".join(tool_calls), "reply": reply,
        "seconds": round(time.monotonic() - began, 2),
        "input_tokens": tokens["input"], "output_tokens": tokens["output"],
    }, error


def evaluate(instructions, drivers, repeats, folder, models=None, which="main", say=print):
    """
    Run everything and save each try as soon as it is done. Returns the CSV file's path.

    models has a name and something to call for each driver that needs one:
        {"claude": ("claude-sonnet-5-6", client), "mini": ("mini-0.8m", model)}
    """
    models = models or {}
    now = datetime.now().astimezone()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{now:%Y-%m-%d-%H%M%S}.csv"
    planned = len(instructions) * len(drivers) * repeats
    errors_in_a_row = 0

    # "x" refuses to write over a file that is already there.
    with open(path, "x", newline="", encoding="utf-8") as file:
        table = csv.DictWriter(file, COLUMNS)
        table.writeheader()
        for number in range(1, repeats + 1):
            for driver in drivers:
                say(f"\n{driver}, try {number} of {repeats}")
                for instruction in instructions:
                    line, error = one_try(instruction, driver, models)
                    table.writerow({
                        "started": now.isoformat(timespec="seconds"), "mode": "simulator",
                        "set": which, "driver": driver, "planned": planned, "try": number,
                        "model": models[driver][0] if driver in models else "",
                        "effort": EFFORT if driver == "claude" else "",
                        **{key: instruction[key] for key in ("id", "group", "say", "expected")},
                        **line,
                    })
                    file.flush()  # so nothing is lost if you press Ctrl+C
                    say(f"  {line['result']:5}  {instruction['id']:2}. {instruction['say']}"
                        + ("" if line["result"] == "pass" else f"   [{line['reason']}]"))

                    errors_in_a_row = errors_in_a_row + 1 if error else 0
                    if isinstance(error, HOPELESS) or errors_in_a_row == MOST_ERRORS_IN_A_ROW:
                        raise GiveUp(line["reason"])
    return path


def print_summary(path):
    run = read_run(path)
    print(f"\n{'':12}" + "".join(f"{driver:>12}" for driver in run["totals"]))
    for name, scores in [*run["groups"].items(), ("all", run["totals"])]:
        print(f"{name:12}" + "".join(f"{one['passed']:>7} / {one['scored']:<2}" for one in scores.values()))
    errors = sum(one["errors"] for one in run["totals"].values())
    if errors:
        print(f"\n{errors} tries could not reach Claude. They are saved but not scored.")
    if run["tokens"]["input"]:
        print(f"\nClaude used {run['tokens']['input']:,} input and {run['tokens']['output']:,} output tokens.")


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Test how well instructions are followed, in the simulator.")
    parser.add_argument("--claude", action="store_true", help="test Claude as well (needs an API key and costs money)")
    parser.add_argument("--extra", action="store_true", help="use the 40 extra instructions instead of the main 20")
    parser.add_argument("--repeats", type=int, default=3, help="how many times to try each instruction (default 3)")
    parser.add_argument("--only", type=int, nargs="+", metavar="ID", help="only these instructions")
    parser.add_argument("--yes", action="store_true", help="do not ask before using Claude")
    options = parser.parse_args(arguments)

    instructions = load_instructions(EXTRA_FILE if options.extra else INSTRUCTIONS_FILE)
    if options.only:
        unknown = set(options.only) - {each["id"] for each in instructions}
        if unknown:
            parser.error(f"there is no instruction {min(unknown)}")
        instructions = [each for each in instructions if each["id"] in options.only]
    if not 1 <= options.repeats <= 20:
        parser.error("--repeats must be from 1 to 20")

    models = {}
    try:
        mini, about = mini_pilot.load()
        models["mini"] = (about["name"], mini)
    except mini_pilot.NoMiniModel as error:
        print(f"Leaving out the mini model. {error}")
    if options.claude:
        try:
            models["claude"] = (config.load()["model"], make_client())
        except NoKey as error:
            sys.exit(f"{error} See \"Add your API key\" in README.md.\nOr leave out --claude, which is free.")
        if not options.yes:
            print(f"This gives {models['claude'][0]} {len(instructions) * options.repeats} instructions to follow "
                  "in the simulator.\nEach one takes a few requests to Claude, charged to your Anthropic account.")
            if input("Carry on? Type y for yes: ").strip().lower() not in ("y", "yes"):
                sys.exit("Nothing was run.")
    drivers = ["baseline", *models]

    folder = FOLDER / "simulator"
    before = set(folder.glob("*.csv"))
    ending = None
    try:
        evaluate(instructions, drivers, options.repeats, folder, models, "extra" if options.extra else "main")
    except KeyboardInterrupt:
        ending = "Stopped early, because you pressed Ctrl+C."
    except GiveUp as error:
        ending = f"Stopped early. {error}"
    for path in set(folder.glob("*.csv")) - before:
        print_summary(path)
        print(f"\nSaved in {path}")
    if ending:
        sys.exit(f"{ending} Everything up to there is saved.")
    print("To see it on the page: python app.py, then press Results.")


if __name__ == "__main__":
    main()
