"""
results.py: reads the CSV files in results/ and counts them up for the page.

Simulator and real-rover results live in separate folders, results/simulator/ and
results/real/, and are never added together. Nothing is filled in or guessed: if a
file is missing, unfinished or damaged, the page says so.
"""

import csv
from pathlib import Path

FOLDER = Path(__file__).parent / "results"
MODES = ("simulator", "real")
RESULTS = ("pass", "fail", "error")
DRIVERS = ("claude", "mini", "baseline")


def _count(lines):
    """How many passed, out of those that could be scored."""
    return {
        "passed": sum(line["result"] == "pass" for line in lines),
        "scored": sum(line["result"] != "error" for line in lines),
        "errors": sum(line["result"] == "error" for line in lines),
    }


def _by_driver(lines, drivers):
    return {driver: _count([line for line in lines if line["driver"] == driver]) for driver in drivers}


def read_run(path):
    """Read one CSV file. Raises ValueError if it does not make sense."""
    try:
        with open(path, newline="", encoding="utf-8") as file:
            lines = list(csv.DictReader(file))
        if not lines:
            raise ValueError("it is empty")
        if {line["mode"] for line in lines} != {path.parent.name}:
            raise ValueError("it is in the wrong folder")
        if any(line["result"] not in RESULTS or line["driver"] not in DRIVERS for line in lines):
            raise ValueError("it has an unknown result or driver")

        drivers = [driver for driver in DRIVERS if any(line["driver"] == driver for line in lines)]
        groups, instructions = {}, {}
        for line in lines:
            groups.setdefault(line["group"], []).append(line)
            entry = instructions.setdefault(int(line["id"]), {
                "id": int(line["id"]), "group": line["group"], "say": line["say"],
                "expected": line["expected"], "tries": [],
            })
            entry["tries"].append({
                key: line[key] for key in ("driver", "try", "result", "reason", "did", "tool_calls", "reply")
            })
        return {
            "file": path.name,
            "started": lines[0]["started"],
            "set": lines[0].get("set") or "main",  # the first file was saved before there were two sets
            "models": {line["driver"]: line["model"] for line in lines if line["model"]},
            "effort": next((line["effort"] for line in lines if line["effort"]), None),
            "planned": int(lines[0]["planned"]),
            "done": len(lines),
            "tokens": {
                "input": sum(int(line["input_tokens"]) for line in lines),
                "output": sum(int(line["output_tokens"]) for line in lines),
            },
            "totals": _by_driver(lines, drivers),
            "groups": {name: _by_driver(some, drivers) for name, some in groups.items()},
            "instructions": [instructions[number] for number in sorted(instructions)],
        }
    except (KeyError, TypeError, UnicodeDecodeError, csv.Error) as error:
        raise ValueError(f"it is damaged ({error!r})") from error


def all_runs(folder=FOLDER):
    """Every saved evaluation, newest first, with the two kinds of rover kept apart."""
    answer = {}
    for mode in MODES:
        runs, unreadable = [], []
        for path in sorted((folder / mode).glob("*.csv"), reverse=True):
            try:
                runs.append(read_run(path))
            except (OSError, ValueError) as error:
                unreadable.append({"file": path.name, "reason": str(error)})
        answer[mode] = {"runs": runs, "unreadable": unreadable}
    return answer
