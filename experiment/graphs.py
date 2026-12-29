"""
graphs.py: turns saved results into graphs for a research paper.

Every graph has a caption, a picture and its numbers. The pictures are 16 cm wide,
which fits a page in Word, on white and sharp enough to print. The real rover's
bars are striped, so they can be told apart in a black and white copy.

Nothing is estimated here. If something has not been measured, it has no graph.
"""

import csv
import io
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from experiment.scoring import from_text

TRAINING_FILE = Path(__file__).parent.parent / "model" / "mini_model.csv"  # written by mini_train.py
MOST_RUNS = 10  # more would not fit on one graph

PLACES = {"simulator": "in the simulator", "real": "on the real rover"}
SETS = {"main": "main", "extra": "extra"}

# Colour, and whether it is striped. The same thing always looks the same.
LOOKS = {
    "Mini model, simulator": ("#257de0", False),
    "Mini model, real rover": ("#f47230", True),
    "Keyword baseline": ("#a9afb9", False),
}
INK, SOFT, GRID = "#191919", "#666666", "#e3e3e3"


@dataclass
class Graph:
    name: str        # used in file names, such as "score-by-type"
    title: str
    caption: str     # ready to paste under the graph in a paper
    columns: list    # the headings of its table of numbers
    rows: list
    draw: callable = field(repr=False)  # draws it on an empty matplotlib figure


def series_name(driver, mode):
    if driver == "baseline":
        return "Keyword baseline"
    return "Mini model, real rover" if mode == "real" else "Mini model, simulator"


def percent(score):
    return round(100 * score["passed"] / score["scored"], 1)


def in_words(score):
    return f"{percent(score):.0f}% ({score['passed']} of {score['scored']} tries)"


def day(run, style="%-d %b %Y"):
    return datetime.fromisoformat(run["started"]).strftime(style)


def tries_of_each(run):
    """How many times each instruction was tried, as words."""
    counts = {sum(one["driver"] == driver and one["result"] != "void" for one in entry["tries"])
              for entry in run["instructions"] for driver in run["totals"]}
    low, high = min(counts), max(counts)
    if low == high:
        return "tried once" if low == 1 else f"tried {low} times"
    return f"tried {low} to {high} times"


# ---- working out each graph ------------------------------------------------------------

def score_by_type(run, mode):
    kinds = [*run["groups"].items(), ("all", run["totals"])]
    names = {driver: series_name(driver, mode) for driver in run["totals"]}
    rows = [[kind.capitalize(), names[driver], score["passed"], score["scored"], percent(score)]
            for kind, scores in kinds for driver, score in scores.items() if score["scored"]]
    # Worth saying in a paper: the model never varies, so extra tries are not extra evidence.
    same = " The model always gives the same answer to the same words, so its repeated tries always match." if (
        mode == "simulator" and "mini" in run["totals"] and run["planned"] > len(run["instructions"]) * len(run["totals"])) else ""
    totals = [f"{'the ' if driver == 'baseline' else 'our '}{'keyword baseline' if driver == 'baseline' else 'mini model'} "
              f"passed {in_words(score)}" for driver, score in run["totals"].items()]
    return Graph(
        "score-by-type", "Score by type of instruction",
        f"Tries passed {PLACES[mode]}, by type of instruction. The {len(run['instructions'])} {SETS[run['set']]} "
        f"instructions were each {tries_of_each(run)}. In total, {' and '.join(totals)}.{same}",
        ["Type of instruction", "What was tested", "Tries passed", "Tries", "Passed (%)"], rows,
        lambda figure: _columns(figure, rows, f"Tries passed {PLACES[mode]} (%)"),
    )


