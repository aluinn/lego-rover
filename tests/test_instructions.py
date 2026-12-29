"""Instructions and approvals, through the web server. No hardware or PyTorch needed."""

import json
import threading
import time

import pytest

import app as app_module
from app import Control, make_app
from conftest import wait_until
from driving.history import History
from model.pilot import NoModel
from driving.safety import MoveResult
from driving.sim import SimRover
from test_app import Page, PretendRover


class PretendModel:
    """Stands in for our own model. It writes the plans it is given, in order."""

    def __init__(self, *plans):
        self.plans = list(plans)
        self.read = []

    def write(self, sentence):
        self.read.append(sentence)
        return self.plans.pop(0)


class Desk:
    """A page connected to a rover, with a pretend model that writes these plans."""

    def __init__(self, folder, *plans, mode="simulator", speed=2000):
        self.model = PretendModel(*plans)
        self.real = PretendRover()
        self.simulator = SimRover(cm_per_second=speed, degrees_per_second=20000)
        self.folder = folder
        self.control = Control(
            real=self.real, simulator=self.simulator, history=History(folder),
            load_model=lambda: (self.model, {"name": "mini-test"}),
        )
        self.page = Page(make_app(self.control))
        self.page.post("/api/hello")
        self.page.post("/api/mode", {"mode": mode})
        self.page.post("/api/connect")
        self.real.calls.clear()

    def send(self, text="go"):
        return self.page.post("/api/instruct", {"text": text})

    def status(self):
        return self.page.get("/api/status").json

    def finished(self):
        return wait_until(lambda: self.control.doing is None)

    def question(self):
        assert wait_until(lambda: self.status()["question"])
        return self.status()["question"]

    def log(self):
        """The command log, without the "Connected" line."""
        return [(entry["kind"], entry["text"]) for entry in self.status()["log"]][1:]

    def file(self):
        (path,) = self.folder.iterdir()
        return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.fixture
def desk(tmp_path):
    return lambda *plans, **settings: Desk(tmp_path / "logs", *plans, **settings)


# ---- following an instruction ---------------------------------------------------

def test_an_instruction_from_start_to_finish(desk):
    desk = desk("f30 r90")
    assert desk.send("  go forward 30 cm, then turn right ").json["ok"]
    assert desk.finished()
    assert desk.model.read == ["go forward 30 cm, then turn right"]
    assert desk.log() == [
        ("instruction", "go forward 30 cm, then turn right"), ("plan", "f30 r90"),
        ("command", "forward(30)"), ("result", "Forward 30 cm."),
        ("command", "turn(90)"), ("result", "Right 90°."),
        ("model", "Done."),
    ]
    assert (desk.status()["y"], desk.status()["heading"]) == (30, 90)
    assert desk.status()["model"] == "mini-test"


def test_everything_is_written_to_the_log_file(desk):
    desk = desk("f30 l90")
    desk.send("go forward 30 cm, then turn left")
    assert desk.finished()
    instruction, plan, command, result = desk.file()[1:5]
    assert instruction["kind"] == "instruction" and instruction["model"] == "mini-test"
    assert plan["text"] == "f30 l90" and plan["calls"] == ["forward(30)", "turn(-90)"]
    assert command["tool"] == "forward" and command["inputs"] == {"cm": 30}
    assert result["text"] == "Forward 30 cm." and result["failed"] is False
    assert desk.file()[-1]["text"] == "Done." and desk.file()[-1]["model"] == "mini-test"
    assert {line["mode"] for line in desk.file()} == {"simulator"}


@pytest.mark.parametrize("plan, reply", [
    ("?far", "How far should I go? Please type the whole instruction again."),
    ("!do", "I can't do that."),
    ("f30 banana", "Sorry, I got muddled."),
    ("f30 f51", "I can't do that. The distance must be between 1 and 50 cm. You asked for 51 cm."),
    (" ".join(["f10"] * 11), "I can't do that. That is more than 10 moves."),
])
def test_when_there_is_nothing_to_drive(desk, plan, reply):
    desk = desk(plan, mode="real")
    desk.send()
    assert desk.finished()
    assert desk.log()[-1] == ("model", reply)
    assert desk.real.calls == []


def test_the_model_is_not_given_more_than_it_can_read(desk):
    desk = desk()
    desk.send("go forward 10 cm " * 10)
    assert desk.finished()
    assert desk.model.read == [] and "120 letters" in desk.log()[-1][1]


@pytest.mark.parametrize("text", [None, "", "   ", 5, ["go"], "x" * 501])
def test_silly_instructions_are_refused(desk, text):
    desk = desk()
    assert desk.send(text).status_code == 400
    assert desk.model.read == [] and desk.control.doing is None


def test_you_must_connect_first(desk):
    desk = desk()
    desk.page.post("/api/disconnect")
    assert desk.send().status_code == 400
    assert desk.model.read == []


def test_only_one_thing_at_a_time(desk):
    desk = desk("f50", speed=20)
    desk.send()
    assert desk.send().status_code == 409
    assert desk.page.post("/api/hold", {"press": "p", "direction": "forward"}).status_code == 409
    desk.page.post("/api/stop")
    assert desk.finished()


# ---- approving moves ----------------------------------------------------------------

def test_approval_starts_on_for_the_real_rover_and_off_for_the_simulator(desk):
    desk = desk()
    assert desk.status()["approve_moves"] is False
    desk.page.post("/api/mode", {"mode": "real"})
    assert desk.status()["approve_moves"] is True
    desk.page.post("/api/approve-moves", {"on": False})
    assert desk.status()["approve_moves"] is False
    desk.page.post("/api/hello")  # reload the page
    desk.page.post("/api/mode", {"mode": "real"})
    assert desk.status()["approve_moves"] is True


