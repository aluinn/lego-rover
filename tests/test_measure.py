"""Scoring the rover by hand. Uses a pretend rover and model, and temporary folders."""

import csv

import pytest

from experiment import results
from app import Control, make_app
from conftest import wait_until
from driving.history import History
from experiment.measure import COLUMNS, MeasureError, Measuring
from driving.safety import MoveRefused, MoveResult
from experiment.scoring import BY_HAND, score
from driving.sim import SimRover
from test_app import Page, PretendRover
from test_instructions import PretendModel


class Bench:
    """The scoring screen, a pretend rover, and a pretend model that writes these plans."""

    def __init__(self, folder, *plans, mode="real", calibrated=True):
        self.folder = folder
        self.rover = PretendRover()
        self.rover.settings["calibrated"] = calibrated
        self.simulator = SimRover(cm_per_second=2000, degrees_per_second=20000)
        self.model = PretendModel(*plans)
        self.control = Control(
            real=self.rover, simulator=self.simulator, history=History(folder / "logs"),
            load_model=lambda: (self.model, {"name": "mini-test"}), results_folder=folder,
        )
        self.page = Page(make_app(self.control))
        self.page.post("/api/hello")
        self.page.post("/api/mode", {"mode": mode})
        self.page.post("/api/connect")

    def do(self, action, **answer):
        return self.page.post(f"/api/measure/{action}", answer)

    def start(self, which="main", repeats=1):
        assert self.do("open").json["ok"]
        assert self.do("begin", set=which, repeats=repeats).json["ok"]
        self.rover.calls.clear()

    def now(self):
        return self.page.get("/api/status").json["measuring"]

    def reaches(self, step):
        assert wait_until(lambda: self.now()["step"] == step), self.now()

    def yes(self, allowed=True):
        assert wait_until(lambda: self.page.get("/api/status").json["question"])
        question = self.page.get("/api/status").json["question"]
        self.page.post("/api/answer", {"id": question["id"], "allowed": allowed})

    def drive(self, *measured):
        """Do one try, giving these measurements, such as ("forward", 29.5)."""
        self.do("go")
        for saw, amount in measured:
            self.yes()
            self.reaches("measure")
            assert self.do("measured", saw=saw, amount=amount).json["ok"]
        assert wait_until(lambda: self.control.doing is None)

    def skip_to(self, number):
        while self.now()["instruction"]["id"] != number:
            self.do("skip")

    def saved(self):
        files = list((self.folder / "real").glob("*.csv"))
        if not files:
            return []
        (path,) = files
        with open(path, newline="", encoding="utf-8-sig") as file:
            return list(csv.DictReader(file))


@pytest.fixture
def bench(tmp_path):
    return lambda *plans, **settings: Bench(tmp_path, *plans, **settings)


# ---- one try, from start to finish --------------------------------------------------

def test_a_try_is_measured_scored_and_saved(bench):
    bench = bench("f30 r90")
    bench.start()
    bench.skip_to(6)  # go forward 30 cm, then turn right
    bench.drive(("forward", 29.5), ("right", 84))
    now = bench.now()
    assert now["step"] == "check" and now["scored"] is None  # no score until it is saved
    assert [(move["asked"], move["measured"]) for move in now["moves"]] == [
        ("forward 30", "forward 29.5"), ("right 90", "right 84"),
    ]
    assert bench.saved() == []
    bench.do("save")
    assert bench.now()["scored"] == {"result": "pass", "reason": "Did what was asked", "plan_right": "yes"}
    (line,) = bench.saved()
    assert list(line) == COLUMNS
    assert (line["mode"], line["driver"], line["model"], line["id"], line["try"]) == ("real", "mini", "mini-test", "6", "1")
    assert (line["asked"], line["measured"]) == ("forward 30, right 90", "forward 29.5, right 84")
    assert (line["tool_calls"], line["reply"], line["speed"]) == ("forward(30); turn(90)", "Done.", "30")


