"""
evaluate.py: the experiment. How well does the language model follow instructions?

Run it from the lego-rover folder:

    python evaluate.py                    the model and the baseline, 3 times each
    python evaluate.py --repeats 5        5 times each
    python evaluate.py --only 6 10        only instructions 6 and 10
    python evaluate.py --baseline-only    no language model, so no key and no cost

It gives the 20 instructions in instructions.json to the language model and to a
simple keyword matcher (baseline.py). It only ever drives the simulator, never the
real rover. scoring.py marks each try, and every try is saved, good or bad, as one
line of a CSV file in results/simulator/.
"""

import argparse
import csv
import sys
import time
from datetime import datetime

import anthropic

import baseline
import config
from help_text import model_problem
from pilot import EFFORT, NoKey, Pilot, PilotError, make_client
from results import FOLDER, read_run
from scoring import add_up, as_text, load_instructions, score
from sim import SimRover

COLUMNS = [
    "started",        # when this evaluation began, the same on every line
    "mode",           # always "simulator" here
    "driver",         # "model" or "baseline"
    "model",          # which Claude model, or empty for the baseline
    "effort",         # how hard the model was asked to think
    "planned",        # how many lines the file has if nothing stopped it early
    "id", "group", "say", "expected",   # from instructions.json
    "try",            # 1 for the first time, 2 for the second, and so on
    "result",         # "pass", "fail", or "error" if Claude could not be reached
    "reason",
    "did",            # what the rover really did
    "tool_calls",     # what the model asked for, in order
    "reply",          # the model's last words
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


def one_try(instruction, driver, client, model):
    """Give one instruction to one driver, on a fresh rover. Returns part of a CSV line."""
    rover = WatchedRover()
    rover.connect()
    tool_calls, reply, problem, error = [], "", None, None
    tokens = {"input": 0, "output": 0}
    began = time.monotonic()

    if driver == "baseline":
        reply = baseline.follow(instruction["say"], rover)
    else:
        def tell(kind, text, **_):
            if kind == "command":
                tool_calls.append(text)

        pilot = Pilot(rover)  # a new one each time, so it remembers nothing
        try:
            reply = pilot.follow(
                instruction["say"], client, model, tell,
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


def evaluate(instructions, drivers, repeats, folder, client=None, model="", say=print):
    """Run everything and save each try as soon as it is done. Returns the CSV file's path."""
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
                    line, error = one_try(instruction, driver, client, model)
                    table.writerow({
                        "started": now.isoformat(timespec="seconds"), "mode": "simulator",
                        "driver": driver, "planned": planned, "try": number,
                        "model": model if driver == "model" else "",
                        "effort": EFFORT if driver == "model" else "",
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
        print(f"\nThe model used {run['tokens']['input']:,} input and {run['tokens']['output']:,} output tokens.")


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Test how well instructions are followed, in the simulator.")
    parser.add_argument("--repeats", type=int, default=3, help="how many times to try each instruction (default 3)")
    parser.add_argument("--only", type=int, nargs="+", metavar="ID", help="only these instructions")
    parser.add_argument("--baseline-only", action="store_true", help="skip the language model: no key, no cost")
    parser.add_argument("--yes", action="store_true", help="do not ask before using the language model")
    options = parser.parse_args(arguments)

    instructions = load_instructions()
    if options.only:
        unknown = set(options.only) - {each["id"] for each in instructions}
        if unknown:
            parser.error(f"there is no instruction {min(unknown)}")
        instructions = [each for each in instructions if each["id"] in options.only]
    if not 1 <= options.repeats <= 20:
        parser.error("--repeats must be from 1 to 20")

    drivers, client, model = ["baseline"], None, ""
    if not options.baseline_only:
        try:
            client = make_client()
        except NoKey as error:
            sys.exit(f"{error} See \"Add your API key\" in README.md.\n"
                     "Or try it without one: python evaluate.py --baseline-only")
        drivers.append("model")
        model = config.load()["model"]
        if not options.yes:
            tries = len(instructions) * options.repeats
            print(f"This gives {model} {tries} instructions to follow in the simulator.\n"
                  "Each one takes a few requests to Claude, charged to your Anthropic account.")
            if input("Carry on? Type y for yes: ").strip().lower() not in ("y", "yes"):
                sys.exit("Nothing was run.")

    folder = FOLDER / "simulator"
    before = set(folder.glob("*.csv"))
    ending = None
    try:
        evaluate(instructions, drivers, options.repeats, folder, client, model)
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