def every_run(runs, mode):
    """One line for each saved run, oldest first."""
    shown = [run for run in runs if run["done"]][:MOST_RUNS][::-1]
    rows = []
    for number, run in enumerate(shown, 1):
        label = f"Run {number}: {day(run, '%-d %b, %H:%M')}\n{SETS[run['set']].capitalize()} instructions"
        if run["done"] < run["planned"]:
            label += " (part)"
        for driver, score in run["totals"].items():
            if score["scored"]:
                rows.append([label, series_name(driver, mode), score["passed"], score["scored"], percent(score)])
    missing = " A missing bar means that one was not part of that run." if any(
        len(run["totals"]) < len({driver for one in shown for driver in one["totals"]}) for run in shown) else ""
    newest = f" Only the newest {MOST_RUNS} are shown." if len(runs) > MOST_RUNS else ""
    return Graph(
        "score-in-every-run", "Score in every run",
        f"Tries passed in each run {PLACES[mode]}, oldest first. Compare runs of the same instructions only, "
        f"because the main and extra ones are different tests.{missing}{newest}",
        ["Run", "What was tested", "Tries passed", "Tries", "Passed (%)"],
        [[label.replace("\n", ", "), *rest] for label, *rest in rows],
        lambda figure: _bars(figure, rows, f"Tries passed {PLACES[mode]} (%)"),
    )


def simulator_against_real(run, simulator_runs):
    """The same model and the same instructions, in both places. None if there is nothing to compare."""
    match = next((other for other in simulator_runs if other["set"] == run["set"]
                  and other["models"].get("mini") == run["models"].get("mini") and "mini" in other["models"]), None)
    if match is None:
        return None

    def count(source, wanted):
        kinds = {}
        for entry in source["instructions"]:
            tries = [one["result"] for one in entry["tries"] if one["driver"] == "mini" and one["result"] != "void"]
            if entry["id"] in wanted and tries:
                for kind in (entry["group"], "all"):
                    score = kinds.setdefault(kind, {"passed": 0, "scored": 0})
                    score["passed"] += tries.count("pass")
                    score["scored"] += len(tries)
        return kinds

    def tried(source):
        return {entry["id"] for entry in source["instructions"]
                if any(one["driver"] == "mini" and one["result"] != "void" for one in entry["tries"])}

    both = tried(run) & tried(match)
    if not both:
        return None
    scores = {"simulator": count(match, both), "real": count(run, both)}
    kinds = [kind for kind in [*run["groups"], "all"] if kind in scores["real"]]
    rows = [[kind.capitalize(), series_name("mini", mode), scores[mode][kind]["passed"], scores[mode][kind]["scored"],
             percent(scores[mode][kind])] for kind in kinds for mode in ("simulator", "real")]
    return Graph(
        "simulator-and-real", "Simulator and real rover",
        f"Our mini model on the same {len(both)} {SETS[run['set']]} instruction{'s' * (len(both) != 1)} in the simulator "
        f"({day(match)}) and on the real rover ({day(run)}). It passed {in_words(scores['simulator']['all'])} in the simulator "
        f"and {in_words(scores['real']['all'])} on the real rover. The model plans the same moves in both "
        "places, so any gap comes from driving or measuring and not from understanding.",
        ["Type of instruction", "Where", "Tries passed", "Tries", "Passed (%)"], rows,
        lambda figure: _columns(figure, rows, "Tries passed (%)"),
    )


def asked_and_measured(run, kind):
    """Every measured move: how far it was asked to go, and how far it went. None if there are none."""
    ways, unit, noun, verb = {
        "distance": (("forward", "backward"), "cm", "distance", "drives"),
        "turn": (("right", "left"), "degrees", "angle", "turns"),
    }[kind]
    rows = []
    for entry in run["instructions"]:
        for one in entry["tries"]:
            if one["result"] == "void" or not one["asked"]:
                continue
            for asked, measured in zip(one["asked"].split(", "), one["measured"].split(", ")):
                if measured == "not measured":
                    continue
                ((way, wanted),), ((went, amount),) = from_text(asked), from_text(measured)
                if way in ways:
                    # Going the opposite way counts as less than nothing.
                    rows.append([entry["id"], int(one["try"]), way, wanted, amount if went == way else -amount])
    if not rows:
        return None
    for row in rows:
        row.append(round(row[4] - row[3], 1))
    error = sum(abs(row[5]) for row in rows) / len(rows)
    sign = "°" if unit == "degrees" else " cm"
    wrong_way = " Points below zero went the wrong way." if any(row[4] < 0 for row in rows) else ""
    return Graph(
        f"asked-and-measured-{kind}", f"Asked and measured {noun}",
        f"How far the real rover was asked to go and how far it went, for {len(rows)} measured "
        f"{verb if len(rows) != 1 else verb[:-1]}, in the run started on {day(run)}. Points on the dashed line went exactly as far as asked. "
        f"On average, a move was {error:.1f}{sign} out.{wrong_way}",
        ["Instruction", "Try", "Direction", f"Asked ({unit})", f"Measured ({unit})", f"Difference ({unit})"], rows,
        lambda figure: _dots(figure, rows, f"{noun.capitalize()} asked for ({unit})", f"{noun.capitalize()} measured ({unit})"),
    )