def test_nothing_moves_until_you_have_measured(bench):
    bench = bench("f30 f20")
    bench.start()
    bench.do("go")
    bench.yes()
    bench.reaches("measure")
    assert bench.rover.calls == ["reset_path", "forward(30.0)"]
    assert bench.page.get("/api/status").json["question"] is None  # the next move has not even been offered
    bench.do("measured", saw="forward", amount=30)
    assert wait_until(lambda: bench.page.get("/api/status").json["question"])
    assert bench.rover.calls == ["reset_path", "forward(30.0)"]  # and it still waits for a yes


def test_every_move_waits_for_a_yes_even_with_approval_off(bench):
    bench = bench("f30")
    bench.page.post("/api/approve-moves", {"on": False})
    bench.start()
    bench.do("go")
    assert wait_until(lambda: bench.page.get("/api/status").json["question"])
    assert "forward(30.0)" not in bench.rover.calls


@pytest.mark.parametrize("number, plan, measured, result, plan_right, why", [
    (1, "f30", [("forward", 27.0)], "pass", "yes", "Did what was asked"),      # within 10%
    (1, "f30", [("forward", 26.9)], "fail", "yes", "The plan was right, but"),
    (1, "f30", [("backward", 30)], "fail", "yes", "The plan was right, but"),
    (1, "f30", [("still", None)], "fail", "yes", "The plan was right, but"),
    (1, "f33", [("forward", 30)], "fail", "no", "Did something else"),         # right by luck is not right
    (8, "f50 f30", [("forward", 48), ("forward", 29)], "pass", "yes", "Did what was asked"),
    (13, "?far", [], "pass", "yes", "Asked a question"),
    (13, "f30", [("forward", 30)], "fail", "no", "Moved when it should not have"),
    (17, "!do", [], "pass", "yes", "Said it can't"),
    (1, "!do", [], "fail", "no", "Did not move"),
])
def test_the_plan_and_the_driving_are_scored_apart(bench, number, plan, measured, result, plan_right, why):
    bench = bench(plan)
    bench.start()
    bench.skip_to(number)
    bench.drive(*measured)
    bench.do("save")
    (line,) = bench.saved()
    assert (line["result"], line["plan_right"]) == (result, plan_right) and line["reason"].startswith(why)


@pytest.mark.parametrize("way, wanted, amount, ok", [
    ("forward", 10, 12, True), ("forward", 10, 12.1, False),   # at least 2 cm
    ("forward", 50, 45, True), ("forward", 50, 44.9, False),   # or 10%
    ("right", 45, 40, True), ("right", 45, 39.9, False),       # at least 5 degrees
    ("right", 180, 162, True), ("right", 180, 161, False),     # or 10%
])
def test_how_close_is_close_enough(way, wanted, amount, ok):
    instruction = {"should": "move", "accept": [f"{way} {wanted}"]}
    assert score(instruction, [(way, amount)], "", BY_HAND)[0] is ok
    assert score(instruction, [(way, amount)], "")[0] is False  # the simulator has to be exact


@pytest.mark.parametrize("saw, amount", [
    ("forward", None), ("forward", 0), ("forward", -5), ("forward", 201), ("forward", "30"), ("forward", True),
    ("right", 30), (None, 30), ("spun", 30),
])
def test_silly_measurements_are_refused(bench, saw, amount):
    bench = bench("f30")
    bench.start()
    bench.do("go")
    bench.yes()
    bench.reaches("measure")
    assert bench.do("measured", saw=saw, amount=amount).status_code == 400
    assert bench.now()["step"] == "measure"


# ---- tries that go wrong ----------------------------------------------------------------

def test_stop_ends_the_try_and_asks_you_why(bench):
    bench = bench("f30 r90", "f30 r90")
    bench.start()
    bench.skip_to(6)
    bench.do("go")
    bench.yes()
    bench.reaches("measure")
    assert bench.page.post("/api/stop").json["ok"]
    bench.reaches("stopped")
    assert bench.saved() == [] and bench.now()["problem"] == "STOP was pressed."
    bench.do("fail")
    (line,) = bench.saved()
    assert (line["result"], line["plan_right"], line["measured"]) == ("fail", "yes", "not measured")
    assert line["reason"] == "Ended early. STOP was pressed."


