"""How a plan from the model is checked and driven. Uses a pretend model, so no PyTorch is needed."""

import threading

import pytest

from conftest import wait_until
from model.pilot import CUT_SHORT, NOT_APPROVED, REPLIES, Cancelled, Pilot, PilotError, read_plan
from driving.safety import MAX_MOVES, MoveResult
from driving.sim import SimRover


class Flight:
    """A pilot, a fast simulator, and a record of everything that happened."""

    def __init__(self, *plans, rover=None, allow=lambda command, words: True):
        self.rover = rover or SimRover(cm_per_second=2000, degrees_per_second=20000)
        self.rover.connect()
        self.pilot = Pilot(self.rover)
        self.plans = list(plans)
        self.read = []
        self.told = []
        self.allow = allow
        self.stop = threading.Event()

    def write(self, sentence):
        """This stands in for the model: it writes the plans it was given, in order."""
        self.read.append(sentence)
        return self.plans.pop(0)

    def follow(self, instruction="go"):
        return self.pilot.follow(
            instruction, self, "a-model",
            tell=lambda kind, text, **details: self.told.append((kind, text)),
            may_move=lambda command, words: self.allow(command, words), cancelled=self.stop.is_set,
        )

    @property
    def pose(self):
        status = self.rover.status()
        return status["x"], status["y"], status["heading"]


# ---- following an instruction -----------------------------------------------------

def test_forward_then_right():
    flight = Flight("f30 r90")
    assert flight.follow("go forward 30 cm, then turn right") == "Done."
    assert flight.read == ["go forward 30 cm, then turn right"]
    assert flight.pose == (0, 30, 90)
    assert flight.told == [
        ("plan", "f30 r90"),
        ("command", "forward(30)"), ("result", "Forward 30 cm."),
        ("command", "turn(90)"), ("result", "Right 90°."),
        ("model", "Done."),
    ]


@pytest.mark.parametrize("code, plan", [
    ("f30 b12.5 r90 l45", [("forward", 30), ("backward", 12.5), ("turn", 90), ("turn", -45)]),
    ("", None), ("f", None), ("30", None), ("x30", None), ("f30r90", None), ("f-30", None),
    ("f30 ?far", None), ("F30", None), ("f1e9", None), ("f30,r90", None),
])
def test_reading_a_plan(code, plan):
    assert read_plan(code) == plan


@pytest.mark.parametrize("code", REPLIES)
def test_questions_and_refusals_move_nothing(code):
    flight = Flight(code)
    assert flight.follow() == REPLIES[code]
    assert flight.pose == (0, 0, 0) and flight.told == [("model", REPLIES[code])]


# ---- the limits hold, whatever the model writes ---------------------------------------

@pytest.mark.parametrize("code", [
    "f51", "f0", "b51", "f999999999", "r181", "l181", "r0", "f30 f51", "f30 r90 b0",
    " ".join(["f1"] * (MAX_MOVES + 1)), "f30 banana", "",
])
def test_a_bad_plan_never_starts(code):
    asked = []
    flight = Flight(code, allow=lambda command, words: asked.append(command) or True)
    reply = flight.follow()
    assert reply.startswith("I can't do that.") or reply == "Sorry, I got muddled."
    assert flight.pose == (0, 0, 0) and "command" not in [kind for kind, _ in flight.told]
    assert asked == []  # you are never asked to approve something impossible


def test_each_instruction_gets_its_own_ten_moves():
    ten = " ".join(["f1"] * MAX_MOVES)
    flight = Flight(ten, ten)
    assert [flight.follow(), flight.follow()] == ["Done.", "Done."]
    assert flight.pose == (0, 2 * MAX_MOVES, 0)


def test_something_in_the_way_ends_the_plan():
    class SimWithWall(SimRover):
        def read_distance(self):
            return 6
    flight = Flight("r90 f20 r90", rover=SimWithWall(degrees_per_second=20000))
    assert flight.follow() == CUT_SHORT
    kind, text = flight.told[-2]
    assert kind == "result" and "6 cm ahead" in text and text.endswith("Nothing moved.")
    assert flight.pose == (0, 0, 90)  # the first turn only


# ---- approving moves -----------------------------------------------------------------

def test_moves_are_explained_in_words():
    asked = []
    Flight("b12.5 l90 r45", allow=lambda command, words: asked.append((command, words)) or True).follow()
    assert asked == [
        ("backward(12.5)", "Go backward 12.5 cm"), ("turn(-90)", "Turn left 90°"), ("turn(45)", "Turn right 45°"),
    ]


def test_saying_no_means_nothing_moves():
    asked = []
    flight = Flight("f30 r90", allow=lambda command, words: asked.append(command))  # append returns None, not a yes
    assert flight.follow() == CUT_SHORT
    assert asked == ["forward(30)"] and flight.pose == (0, 0, 0)
    assert flight.told[-2] == ("result", NOT_APPROVED)


# ---- STOP ------------------------------------------------------------------------------

def test_stop_during_a_move_cancels_the_rest():
    flight = Flight("f50 r90", rover=SimRover(cm_per_second=20))
    caught = []

    def work():
        try:
            flight.follow()
        except Cancelled as error:
            caught.append(error)
    thread = threading.Thread(target=work)
    thread.start()
    assert wait_until(lambda: flight.rover.status()["y"] > 1)
    flight.stop.set()
    flight.rover.stop()
    thread.join(timeout=1)
    assert caught and not thread.is_alive()
    assert 0 < flight.pose[1] < 50 and flight.pose[2] == 0


def test_stop_while_the_model_is_writing():
    flight = Flight()

    def write(sentence):
        flight.stop.set()
        return "f50"
    flight.write = write
    with pytest.raises(Cancelled):
        flight.follow()
    assert flight.pose == (0, 0, 0) and flight.told == []


@pytest.mark.parametrize("answer", [True, False])
def test_stop_while_a_move_waits_for_an_answer(answer):
    flight = Flight("f50")

    def stop_first(command, words):
        flight.stop.set()
        return answer
    flight.allow = stop_first
    with pytest.raises(Cancelled):
        flight.follow()
    assert flight.pose == (0, 0, 0)
    assert flight.told[-1] == ("command", "forward(50)")  # and no result, because nothing was tried


def test_stop_reaches_a_move_that_has_only_just_begun():
    class StopsAtOnce(SimRover):
        def forward(self, cm, still_wanted=None):
            flight.stop.set()  # after the last check in pilot.py
            return super().forward(cm, still_wanted)
    flight = Flight("f50", rover=StopsAtOnce(cm_per_second=20))
    with pytest.raises(Cancelled):
        flight.follow()
    assert flight.pose[1] < 5


# ---- when things go wrong ------------------------------------------------------------------

def test_a_dangerous_move_ends_the_plan():
    class Dropping(SimRover):
        def forward(self, cm, still_wanted=None):
            return MoveResult("forward(30)", False, None, "Forward an unknown amount", True, True)
    flight = Flight("f30 r90", rover=Dropping())
    with pytest.raises(PilotError, match="Switch the hub off"):
        flight.follow()
    assert flight.pose == (0, 0, 0)


def test_losing_the_rover_ends_the_plan():
    class Leaving(SimRover):
        def forward(self, cm, still_wanted=None):
            result = super().forward(cm, still_wanted)
            self.disconnect()
            return result
    flight = Flight("f30 r90", rover=Leaving(cm_per_second=2000))
    with pytest.raises(PilotError, match="no longer connected"):
        flight.follow()
    assert ("command", "turn(90)") not in flight.told