def learning(path=TRAINING_FILE):
    """How the mini model improved while it was trained. None if there is no record of it."""
    try:
        with open(path, newline="", encoding="utf-8-sig") as file:
            rows = [[int(line["sentences"]), float(line["exam_percent"])] for line in csv.DictReader(file)]
    except (OSError, KeyError, ValueError):
        return None
    if len(rows) < 2:
        return None
    return Graph(
        "learning", "How the mini model learned",
        f"Our mini model's exam mark as it trained on {rows[-1][0] / 1e6:.2f} million made-up sentences. The exam uses "
        "new sentences built from the same patterns as its training, so it does not show how well the model copes "
        "with other people's wording. "
        f"The mark rose from {rows[0][1]:.0f}% to {rows[-1][1]:.0f}%.",
        ["Training sentences", "Exam mark (%)"], rows,
        lambda figure: _line(figure, rows),
    )


def for_run(run, mode, everything):
    """Every graph that can be drawn for this run. everything comes from results.all_runs()."""
    if not run["done"]:
        return []
    found = [score_by_type(run, mode)]
    if mode == "real":
        found += [
            simulator_against_real(run, everything["simulator"]["runs"]),
            asked_and_measured(run, "distance"), asked_and_measured(run, "turn"),
        ]
    found += [every_run(everything[mode]["runs"], mode), learning()]
    return [graph for graph in found if graph]


# ---- drawing --------------------------------------------------------------------------------

_drawing = threading.Lock()  # matplotlib can only do one thing at a time


def picture(graph):
    """The graph as the bytes of a PNG file."""
    with _drawing:
        import matplotlib  # here and not at the top, because it is slow to load
        from matplotlib.figure import Figure
        matplotlib.rcParams.update({
            "font.family": ["Arial", "DejaVu Sans"], "font.size": 10, "text.color": INK,
            "axes.labelcolor": INK, "axes.edgecolor": SOFT, "xtick.color": INK, "ytick.color": INK,
            "axes.spines.top": False, "axes.spines.right": False, "axes.linewidth": 0.8,
            "axes.axisbelow": True, "grid.color": GRID, "grid.linewidth": 0.8,
            "hatch.linewidth": 1.2, "legend.frameon": False,
        })
        figure = Figure(figsize=(6.3, 3.5), dpi=300, facecolor="white", layout="constrained")
        graph.draw(figure)
        file = io.BytesIO()
        figure.savefig(file, format="png")
        return file.getvalue()


def numbers(graph):
    """The graph's numbers as a CSV file. "sig" is what makes Excel read it properly."""
    file = io.StringIO()
    csv.writer(file).writerows([graph.columns, *graph.rows])
    return file.getvalue().encode("utf-8-sig")


def _look(name):
    colour, striped = LOOKS[name]
    return {"facecolor": colour, **({"hatch": "///", "edgecolor": "white", "linewidth": 0} if striped else {})}


def _legend(figure, names):
    if len(names) > 1:
        from matplotlib.patches import Patch
        figure.legend(handles=[Patch(label=name, **_look(name)) for name in names],
                      loc="outside upper left", ncols=len(names), handlelength=1.2, handleheight=1.0)


