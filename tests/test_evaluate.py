"""
The experiment and its results. Uses a pretend Claude API and temporary folders,
so nothing here can end up in the real results/ folder.
"""

import csv

import pytest

import evaluate
import results
from fake_claude import FakeClaude
from pilot import NoKey
from scoring import load_instructions

ALL = load_instructions()


def pick(*numbers):
    return [each for each in ALL if each["id"] in numbers]


def run(folder, instructions, *replies, drivers=("model",), repeats=1):
    claude = FakeClaude(*replies)
    path = evaluate.evaluate(
        instructions, drivers, repeats, folder / "simulator", claude.client, "a-model", say=lambda text: None,
    )
    return lines(path)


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
    (right, wrong) = run(
        tmp_path, pick(8, 6),  # 6 is "forward 30, then right". 8 is "forward 80".
        ("forward", {"cm": 30}), ("turn", {"degrees": -90}), "I turned right.",
        ("forward", {"cm": 80}), ("forward", {"cm": 50}), ("forward", {"cm": 30}), "Done.",
    )[::-1]
    assert (right["id"], right["result"], right["did"]) == ("8", "pass", "forward 80")
    assert right["tool_calls"] == "forward(80); forward(50); forward(30)"  # the refused one is shown too
    assert (wrong["id"], wrong["result"], wrong["did"]) == ("6", "fail", "forward 30, left 90")
    assert (wrong["model"], wrong["effort"]) == ("a-model", "medium")
    assert (wrong["input_tokens"], wrong["output_tokens"]) == ("300", "60")


def test_every_try_starts_afresh(tmp_path):
    claude = FakeClaude("How far?", "How far?")
    evaluate.evaluate(pick(13), ["model"], 2, tmp_path / "simulator", claude.client, "m", say=lambda text: None)
    assert [len(request["messages"]) for request in claude.requests] == [1, 1]


def test_a_plan_that_breaks_down_counts_as_a_fail(tmp_path):
    (line,) = run(tmp_path, pick(17), {"stop_reason": "refusal", "content": []})
    assert line["result"] == "fail" and "declined" in line["reason"]


def test_an_outage_is_saved_but_not_scored(tmp_path):
    table = run(tmp_path, pick(13, 14), 500, "Which way?")
    assert [line["result"] for line in table] == ["error", "pass"]
    totals = results.read_run(only_file(tmp_path))["totals"]
    assert totals == {"model": {"passed": 1, "scored": 1, "errors": 1}}


@pytest.mark.parametrize("replies, saved", [([401], 1), ([402], 1), ([500, 529, 500], 3)])
def test_it_gives_up_when_there_is_no_point(tmp_path, replies, saved):
    with pytest.raises(evaluate.GiveUp):
        run(tmp_path, ALL, *replies)
    assert len(lines(only_file(tmp_path))) == saved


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
    """Run "python evaluate.py ..." with a pretend Claude and a temporary folder."""
    monkeypatch.setattr(evaluate, "FOLDER", tmp_path)

    def go(*arguments, claude=None, answer="y"):
        def client():
            if claude is None:
                raise NoKey("The language model needs an API key.")
            return claude.client
        monkeypatch.setattr(evaluate, "make_client", client)
        monkeypatch.setattr("builtins.input", lambda question: answer)
        evaluate.main(list(arguments))
    return go


def test_no_key_means_nothing_is_run(command, tmp_path):
    with pytest.raises(SystemExit, match="--baseline-only"):
        command()
    assert list(tmp_path.iterdir()) == []


def test_it_asks_before_spending_money(command, tmp_path):
    claude = FakeClaude("How far?")
    with pytest.raises(SystemExit, match="Nothing was run"):
        command("--only", "13", "--repeats", "1", claude=claude, answer="")
    assert claude.requests == [] and list(tmp_path.iterdir()) == []


def test_the_whole_command(command, tmp_path, capsys):
    command("--only", "13", "--repeats", "1", claude=FakeClaude("How far?"))
    assert [(line["driver"], line["result"]) for line in lines(only_file(tmp_path))] == [
        ("baseline", "pass"), ("model", "pass"),
    ]
    assert "100 input and 20 output tokens" in capsys.readouterr().out


def test_the_baseline_needs_no_key(command, tmp_path, capsys):
    command("--baseline-only", "--repeats", "1")
    assert len(lines(only_file(tmp_path))) == 20
    assert "simple" in capsys.readouterr().out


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
    assert summary["totals"]["baseline"]["scored"] == 60 and summary["model"] is None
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


@pytest.mark.parametrize("text", ["", "hello", "mode,result\nsimulator,pass\n", "\x00\x01"])
def test_damaged_files_are_reported(tmp_path, text):
    folder = tmp_path / "simulator"
    folder.mkdir()
    (folder / "broken.csv").write_text(text)
    answer = results.all_runs(tmp_path)["simulator"]
    assert answer["runs"] == [] and answer["unreadable"][0]["file"] == "broken.csv"
