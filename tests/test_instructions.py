"""Instructions and approvals, through the web server. No key or hardware needed."""

import json
import threading
import time

import pytest

import app as app_module
import config
from app import Control, make_app
from conftest import wait_until
from fake_claude import FakeClaude
from history import History
from mini_pilot import NoMiniModel
from safety import MoveResult
from sim import SimRover
from test_app import Page, PretendRover


class PretendMini:
    """Stands in for our own model. It writes the plans it is given, in order."""

    def __init__(self, *plans):
        self.plans = list(plans)
        self.read = []

    def write(self, sentence):
        self.read.append(sentence)
        return self.plans.pop(0)


class Desk:
    """
    A page connected to a rover, with a pretend Claude API behind it.
    Or give it mini=[plans] to use a pretend mini model instead.
    """

    def __init__(self, folder, *replies, mode="simulator", speed=2000, slow=0, mini=None):
        self.mini = PretendMini(*(mini or ()))
        self.claude = FakeClaude(*replies, slow=slow)
        self.real = PretendRover()
        self.simulator = SimRover(cm_per_second=speed, degrees_per_second=20000)
        self.folder = folder
        self.control = Control(
            real=self.real, simulator=self.simulator, history=History(folder),
            make_client=lambda: self.claude.client,
            load_mini=lambda: (self.mini, {"name": "mini-test"}),
        )
        self.page = Page(make_app(self.control))
        self.page.post("/api/hello")
        self.page.post("/api/mode", {"mode": mode})
        self.page.post("/api/connect")
        if mini is None:
            self.page.post("/api/driver", {"driver": "claude"})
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
    return lambda *replies, **settings: Desk(tmp_path / "logs", *replies, **settings)


# ---- following an instruction ---------------------------------------------------

def test_an_instruction_from_start_to_finish(desk):
    desk = desk(("forward", {"cm": 30}), ("turn", {"degrees": 90}), "Done.")
    assert desk.send("  go forward 30 cm, then turn right ").json["ok"]
    assert desk.finished()
    assert desk.log() == [
        ("instruction", "go forward 30 cm, then turn right"),
        ("command", "forward(30)"), ("result", "Forward 30 cm."),
        ("command", "turn(90)"), ("result", "Right 90°."),
        ("model", "Done."),
    ]
    assert (desk.status()["y"], desk.status()["heading"]) == (30, 90)


def test_everything_is_written_to_the_log_file(desk):
    desk = desk(("forward", {"cm": 99}), "Too far.")
    desk.send("go forward 99 cm")
    assert desk.finished()
    instruction, command, result, model = desk.file()[1:]
    assert instruction["kind"] == "instruction" and instruction["model"] == "claude-sonnet-5-6"
    assert command["tool"] == "forward" and command["inputs"] == {"cm": 99}
    assert result["failed"] is True and "between 1 and 50" in result["text"]
    assert model["text"] == "Too far." and model["output_tokens"] == 20
    assert {line["mode"] for line in desk.file()} == {"simulator"}


def test_it_uses_the_model_in_the_settings(desk):
    desk = desk("Hello.")
    desk.real.settings["model"] = "another-model"
    desk.send()
    assert desk.finished()
    assert desk.claude.requests[0]["model"] == "another-model" == desk.status()["model"]


@pytest.mark.parametrize("text", [None, "", "   ", 5, ["go"], "x" * 501])
def test_silly_instructions_are_refused(desk, text):
    desk = desk()
    assert desk.send(text).status_code == 400
    assert desk.claude.requests == [] and desk.control.doing is None


def test_you_must_connect_first(desk):
    desk = desk()
    desk.page.post("/api/disconnect")
    assert desk.send().status_code == 400
    assert desk.claude.requests == []


def test_only_one_thing_at_a_time(desk):
    desk = desk("Done.", slow=0.3)
    desk.send()
    assert desk.send().status_code == 409
    assert desk.page.post("/api/hold", {"press": "p", "direction": "forward"}).status_code == 409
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
    desk = desk(("forward", {"cm": 30}), "Done.", mode="real")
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
    desk = desk(("forward", {"cm": 30}), "What instead?", mode="real")
    desk.send()
    desk.page.post("/api/answer", {"id": desk.question()["id"], "allowed": answer})
    assert desk.finished()
    assert desk.real.calls == [] and desk.log()[-1] == ("model", "What instead?")


def test_a_late_click_cannot_approve_the_next_move(desk):
    desk = desk(("forward", {"cm": 10}), ("forward", {"cm": 50}), "Done.", mode="real")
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


# ---- answering the model's questions ------------------------------------------------------

def test_your_answer_carries_on_the_same_conversation(desk):
    desk = desk("How far?", "Done.")
    for text in ("go forward", "20 cm"):
        desk.send(text)
        assert desk.finished()
    assert len(desk.claude.requests[1]["messages"]) == 3


