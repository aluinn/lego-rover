"""
The experiment and its results. Uses a pretend model and temporary folders, so
nothing here can end up in the real results/ folder.
"""

import csv

import pytest

from experiment import evaluate
from model import pilot
from experiment import results
from model.pilot import NoModel, PilotError
from experiment.scoring import load_instructions

ALL = load_instructions()


def pick(*numbers):
    return [each for each in ALL if each["id"] in numbers]


class PretendModel:
    """Stands in for our own model, so these tests need no PyTorch. It always writes the same thing."""

    def __init__(self, code):
        self.code = code

    def write(self, sentence):
        return self.code


def run(folder, instructions, drivers=("mini",), repeats=1, code="f30"):
    return lines(evaluate.evaluate(
        instructions, drivers, repeats, folder / "simulator", ("mini-test", PretendModel(code)),
        say=lambda text: None,
    ))


def lines(path):
    with open(path, newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def only_file(folder):
    (path,) = (folder / "simulator").iterdir()
    return path


# ---- running the experiment ----------------------------------------------------------

def test_the_baseline_runs_everything(tmp_path):
    table = run(tmp_path, ALL, drivers=["baseline"], repeats=2)
    assert len(table) == 40 and {line["planned"] for line in table} == {"40"}
    assert list(table[0]) == evaluate.COLUMNS
    assert {line["mode"] for line in table} == {"simulator"}
    assert [line["result"] for line in table[:20]] == [line["result"] for line in table[20:]]
    first = table[0]
    assert (first["result"], first["did"], first["reply"], first["model"]) == ("pass", "forward 30", "Done.", "")


def test_the_model_is_judged_on_what_the_rover_did(tmp_path):
    # 6 is "forward 30, then right", but this turns left. It still says "Done."
    (line,) = run(tmp_path, pick(6), code="f30 l90")
    assert (line["result"], line["did"], line["reply"]) == ("fail", "forward 30, left 90", "Done.")
    assert line["tool_calls"] == "forward(30); turn(-90)"


def test_a_refused_plan_is_saved_too(tmp_path):
    (line,) = run(tmp_path, pick(8), code="f80")
    assert (line["result"], line["did"], line["tool_calls"]) == ("fail", "", "forward(80)")


@pytest.mark.parametrize("number, code, result, did, reply", [
    (1, "f30", "pass", "forward 30", "Done."),
    (8, "f50 f30", "pass", "forward 80", "Done."),
    (1, "f30 r90", "fail", "forward 30, right 90", "Done."),
    (13, "?far", "pass", "", "How far should I go? Please type the whole instruction again."),
    (17, "!do", "pass", "", "I can't do that."),
    (1, "f30 r", "fail", "", "Sorry, I got muddled."),
    (1, "", "fail", "", "Sorry, I got muddled."),
    (1, "f30 f51", "fail", "", "I can't do that. The distance must be between 1 and 50 cm. You asked for 51 cm."),
    (1, " ".join(["f30"] * 11), "fail", "", "I can't do that. That is more than 10 moves."),
])
def test_the_model_drives_within_the_limits(tmp_path, number, code, result, did, reply):
    (line,) = run(tmp_path, pick(number), code=code)
    assert (line["result"], line["did"], line["reply"], line["model"]) == (result, did, reply, "mini-test")


def test_typing_to_the_model(monkeypatch, capsys):
    typed = iter(["go on a little way", ""])
    monkeypatch.setattr("builtins.input", lambda question: next(typed))
    monkeypatch.setattr(pilot, "load", lambda: (PretendModel("f50 f20 r90"), {"name": "mini-test", "parameters": 5}))
    pilot.chat()
    printed = capsys.readouterr().out
    assert "Model wrote: f50 f20 r90" in printed and "forward 70, right 90" in printed and "Done." in printed


@pytest.mark.parametrize("code", ["?far", "?way", "?what"])
def test_a_question_never_counts_as_saying_it_cannot(tmp_path, code):
    (line,) = run(tmp_path, pick(17), code=code)
    assert (line["result"], line["reason"]) == ("fail", "Did not say it can't")


def test_a_plan_that_breaks_down_counts_as_a_fail(tmp_path, monkeypatch):
    def breaks(*rest, **named):
        raise PilotError("The rover is no longer connected, so the plan was ended.")
    monkeypatch.setattr(evaluate.Pilot, "follow", breaks)
    (line,) = run(tmp_path, pick(17))
    assert line["result"] == "fail" and "no longer connected" in line["reason"]


def test_ctrl_c_keeps_what_is_done(tmp_path, monkeypatch):
    real = evaluate.one_try

    def interrupted(instruction, *rest):
        if instruction["id"] == 4:
            raise KeyboardInterrupt
        return real(instruction, *rest)
    monkeypatch.setattr(evaluate, "one_try", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path, ALL, drivers=["baseline"])
    summary = results.read_run(only_file(tmp_path))
    assert (summary["done"], summary["planned"]) == (3, 20)


# ---- the command -----------------------------------------------------------------------

@pytest.fixture
def command(tmp_path, monkeypatch):
    """Run "python -m experiment.evaluate ..." with a pretend model and a temporary folder."""
    monkeypatch.setattr(evaluate, "FOLDER", tmp_path)

    def go(*arguments, model=PretendModel("?far")):
        def load():
            if model is None:
                raise NoModel("It has not been trained yet.")
            return model, {"name": "mini-test"}
        monkeypatch.setattr(evaluate.pilot, "load", load)
        evaluate.main(list(arguments))
    return go


def test_the_command_runs_both_drivers(command, tmp_path, capsys):
    command("--only", "13", "--repeats", "1")
    assert [(line["driver"], line["model"], line["result"]) for line in lines(only_file(tmp_path))] == [
        ("baseline", "", "pass"), ("mini", "mini-test", "pass"),
    ]
    assert "ambiguous" in capsys.readouterr().out


def test_it_still_works_without_a_trained_model(command, tmp_path, capsys):
    command("--repeats", "1", model=None)
    assert {line["driver"] for line in lines(only_file(tmp_path))} == {"baseline"}
    assert "Leaving out the mini model" in capsys.readouterr().out


def test_the_extra_instructions(command, tmp_path):
    command("--extra", "--repeats", "1", model=None)
    table = lines(only_file(tmp_path))
    assert len(table) == 40 and {line["set"] for line in table} == {"extra"}
    assert results.read_run(only_file(tmp_path))["set"] == "extra"


@pytest.mark.parametrize("arguments", [("--only", "21"), ("--repeats", "0"), ("--repeats", "21")])
def test_silly_options_are_refused(command, arguments):
    with pytest.raises(SystemExit):
        command(*arguments)


# ---- reading the results ------------------------------------------------------------------

def test_a_summary_adds_up(tmp_path):
    run(tmp_path, ALL, drivers=["baseline"], repeats=3)
    summary = results.read_run(only_file(tmp_path))
    assert list(summary["groups"]) == ["simple", "multi-step", "ambiguous", "impossible"]
    groups = [group["baseline"] for group in summary["groups"].values()]
    assert sum(group["passed"] for group in groups) == summary["totals"]["baseline"]["passed"]
    assert summary["totals"]["baseline"]["scored"] == 60 and summary["models"] == {}
    assert [len(each["tries"]) for each in summary["instructions"]] == [3] * 20


def test_no_results_means_no_results(tmp_path):
    empty = {"runs": [], "unreadable": []}
    assert results.all_runs(tmp_path) == {"simulator": empty, "real": empty}


def test_simulator_results_can_never_pass_as_real_ones(tmp_path):
    run(tmp_path, pick(1), drivers=["baseline"])
    (tmp_path / "real").mkdir()
    only_file(tmp_path).rename(tmp_path / "real" / "copied.csv")
    answer = results.all_runs(tmp_path)
    assert answer["simulator"]["runs"] == [] == answer["real"]["runs"]
    assert answer["real"]["unreadable"] == [{"file": "copied.csv", "reason": "it is in the wrong folder"}]


def test_the_saved_results_can_still_be_read():
    """The real files. The first ones have columns that are no longer used."""
    runs = {run["file"]: run["totals"] for run in results.all_runs()["simulator"]["runs"]}
    assert runs["2026-12-24-161527.csv"] == {"baseline": {"passed": 24, "scored": 60}}
    assert runs["2026-12-24-164544.csv"] == {
        "mini": {"passed": 60, "scored": 60}, "baseline": {"passed": 24, "scored": 60},
    }
    assert runs["2026-12-24-164551.csv"] == {
        "mini": {"passed": 105, "scored": 120}, "baseline": {"passed": 48, "scored": 120},
    }


@pytest.mark.parametrize("text", ["", "hello", "mode,result\nsimulator,pass\n", "\x00\x01"])
def test_damaged_files_are_reported(tmp_path, text):
    folder = tmp_path / "simulator"
    folder.mkdir()
    (folder / "broken.csv").write_text(text)
    answer = results.all_runs(tmp_path)["simulator"]
    assert answer["runs"] == [] and answer["unreadable"][0]["file"] == "broken.csv"