def test_a_try_you_do_not_count_is_still_saved_and_comes_round_again(bench):
    bench = bench("f30", "f30")
    bench.start()
    bench.drive(("forward", 12))
    for silly in (None, "", "  a "):
        assert bench.do("do-not-count", reason=silly).status_code == 400
    bench.do("do-not-count", reason="The cat sat on it")
    assert bench.now()["done"] == 0
    bench.do("next")
    assert bench.now()["instruction"]["id"] == 1 and bench.now()["try"] == 1
    bench.drive(("forward", 30))
    bench.do("save")
    assert [(line["result"], line["reason"], line["try"]) for line in bench.saved()] == [
        ("void", "The cat sat on it", "1"), ("pass", "Did what was asked", "1"),
    ]


def test_a_move_cut_short_is_measured_and_then_asked_about(bench):
    bench = bench("f30 r90")

    def blocked(cm, still_wanted=None):
        return MoveResult("forward(30)", False, 12, "Forward 12 cm, then stopped: something is close")
    bench.rover.forward = blocked
    bench.start()
    bench.drive(("forward", 11))
    now = bench.now()
    assert now["step"] == "stopped" and "something is close" in now["problem"]
    assert len(now["moves"]) == 1 and "turn(90)" not in bench.rover.calls


def test_a_refused_move_needs_no_measuring(bench):
    bench = bench("f30")

    def refuse(cm, still_wanted=None):
        raise MoveRefused("Something is about 6 cm ahead.")
    bench.rover.forward = refuse
    bench.start()
    bench.do("go")
    bench.yes()
    bench.reaches("stopped")
    assert bench.now()["moves"] == [] and "6 cm ahead" in bench.now()["problem"]


def test_saying_no_ends_the_try(bench):
    bench = bench("f30 r90")
    bench.start()
    bench.do("go")
    bench.yes(False)
    bench.reaches("stopped")
    assert bench.rover.calls == ["reset_path"]


@pytest.mark.parametrize("leave", ["/api/bye", "/api/hello", "/api/disconnect"])
def test_leaving_half_way_keeps_the_try_as_void(bench, leave):
    bench = bench("f30")
    bench.start()
    bench.drive(("forward", 5))  # a bad try, not saved yet
    bench.page.post(leave)
    assert bench.control.measuring is None
    (line,) = bench.saved()
    assert line["result"] == "void" and line["measured"] == "forward 5" and "closed" in line["reason"]


def test_closing_the_page_while_it_waits_for_a_measurement(bench):
    bench = bench("f30 r90")
    bench.start()
    bench.do("go")
    bench.yes()
    bench.reaches("measure")
    bench.page.post("/api/bye")
    assert wait_until(lambda: bench.control.doing is None)
    assert "stop" in bench.rover.calls and "turn(90.0)" not in bench.rover.calls
    assert [line["result"] for line in bench.saved()] == ["void"]


def test_closing_the_screen_waits_until_the_rover_has_stopped(bench):
    bench = bench("f30 r90")
    bench.start()
    bench.do("go")
    bench.yes()
    bench.reaches("measure")
    answer = bench.do("close")
    assert answer.status_code == 400 and "STOP" in answer.json["message"]
    bench.page.post("/api/stop")
    bench.reaches("stopped")
    assert bench.do("close").json["ok"] and bench.now() is None
    assert [line["result"] for line in bench.saved()] == ["void"]


def test_a_full_disk_loses_nothing(bench, monkeypatch):
    bench = bench("f30")
    bench.start()
    bench.drive(("forward", 30))
    real_open = open

    def full(path, *rest, **named):
        if str(path).endswith(".csv"):
            raise OSError("No space left on device")
        return real_open(path, *rest, **named)
    monkeypatch.setattr("builtins.open", full)
    answer = bench.do("save")
    assert answer.status_code == 400 and "could not be saved" in answer.json["message"]
    assert bench.now()["step"] == "check"
    monkeypatch.undo()
    assert bench.do("save").json["ok"] and len(bench.saved()) == 1


# ---- a whole run ----------------------------------------------------------------------------

def test_everything_is_tried_once_before_anything_is_tried_twice(tmp_path):
    measuring = Measuring("mini-test", tmp_path)
    measuring.begin("main", 2)
    order = []
    while measuring.step != "finished":
        order.append(measuring.instruction["id"])
        measuring.go()
        measuring.ended()
        measuring.save()
        measuring.next()
    assert order == [*range(1, 21), *range(1, 21)] and measuring.done == measuring.planned == 40