@pytest.mark.parametrize("path", ["/api/stop", "/api/reset-path"])
def test_stop_and_reset_start_a_new_conversation(desk, path):
    desk = desk("How far?", "Hello.")
    desk.send("go forward")
    assert desk.finished()
    desk.page.post(path)
    desk.send("20 cm")
    assert desk.finished()
    assert len(desk.claude.requests[1]["messages"]) == 1


# ---- STOP, and leaving the page ---------------------------------------------------------

def test_stop_cancels_the_rest_of_the_plan(desk):
    desk = desk(("forward", {"cm": 50}), ("turn", {"degrees": 90}), "Done.", "Hello.", speed=20)
    desk.send()
    assert wait_until(lambda: desk.simulator.status()["y"] > 1)
    assert desk.page.post("/api/stop").json["ok"]
    assert desk.finished()
    assert desk.simulator.status()["y"] < 50 and desk.simulator.status()["heading"] == 0
    assert ("manual", "Stop. The rest of the plan is cancelled.") in desk.log()
    assert len(desk.claude.requests) == 1
    assert desk.send("hello").json["ok"]  # and it is ready for the next one
    assert desk.finished()


@pytest.mark.parametrize("leave", [
    ("/api/stop", None), ("/api/bye", None), ("/api/hello", None),
])
def test_leaving_while_a_move_waits_means_it_never_happens(desk, leave):
    desk = desk(("forward", {"cm": 30}), "Done.", mode="real")
    desk.send()
    desk.question()
    desk.page.post(*leave)
    assert desk.finished()
    assert not any(call.startswith("forward") for call in desk.real.calls)
    assert "stop" in desk.real.calls and desk.control.question is None


def test_a_quiet_page_cancels_the_plan(desk, monkeypatch):
    desk = desk("Done.", slow=0.5)
    desk.send()
    monkeypatch.setattr(app_module, "PAGE_TIMEOUT", 0)
    desk.control.check()
    assert desk.finished()
    assert desk.log()[-1] == ("error", "The page went quiet, so the plan was cancelled")


# ---- our own mini model ---------------------------------------------------------------------

def test_the_mini_model_drives_without_claude_or_a_key(desk):
    desk = desk(mini=["f30 r90"])
    desk.control.make_client = app_module.make_client  # would fail without a key
    assert desk.status()["driver"] == "mini"
    assert desk.send("go forward 30 cm, then turn right").json["ok"]
    assert desk.finished()
    assert desk.log() == [
        ("instruction", "go forward 30 cm, then turn right"), ("plan", "f30 r90"),
        ("command", "forward(30)"), ("result", "Forward 30 cm."),
        ("command", "turn(90)"), ("result", "Right 90°."),
        ("model", "Done."),
    ]
    assert (desk.status()["y"], desk.status()["heading"]) == (30, 90)
    assert desk.claude.requests == [] and desk.status()["model"] == "mini-test"
    instruction, plan = desk.file()[1:3]
    assert instruction["model"] == "mini-test" and plan["calls"] == ["forward(30)", "turn(90)"]


@pytest.mark.parametrize("plan, reply", [
    ("?far", "How far should I go? Please type the whole instruction again."),
    ("!do", "I can't do that."),
    ("f30 banana", "Sorry, I got muddled."),
    ("f30 f51", "I can't do that. The distance must be between 1 and 50 cm. You asked for 51 cm."),
    (" ".join(["f10"] * 11), "I can't do that. That is more than 10 moves."),
])
def test_when_the_mini_model_does_not_drive(desk, plan, reply):
    desk = desk(mini=[plan], mode="real")
    desk.send()
    assert desk.finished()
    assert desk.log()[-1] == ("model", reply)
    assert desk.real.calls == []


def test_the_mini_model_is_not_given_more_than_it_can_read(desk):
    desk = desk(mini=[])
    desk.send("go forward 10 cm " * 10)
    assert desk.finished()
    assert desk.mini.read == [] and "120 letters" in desk.log()[-1][1]


def test_each_of_the_mini_models_moves_waits_for_approval(desk):
    desk = desk(mini=["f30 f20"], mode="real")
    desk.send()
    first = desk.question()
    assert first["command"] == "forward(30)" and desk.real.calls == []
    desk.page.post("/api/answer", {"id": first["id"], "allowed": True})
    assert wait_until(lambda: (desk.status()["question"] or first)["id"] != first["id"])
    assert desk.real.calls == ["forward(30.0)"]
    desk.page.post("/api/answer", {"id": desk.question()["id"], "allowed": True})
    assert desk.finished()
    assert desk.real.calls == ["forward(30.0)", "forward(20.0)"]


def test_saying_no_drops_the_rest_of_the_mini_models_plan(desk):
    desk = desk(mini=["f30 r90 f30"], mode="real")
    desk.send()
    desk.page.post("/api/answer", {"id": desk.question()["id"], "allowed": False})
    assert desk.finished()
    assert desk.real.calls == []
    assert desk.log()[-2:] == [
        ("result", "Not approved, so nothing moved."),
        ("model", "I stopped there and dropped the rest of the plan."),
    ]


