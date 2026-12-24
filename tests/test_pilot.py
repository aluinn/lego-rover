"""The language model loop. Uses a pretend Claude API, so no key is needed."""

import threading

import anthropic
import pytest

from conftest import wait_until
from fake_claude import FakeClaude
from pilot import INSTRUCTIONS, MAX_REPLIES, MOVES, TOOLS, Cancelled, Pilot, PilotError
from safety import MAX_MOVES, MoveResult, SafeRover
from sim import SimRover


class Flight:
    """A pilot, a fast simulator, and a record of everything that happened."""

    def __init__(self, *replies, rover=None, slow=0, allow=lambda command, words: True):
        self.rover = rover or SimRover(cm_per_second=2000, degrees_per_second=20000)
        self.rover.connect()
        self.claude = FakeClaude(*replies, slow=slow)
        self.pilot = Pilot(self.rover)
        self.told = []
        self.allow = allow
        self.stop = threading.Event()

    def follow(self, instruction="go"):
        return self.pilot.follow(
            instruction, self.claude.client, "a-model",
            tell=lambda kind, text, **details: self.told.append((kind, text)),
            may_move=self.allow, cancelled=self.stop.is_set,
        )

    @property
    def pose(self):
        status = self.rover.status()
        return status["x"], status["y"], status["heading"]


# ---- following an instruction -----------------------------------------------------

def test_forward_then_right():
    flight = Flight(("forward", {"cm": 30}), ("turn", {"degrees": 90}), "I went forward and turned right.")
    assert flight.follow("go forward 30 cm, then turn right") == "I went forward and turned right."
    assert flight.pose == (0, 30, 90)
    assert flight.told == [
        ("command", "forward(30)"), ("result", "Forward 30 cm."),
        ("command", "turn(90)"), ("result", "Right 90°."),
        ("model", "I went forward and turned right."),
    ]


def test_it_counts_the_tokens_of_every_reply():
    flight = Flight(("forward", {"cm": 30}), "Done.", "Hello.")
    flight.follow()
    assert flight.pilot.tokens == {"input": 200, "output": 40}
    flight.follow()
    assert flight.pilot.tokens == {"input": 100, "output": 20}


def test_each_result_goes_back_before_the_next_move():
    flight = Flight(("forward", {"cm": 30}), ("backward", {"cm": 10}), "Done.")
    flight.follow()
    counts = [len(request["messages"]) for request in flight.claude.requests]
    assert counts == [1, 3, 5]  # one more tool call and one more result each time
    assert flight.claude.results() == [("Forward 30 cm.", False), ("Backward 10 cm.", False)]