def test_skipped_instructions_come_back_at_the_end(tmp_path):
    measuring = Measuring("mini-test", tmp_path)
    measuring.begin("main", 1)
    measuring.skip()
    order = []
    while measuring.step != "finished":
        order.append(measuring.instruction["id"])
        measuring.go()
        measuring.ended()
        measuring.save()
        measuring.next()
    assert order == [*range(2, 21), 1]


def test_a_run_can_be_continued_another_day(bench, tmp_path):
    first = bench("f30")
    first.start(repeats=2)
    first.drive(("forward", 30))
    first.do("save")
    first.do("close")

    second = bench("b15")
    second.do("open")
    (waiting,) = second.now()["unfinished"]
    assert (waiting["done"], waiting["planned"], waiting["set"]) == (1, 40, "main")
    assert second.do("carry-on", file="../../secret.csv").status_code == 400
    second.do("carry-on", file=waiting["file"])
    assert second.now()["instruction"]["id"] == 2 and second.now()["done"] == 1
    second.drive(("backward", 15))
    second.do("save")
    assert [line["id"] for line in second.saved()] == ["1", "2"]  # one file, not two
    assert len({line["started"] for line in second.saved()}) == 1


def test_another_models_run_is_not_continued(tmp_path):
    folder = tmp_path / "real"
    first = Measuring("mini-old", folder)
    first.begin("main", 1)
    first.go()
    first.ended()
    first.save()
    assert Measuring("mini-old", folder).unfinished and not Measuring("mini-new", folder).unfinished


@pytest.mark.parametrize("which, repeats", [("other", 1), ("main", 0), ("main", 6), ("main", "3"), ("main", True)])
def test_silly_choices_are_refused(tmp_path, which, repeats):
    with pytest.raises(MeasureError):
        Measuring("mini-test", tmp_path).begin(which, repeats)


# ---- who may use it ----------------------------------------------------------------------------

def test_the_simulator_is_only_for_practice(bench, tmp_path):
    bench = bench("f30", mode="simulator")
    bench.start()
    assert bench.now()["practice"] is True
    bench.drive(("forward", 30))
    bench.do("save")
    assert bench.now()["scored"]["result"] == "pass" and bench.now()["done"] == 1
    assert not (tmp_path / "real").exists()


def test_the_real_rover_must_be_calibrated(bench):
    answer = bench(calibrated=False).do("open")
    assert answer.status_code == 400 and "Calibrate" in answer.json["message"]


def test_you_must_connect_first(bench):
    bench = bench()
    bench.page.post("/api/disconnect")
    assert bench.do("open").status_code == 400


def test_ordinary_instructions_wait_until_the_screen_is_closed(bench):
    bench = bench("f30")
    bench.start()
    assert bench.page.post("/api/instruct", {"text": "go"}).status_code == 400
    bench.do("close")
    assert bench.page.post("/api/instruct", {"text": "go"}).json["ok"]


def test_buttons_for_another_step_do_nothing(bench):
    bench = bench("f30")
    bench.start()
    for action in ("save", "fail", "measured", "next", "begin", "carry-on", "nonsense"):
        if action != "next":  # going on from "ready" just offers the same one again
            assert bench.do(action).status_code == 400
    assert bench.now()["step"] == "ready" and bench.saved() == []


# ---- reading it back ------------------------------------------------------------------------------

def test_the_results_page_can_read_it(bench, tmp_path):
    bench = bench("f30", "b15", "f10")
    bench.start()
    bench.drive(("forward", 20))
    bench.do("save")
    bench.do("next")
    bench.drive(("backward", 15))
    bench.do("save")
    bench.do("next")
    bench.drive(("forward", 10))
    bench.do("do-not-count", reason="I bumped it")
    answer = results.all_runs(tmp_path)
    (run,) = answer["real"]["runs"]
    assert answer["real"]["unreadable"] == [] and answer["simulator"]["runs"] == []
    assert run["totals"] == {"mini": {"passed": 1, "scored": 2}}
    assert (run["done"], run["planned"], run["void"], run["plans_right"]) == (2, 20, 1, 2)
