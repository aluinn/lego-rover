"""
results.py: reads the CSV files in results/ and counts them up.

Simulator and real-rover results live in separate folders, results/simulator/ and
results/real/, and are never added together. Nothing is filled in or guessed: if a
file is missing, unfinished or damaged, the page says so.
"""

import csv
from pathlib import Path

FOLDER = Path(__file__).parent.parent / "results"  # in the main folder
MODES = ("simulator", "real")
RESULTS = ("pass", "fail", "void")  # void: a real try that you chose not to count, and why
DRIVERS = ("mini", "baseline")


def _count(lines):
    """How many tries passed, and how many there were."""
    return {"passed": sum(line["result"] == "pass" for line in lines), "scored": len(lines)}


def _by_driver(lines, drivers):
    return {driver: _count([line for line in lines if line["driver"] == driver]) for driver in drivers}


def read_run(path):
    """Read one CSV file. Raises ValueError if it does not make sense."""
    try:
        with open(path, newline="", encoding="utf-8-sig") as file:  # copes with files saved by Excel
            lines = list(csv.DictReader(file))
        if not lines:
            raise ValueError("it is empty")
        if {line["mode"] for line in lines} != {path.parent.name}:
            raise ValueError("it is in the wrong folder")
        if any(line["result"] not in RESULTS or line["driver"] not in DRIVERS for line in lines):
            raise ValueError("it has an unknown result or driver")

        counted = [line for line in lines if line["result"] != "void"]
        drivers = [driver for driver in DRIVERS if any(line["driver"] == driver for line in lines)]
        groups, instructions = {}, {}
        for line in counted:
            groups.setdefault(line["group"], []).append(line)
        for line in lines:
            entry = instructions.setdefault(int(line["id"]), {
                "id": int(line["id"]), "group": line["group"], "say": line["say"],
                "expected": line["expected"], "tries": [],
            })
            entry["tries"].append({
                **{key: line[key] for key in ("driver", "try", "result", "reason", "did", "tool_calls", "reply")},
                # Only real-rover files have these.
                **{key: line.get(key) for key in ("plan_right", "asked", "measured")},
            })
        return {
            "file": path.name,
            "started": lines[0]["started"],
            "set": lines[0].get("set") or "main",  # the first file was saved before there were two sets
            "models": {line["driver"]: line["model"] for line in lines if line["model"]},
            "planned": int(lines[0]["planned"]),
            "done": len(counted),
            "void": len(lines) - len(counted),
            "plans_right": sum(line.get("plan_right") == "yes" for line in counted),
            "totals": _by_driver(counted, drivers),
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