def test_a_move_cut_short_drops_the_rest_of_the_mini_models_plan(desk):
    desk = desk(mini=["f30 r90"], mode="real")
    desk.control.approve_moves = False

    def blocked(cm, still_wanted=None):
        desk.real.calls.append("forward")
        return MoveResult("forward(30)", False, 12, "Forward 12 cm, then something was too close")
    desk.real.forward = blocked
    desk.send()
    assert desk.finished()
    assert desk.real.calls == ["forward"]  # and never the turn
    assert desk.log()[-1] == ("model", "I stopped there and dropped the rest of the plan.")


def test_stop_cancels_the_rest_of_the_mini_models_plan(desk):
    desk = desk(mini=["f50 r90"], speed=20)
    desk.send()
    assert wait_until(lambda: desk.simulator.status()["y"] > 1)
    desk.page.post("/api/stop")
    assert desk.finished()
    assert desk.simulator.status()["y"] < 50 and desk.simulator.status()["heading"] == 0


def test_stop_works_while_the_mini_model_is_still_loading(desk):
    desk = desk(mini=["f30"], mode="real")
    desk.control.approve_moves = False
    loading, carry_on = threading.Event(), threading.Event()

    def load():
        loading.set()
        carry_on.wait(5)
        return desk.mini, {"name": "mini-test"}
    desk.control.load_mini = load
    sending = threading.Thread(target=desk.send)
    sending.start()
    assert loading.wait(5)
    assert desk.page.post("/api/stop").json["ok"]
    carry_on.set()
    sending.join()
    assert desk.finished()
    assert desk.real.calls == ["stop"]


def test_no_mini_model_is_explained(desk):
    desk = desk(mini=[])

    def load():
        raise NoMiniModel("The mini model needs PyTorch: pip install -r requirements-mini.txt")
    desk.control.load_mini = load
    answer = desk.send()
    assert answer.status_code == 400 and "requirements-mini.txt" in str(answer.json["help"]["steps"])
    assert desk.control.doing is None
    desk.control.warm_up()  # must not crash either


def test_the_model_cannot_be_changed_while_it_drives(desk):
    desk = desk(mini=["f50"], speed=20)
    desk.send()
    assert desk.page.post("/api/driver", {"driver": "claude"}).status_code == 409
    desk.page.post("/api/stop")
    assert desk.finished()
    assert desk.page.post("/api/driver", {"driver": "claude"}).json["ok"]
    assert desk.page.post("/api/driver", {"driver": "gpt"}).status_code == 400
    assert desk.status()["driver"] == "claude"


def test_changing_the_model_starts_a_new_conversation(desk):
    desk = desk("How far?", "Hello.")
    desk.send("go forward")
    assert desk.finished()
    for driver in ("mini", "claude"):
        desk.page.post("/api/driver", {"driver": driver})
    desk.send("20 cm")
    assert desk.finished()
    assert len(desk.claude.requests[1]["messages"]) == 1


# ---- when things go wrong -----------------------------------------------------------------

@pytest.mark.parametrize("code, words", [
    (401, "did not accept your API key"), (402, "no credit"), (403, "not allowed"),
    (404, "no model with that name"), (429, "Too many requests"), (529, "busy"), (400, "the reason"),
])
def test_api_errors_are_explained(desk, code, words):
    desk = desk(("forward", {"cm": 10}), code)
    desk.send()
    assert desk.finished()
    kind, text = desk.log()[-1]
    assert kind == "error" and words in text


def test_any_problem_stops_the_motors(desk):
    desk = desk(500, mode="real")
    desk.send()
    assert desk.finished()
    assert desk.real.calls == ["stop"]


# ---- your API key -----------------------------------------------------------------------------

@pytest.fixture
def key(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "KEY_FILE", tmp_path / "none.env")

    def use(value):
        monkeypatch.setenv("ANTHROPIC_API_KEY", value)
    use("")
    return use


@pytest.mark.parametrize("value", ["", "sk-pretend key", "sk-pretend\u201dkey", "sk-pretend\nkey"])
def test_a_missing_or_broken_key_is_explained_but_never_shown(desk, key, value, caplog):
    key(value)
    desk = desk()
    desk.control.make_client = app_module.make_client
    answer = desk.send()
    assert answer.status_code == 400 and "key" in answer.json["help"]["title"]
    assert "pretend" not in answer.text + caplog.text + json.dumps(desk.file())
    assert desk.control.doing is None


def test_the_key_goes_to_anthropic_and_nowhere_else(desk, key, caplog):
    caplog.set_level("DEBUG")
    key("sk-pretend-key")
    desk = desk(401)
    assert app_module.make_client().api_key == "sk-pretend-key"
    desk.claude.client.api_key = "sk-pretend-key"
    desk.send()
    assert desk.finished()
    assert desk.claude.headers[0]["authorization"] == "Bearer sk-pretend-key"
    everything = json.dumps(desk.status()) + caplog.text + json.dumps(desk.file())
    assert "sk-pretend-key" not in everything