def test_nothing_moves_until_you_approve(desk):
    desk = desk("f30", mode="real")
    desk.send()
    question = desk.question()
    assert question["command"] == "forward(30)"
    time.sleep(0.1)
    assert desk.real.calls == []
    assert desk.page.post("/api/answer", {"id": question["id"], "allowed": True}).json["ok"]
    assert desk.finished()
    assert desk.real.calls == ["forward(30.0)"]
    assert "Approved forward(30)" in [line["text"] for line in desk.file()]


@pytest.mark.parametrize("answer", [False, None, "true", 1])
def test_only_a_clear_yes_moves_the_rover(desk, answer):
    desk = desk("f30 r90 f30", mode="real")
    desk.send()
    desk.page.post("/api/answer", {"id": desk.question()["id"], "allowed": answer})
    assert desk.finished()
    assert desk.real.calls == []  # not even the moves after it
    assert desk.log()[-2:] == [
        ("result", "Not approved, so nothing moved."),
        ("model", "I stopped there and dropped the rest of the plan."),
    ]


def test_a_late_click_cannot_approve_the_next_move(desk):
    desk = desk("f10 f50", mode="real")
    desk.send()
    first = desk.question()
    desk.page.post("/api/answer", {"id": first["id"], "allowed": True})
    assert wait_until(lambda: (desk.status()["question"] or first)["id"] != first["id"])
    late = desk.page.post("/api/answer", {"id": first["id"], "allowed": True})
    assert late.status_code == 409
    time.sleep(0.1)
    assert desk.real.calls == ["forward(10.0)"]
    desk.page.post("/api/stop")
    assert desk.finished()


def test_every_move_waits_for_its_own_approval(desk):
    desk = desk("f30 f20", mode="real")
    desk.send()
    first = desk.question()
    assert first["command"] == "forward(30)" and desk.real.calls == []
    desk.page.post("/api/answer", {"id": first["id"], "allowed": True})
    assert wait_until(lambda: (desk.status()["question"] or first)["id"] != first["id"])
    assert desk.real.calls == ["forward(30.0)"]
    desk.page.post("/api/answer", {"id": desk.question()["id"], "allowed": True})
    assert desk.finished()
    assert desk.real.calls == ["forward(30.0)", "forward(20.0)"]


# ---- STOP, and leaving the page ---------------------------------------------------------

def test_stop_cancels_the_rest_of_the_plan(desk):
    desk = desk("f50 r90", "f10", speed=20)
    desk.send()
    assert wait_until(lambda: desk.simulator.status()["y"] > 1)
    assert desk.page.post("/api/stop").json["ok"]
    assert desk.finished()
    assert desk.simulator.status()["y"] < 50 and desk.simulator.status()["heading"] == 0
    assert ("manual", "Stop. The rest of the plan is cancelled.") in desk.log()
    assert desk.send().json["ok"]  # and it is ready for the next one
    assert desk.finished()
    assert desk.log()[-1] == ("model", "Done.")


@pytest.mark.parametrize("leave", [
    ("/api/stop", None), ("/api/bye", None), ("/api/hello", None),
])
def test_leaving_while_a_move_waits_means_it_never_happens(desk, leave):
    desk = desk("f30", mode="real")
    desk.send()
    desk.question()
    desk.page.post(*leave)
    assert desk.finished()
    assert not any(call.startswith("forward") for call in desk.real.calls)
    assert "stop" in desk.real.calls and desk.control.question is None


def test_a_quiet_page_cancels_the_plan(desk, monkeypatch):
    desk = desk("f50 r90", speed=20)
    desk.send()
    monkeypatch.setattr(app_module, "PAGE_TIMEOUT", 0)
    desk.control.check()
    assert desk.finished()
    assert desk.log()[-1] == ("error", "The page went quiet, so the plan was cancelled")


def test_a_move_cut_short_drops_the_rest_of_the_plan(desk):
    desk = desk("f30 r90", mode="real")
    desk.control.approve_moves = False

    def blocked(cm, still_wanted=None):
        desk.real.calls.append("forward")
        return MoveResult("forward(30)", False, 12, "Forward 12 cm, then something was too close")
    desk.real.forward = blocked
    desk.send()
    assert desk.finished()
    assert desk.real.calls == ["forward"]  # and never the turn
    assert desk.log()[-1] == ("model", "I stopped there and dropped the rest of the plan.")


def test_stop_works_while_the_model_is_still_loading(desk):
    desk = desk("f30", mode="real")
    desk.control.approve_moves = False
    loading, carry_on = threading.Event(), threading.Event()

    def load():
        loading.set()
        carry_on.wait(5)
        return desk.model, {"name": "mini-test"}
    desk.control.load_model = load
    sending = threading.Thread(target=desk.send)
    sending.start()
    assert loading.wait(5)
    assert desk.page.post("/api/stop").json["ok"]
    carry_on.set()
    sending.join()
    assert desk.finished()
    assert desk.real.calls == ["stop"]


# ---- when things go wrong -----------------------------------------------------------------

def test_a_missing_model_is_explained(desk):
    desk = desk()

    def load():
        raise NoModel("The mini model needs PyTorch.")
    desk.control.load_model = load
    answer = desk.send()
    assert answer.status_code == 400 and "pip install" in str(answer.json["help"]["steps"])
    assert desk.control.doing is None
    desk.control.warm_up()  # must not crash either


def test_any_problem_stops_the_motors(desk):
    desk = desk(mode="real")  # no plans to write, so the pretend model breaks
    desk.send()
    assert desk.finished()
    assert desk.real.calls == ["stop"]
    kind, text = desk.log()[-1]
    assert kind == "error" and "Something went wrong" in text