def _columns(figure, rows, label):
    """Upright bars, side by side for each kind of instruction."""
    axes = figure.subplots()
    kinds, names = list(dict.fromkeys(row[0] for row in rows)), list(dict.fromkeys(row[1] for row in rows))
    width = 0.32
    for index, name in enumerate(names):
        for kind, _, _, _, value in (row for row in rows if row[1] == name):
            x = kinds.index(kind) + (index - (len(names) - 1) / 2) * (width + 0.04)
            axes.bar(x, value, width, **_look(name))
            axes.annotate(f"{value:.0f}%", (x, value), (0, 3), textcoords="offset points", ha="center", fontsize=9)
    axes.set_xticks(range(len(kinds)), kinds)
    axes.tick_params(axis="x", length=0)
    axes.set_ylabel(label)
    axes.set_ylim(0, 108)
    axes.set_yticks(range(0, 101, 25))
    axes.grid(axis="y")
    _legend(figure, names)


def _bars(figure, rows, label):
    """Sideways bars, one group for each run."""
    axes = figure.subplots()
    runs, names = list(dict.fromkeys(row[0] for row in rows)), list(dict.fromkeys(row[1] for row in rows))
    names.sort(key=list(LOOKS).index)
    figure.set_figheight(max(2.4, 1.1 + 0.62 * len(runs)))
    height = 0.3
    for run, name, _, _, value in rows:
        here = [one for one in names if any(row[0] == run and row[1] == one for row in rows)]
        y = runs.index(run) + (here.index(name) - (len(here) - 1) / 2) * (height + 0.03)
        axes.barh(y, value, height, **_look(name))
        axes.annotate(f"{value:.0f}%", (value, y), (4, 0), textcoords="offset points", va="center", fontsize=9)
    axes.set_yticks(range(len(runs)), runs)
    axes.tick_params(axis="y", length=0)
    axes.invert_yaxis()
    axes.set_xlabel(label)
    axes.set_xlim(0, 108)
    axes.set_xticks(range(0, 101, 25))
    axes.grid(axis="x")
    _legend(figure, names)


def _dots(figure, rows, asked, measured):
    """One dot for each move, and a dashed line where every dot would be if the rover were perfect."""
    figure.set_figheight(4.2)
    axes = figure.subplots()
    top = max(max(row[3], row[4]) for row in rows) * 1.1
    bottom = min(0, min(row[4] for row in rows) * 1.1) - 0.04 * top  # room for a dot at zero
    axes.plot([0, top], [0, top], color=SOFT, linewidth=1.5, dashes=(4, 3), zorder=1)
    axes.annotate("Exactly as asked", (0.72 * top, 0.72 * top), (8, -8), textcoords="offset points", va="top",
                  color=SOFT, fontsize=9)
    axes.scatter([row[3] for row in rows], [row[4] for row in rows], s=42, alpha=0.75, zorder=2,
                 color=LOOKS["Mini model, real rover"][0], edgecolors="white", linewidths=0.8)
    axes.set_xlim(0, top)
    axes.set_ylim(bottom, top)
    axes.set_xlabel(asked)
    axes.set_ylabel(measured)
    axes.grid()


def _line(figure, rows):
    axes = figure.subplots()
    x, y = [row[0] / 1e6 for row in rows], [row[1] for row in rows]
    colour = LOOKS["Mini model, simulator"][0]
    axes.plot(x, y, color=colour, linewidth=2, marker="o", markersize=6, markeredgecolor="white", solid_capstyle="round")
    axes.annotate(f"{y[0]:.0f}%", (x[0], y[0]), (9, -4), textcoords="offset points", fontsize=9)
    axes.annotate(f"{y[-1]:.0f}%", (x[-1], y[-1]), (0, 7), textcoords="offset points", ha="center", fontsize=9)
    axes.set_xlim(0, x[-1] * 1.04)
    axes.set_ylim(0, 108)
    axes.set_yticks(range(0, 101, 25))
    axes.set_xlabel("Training sentences seen (millions)")
    axes.set_ylabel("Exam mark (%)")
    axes.grid(axis="y")