def test_what_is_sent_to_the_api():
    flight = Flight(("status", {}), "Done.")
    flight.follow("where are you?")
    first, second = flight.claude.requests
    assert first["model"] == "a-model" and first["system"] == INSTRUCTIONS
    assert first["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
    assert first["messages"] == [{"role": "user", "content": "where are you?"}]
    # The model's thinking goes back exactly as it came, or the API refuses it.
    assert second["messages"][1]["content"][0] == {
        "type": "thinking", "thinking": "", "signature": "signature-1",
    }
    assert "temperature" not in first and "thinking" not in first  # this model refuses both


def test_the_tools_match_the_rover():
    names = {tool["name"] for tool in TOOLS}
    assert names == {"forward", "backward", "turn", "stop", "read_distance", "status"}
    assert all(callable(getattr(SafeRover, name, None) or getattr(SimRover, name)) for name in names)
    assert set(MOVES) <= names
    for tool in TOOLS:
        assert tool["strict"] is True and tool["input_schema"]["additionalProperties"] is False


def test_only_one_tool_runs_at_a_time():
    calls = [{"type": "tool_use", "id": f"t{n}", "name": "forward", "input": {"cm": 10}} for n in (1, 2)]
    flight = Flight({"stop_reason": "tool_use", "content": calls}, "Done.")
    flight.follow()
    assert flight.pose == (0, 10, 0)
    assert flight.claude.results() == [
        ("Forward 10 cm.", False), ("Not run. Call one tool at a time.", True),
    ]


def test_tools_that_do_not_move():
    flight = Flight(("status", {}), ("read_distance", {}), ("stop", {}), "Done.")
    flight.follow()
    (status, _), (distance, _), (stopped, _) = flight.claude.results()
    assert '"heading_degrees": 0.0' in status and '"battery_percent": null' in status
    assert distance == "No distance sensor is attached."
    assert stopped == "The motors are stopped."
    assert flight.pose == (0, 0, 0)


# ---- the limits hold, whatever the model asks for ------------------------------------

@pytest.mark.parametrize("name, inputs", [
    ("forward", {"cm": 51}), ("forward", {"cm": 0}), ("forward", {"cm": -20}), ("forward", {"cm": "far"}),
    ("forward", {}), ("forward", {"degrees": 20}), ("backward", {"cm": 1e9}),
    ("turn", {"degrees": 181}), ("turn", {"degrees": 0}), ("fly", {"cm": 10}), ("connect", {}),
])
def test_bad_requests_move_nothing_and_explain_why(name, inputs):
    asked = []
    flight = Flight((name, inputs), "Sorry.", allow=lambda command, words: asked.append(command) or True)
    flight.follow()
    ((text, failed),) = flight.claude.results()
    assert failed and text.endswith("Nothing moved.")
    assert flight.pose == (0, 0, 0)
    assert asked == []  # you are never asked to approve something impossible


def test_no_more_than_ten_moves():
    flight = Flight(*[("forward", {"cm": 1})] * (MAX_MOVES + 2), "That is all I can do.")
    flight.follow()
    assert flight.pose == (0, MAX_MOVES, 0)
    assert [failed for text, failed in flight.claude.results()] == [False] * MAX_MOVES + [True] * 2


def test_each_instruction_gets_its_own_ten_moves():
    flight = Flight(*[("forward", {"cm": 1})] * MAX_MOVES, "Done.", ("forward", {"cm": 1}), "Done.")
    flight.follow()
    flight.follow()
    assert flight.pose == (0, MAX_MOVES + 1, 0)


def test_a_model_that_never_finishes_is_stopped():
    flight = Flight(*[("status", {})] * (MAX_REPLIES + 5))
    with pytest.raises(PilotError, match="circles"):
        flight.follow()
    assert len(flight.claude.requests) == MAX_REPLIES


def test_the_model_is_told_when_something_is_in_the_way():
    class SimWithWall(SimRover):
        def read_distance(self):
            return 6
    flight = Flight(("forward", {"cm": 20}), "Something is in the way.", rover=SimWithWall())
    flight.follow()
    ((text, failed),) = flight.claude.results()
    assert failed and "6 cm ahead" in text and flight.pose == (0, 0, 0)


# ---- approving moves -----------------------------------------------------------------

def test_moves_are_explained_in_words():
    asked = []
    flight = Flight(("backward", {"cm": 12.5}), ("turn", {"degrees": -90}), ("turn", {"degrees": 45}), "Done.",
                    allow=lambda command, words: asked.append((command, words)) or True)
    flight.follow()
    assert asked == [
        ("backward(12.5)", "Go backward 12.5 cm"), ("turn(-90)", "Turn left 90°"), ("turn(45)", "Turn right 45°"),
    ]


def test_saying_no_means_nothing_moves():
    asked = []
    flight = Flight(("forward", {"cm": 30}), "What would you like instead?",
                    allow=lambda command, words: asked.append(command))  # append returns None, which is not a yes
    flight.follow()
    assert asked == ["forward(30)"] and flight.pose == (0, 0, 0)
    ((text, failed),) = flight.claude.results()
    assert failed and "Not approved" in text


# ---- STOP ------------------------------------------------------------------------------

def run_until_cancelled(flight, when):
    """Follow an instruction, and press STOP once when() is true."""
    caught = []

    def work():
        try:
            flight.follow()
        except Cancelled as error:
            caught.append(error)
    thread = threading.Thread(target=work)
    thread.start()
    assert wait_until(when)
    flight.stop.set()
    flight.rover.stop()
    thread.join(timeout=1)
    assert caught and not thread.is_alive()


def test_stop_during_a_move_cancels_the_rest():
    flight = Flight(("forward", {"cm": 50}), ("turn", {"degrees": 90}), "Done.",
                    rover=SimRover(cm_per_second=20))
    run_until_cancelled(flight, lambda: flight.rover.status()["y"] > 1)
    assert 0 < flight.pose[1] < 50 and flight.pose[2] == 0
    assert len(flight.claude.requests) == 1  # the model was not asked again


def test_stop_while_the_model_is_thinking_does_not_wait_for_it():
    flight = Flight(("forward", {"cm": 50}), slow=3)
    run_until_cancelled(flight, lambda: flight.claude.requests)
    assert flight.pose == (0, 0, 0)


def test_stop_between_the_yes_and_the_move():
    flight = Flight(("forward", {"cm": 50}))

    def yes_then_stop(command, words):
        flight.stop.set()
        flight.rover.stop()
        return True
    flight.allow = yes_then_stop
    with pytest.raises(Cancelled):
        flight.follow()
    assert flight.pose == (0, 0, 0)


# ---- remembering, and forgetting ----------------------------------------------------------

def test_you_can_answer_a_question():
    flight = Flight("How far?", ("forward", {"cm": 20}), "Done.")
    flight.follow("go forward")
    flight.follow("20 cm")
    said = [message["content"] for message in flight.claude.requests[1]["messages"]]
    assert said[0] == "go forward" and said[1][1]["text"] == "How far?" and said[2] == "20 cm"
    assert flight.pose == (0, 20, 0)


def test_a_cancelled_plan_is_forgotten():
    flight = Flight(("forward", {"cm": 50}), "Hello.", rover=SimRover(cm_per_second=20))
    run_until_cancelled(flight, lambda: flight.rover.status()["y"] > 1)
    flight.stop.clear()
    flight.follow("hello")
    assert flight.claude.requests[-1]["messages"] == [{"role": "user", "content": "hello"}]


# ---- when things go wrong ------------------------------------------------------------------

@pytest.mark.parametrize("reason", ["refusal", "max_tokens", "schema_enforcement_failed", "something_new"])
def test_a_reply_that_did_not_finish_properly_runs_nothing(reason):
    call = {"type": "tool_use", "id": "t1", "name": "forward", "input": {"cm": 30}}
    flight = Flight({"stop_reason": reason, "content": [call]})
    with pytest.raises(PilotError):
        flight.follow()
    assert flight.pose == (0, 0, 0)


def test_api_errors_are_passed_on_and_the_plan_is_forgotten():
    flight = Flight(("forward", {"cm": 10}), 401, "Hello.")
    with pytest.raises(anthropic.AuthenticationError):
        flight.follow()
    flight.follow("hello")
    assert len(flight.claude.requests[-1]["messages"]) == 1


def test_losing_the_rover_ends_the_plan():
    class Dropping(SimRover):
        def forward(self, cm, still_wanted=None):
            self._connection = "lost"
            return MoveResult("forward(30)", False, None, "Forward an unknown amount", True, True)
    flight = Flight(("forward", {"cm": 30}), ("forward", {"cm": 30}), rover=Dropping())
    with pytest.raises(PilotError, match="Switch the hub off"):
        flight.follow()
    assert len(flight.claude.requests) == 1
