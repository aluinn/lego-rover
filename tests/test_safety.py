"""The limits, and the rules every move must follow. Uses the simulator."""

import math
import threading
import time

import pytest

from driving import safety
from conftest import wait_until
from driving.safety import MoveRefused, SensorNotReady, check_cm, check_degrees, check_speed
from driving.sim import SimRover


def make_rover(**settings):
    rover = SimRover(**{"cm_per_second": 1000, "degrees_per_second": 5000, **settings})
    rover.connect()
    return rover


def in_background(work):
    """Run a move on another thread. Returns the thread and a list for its result."""
    results = []
    thread = threading.Thread(target=lambda: results.append(work()))
    thread.start()
    return thread, results


# ---- values -------------------------------------------------------------------

def test_the_limits_are_the_agreed_ones():
    assert (safety.MAX_CM, safety.MAX_DEGREES, safety.MAX_SPEED, safety.MAX_MOVES) == (50, 180, 40, 10)


@pytest.mark.parametrize("cm", [1, 30, 49.5, 50])
def test_good_distances(cm):
    assert check_cm(cm) == cm


BAD_NUMBERS = [
    None, "30", "", True, [30], math.nan, math.inf, -math.inf,
    pytest.param(10**400, id="huge"),
]


@pytest.mark.parametrize("cm", [0, 0.5, -10, 50.1, 5000, *BAD_NUMBERS])
def test_bad_distances(cm):
    with pytest.raises(MoveRefused):
        check_cm(cm)


@pytest.mark.parametrize("degrees", [1, -1, 90, -90, 180, -180])
def test_good_turns(degrees):
    assert check_degrees(degrees) == degrees


@pytest.mark.parametrize("degrees", [0, 0.5, 180.1, -181, 360, *BAD_NUMBERS])
def test_bad_turns(degrees):
    with pytest.raises(MoveRefused):
        check_degrees(degrees)


@pytest.mark.parametrize("percent", [0, 41, 100, -40, *BAD_NUMBERS])
def test_bad_speeds(percent):
    with pytest.raises(MoveRefused):
        check_speed(percent)


@pytest.mark.parametrize("move", [
    lambda rover: rover.forward(51), lambda rover: rover.backward(51),
    lambda rover: rover.turn(181), lambda rover: rover.forward("far"),
    lambda rover: rover.hold("sideways", lambda: True),
])
def test_a_refused_move_moves_nothing(move):
    rover = make_rover()
    with pytest.raises(MoveRefused):
        move(rover)
    assert (rover.status()["x"], rover.status()["y"], rover.status()["heading"]) == (0, 0, 0)


def test_no_moves_unless_connected():
    with pytest.raises(MoveRefused):
        SimRover().forward(10)


# ---- one move at a time, and STOP -----------------------------------------------

def test_only_one_move_at_a_time():
    rover = make_rover(cm_per_second=20)
    thread, results = in_background(lambda: rover.forward(50))
    assert wait_until(lambda: rover.status()["moving"])
    with pytest.raises(MoveRefused):
        rover.turn(90)
    rover.stop()
    thread.join()


def test_stop_cuts_a_move_short():
    rover = make_rover(cm_per_second=20)
    thread, results = in_background(lambda: rover.forward(50))
    assert wait_until(lambda: rover.status()["y"] > 1)
    rover.stop()
    thread.join(timeout=1)
    result = results[0]
    assert not result.finished and 0 < result.moved < 50
    assert "STOP" in result.message
    y = rover.status()["y"]
    time.sleep(0.05)
    assert rover.status()["y"] == y  # it really has stopped


def test_a_stop_as_the_move_starts_is_not_missed():
    rover = make_rover(cm_per_second=20)
    begin = rover._begin

    def stop_then_begin(kind, amount):
        rover.stop()  # the stop is sent just before the motors start
        begin(kind, amount)
    rover._begin = stop_then_begin
    assert rover.forward(50).moved < 5


def test_hold_moves_until_released():
    rover = make_rover(cm_per_second=20)
    held = threading.Event()
    held.set()
    thread, results = in_background(lambda: rover.hold("forward", held.is_set))
    assert wait_until(lambda: rover.status()["y"] > 1)
    held.clear()
    thread.join(timeout=1)
    assert 0 < results[0].moved < 50 and not results[0].problem


def test_hold_still_obeys_the_limits():
    rover = make_rover()
    assert rover.hold("forward", lambda: True).moved == safety.MAX_CM
    assert rover.hold("left", lambda: True).moved == -safety.MAX_DEGREES


def test_a_stuck_move_times_out(monkeypatch):
    monkeypatch.setattr(safety, "BASE_SECONDS", 0.05)
    monkeypatch.setattr(safety, "EXTRA_SECONDS", 0.05)
    rover = make_rover(cm_per_second=1)
    result = rover.forward(50)
    assert not result.finished and result.problem and "too long" in result.message


def test_an_error_during_a_move_brakes():
    rover = make_rover(cm_per_second=20)
    brakes = []
    rover._brake = lambda: brakes.append(True)

    def broken():
        raise OSError("boom")
    rover._finished = broken
    result = rover.forward(50)
    assert brakes and result.problem and "boom" in result.message


def test_a_brake_that_fails_is_reported_as_danger():
    rover = make_rover(cm_per_second=20)

    def broken():
        raise TimeoutError("no answer")
    rover._brake = broken
    result = rover.hold("forward", lambda: not rover.status()["moving"])  # let go once it moves
    assert result.danger and result.problem


def test_losing_the_connection_ends_the_move():
    rover = make_rover(cm_per_second=20)
    thread, results = in_background(lambda: rover.forward(50))
    assert wait_until(lambda: rover.status()["moving"])
    rover._connection = "lost"
    thread.join(timeout=1)
    assert "Bluetooth" in results[0].message and results[0].problem


# ---- the distance sensor ----------------------------------------------------------

class SimWithWall(SimRover):
    """A simulator with a wall, only for these tests."""
    wall = 40

    def read_distance(self):
        return self.wall - self.status()["y"]


def with_wall(wall, speed=100):
    rover = SimWithWall(cm_per_second=speed, degrees_per_second=5000)
    rover.wall = wall
    rover.connect()
    return rover


def test_refuses_to_go_forward_when_too_close():
    rover = with_wall(9)
    with pytest.raises(MoveRefused, match="9 cm ahead"):
        rover.forward(5)
    assert rover.status()["y"] == 0


def test_can_still_back_away_and_turn_when_too_close():
    rover = with_wall(9)
    assert rover.backward(5).finished
    assert rover.turn(90).finished


def test_stops_during_a_move_when_something_is_close():
    rover = with_wall(40)
    result = rover.forward(50)
    assert not result.finished and result.problem
    assert 29 < result.moved < 38


def test_refuses_to_go_forward_until_the_sensor_has_a_reading():
    rover = make_rover()

    def not_ready():
        raise SensorNotReady("not yet")
    rover.read_distance = not_ready
    with pytest.raises(MoveRefused):
        rover.forward(5)


def test_stops_if_the_sensor_is_unplugged_during_a_move():
    rover = with_wall(1000, speed=20)
    thread, results = in_background(lambda: rover.forward(50))
    assert wait_until(lambda: rover.status()["moving"])
    rover.read_distance = lambda: None
    thread.join(timeout=1)
    assert "sensor stopped working" in results[0].message


# ---- plans that are called off -------------------------------------------------------

def test_a_move_that_is_not_wanted_never_starts_the_motors():
    rover = make_rover()
    begun = []
    rover._begin = lambda kind, amount: begun.append(amount)
    for move in (rover.forward, rover.backward, rover.turn):
        result = move(20, still_wanted=lambda: False)
        assert result.moved == 0 and not result.finished and "STOP" in result.message
    assert begun == []


def test_a_move_stops_when_it_is_no_longer_wanted():
    rover = make_rover(cm_per_second=20)
    wanted = threading.Event()
    wanted.set()
    thread, results = in_background(lambda: rover.forward(50, still_wanted=wanted.is_set))
    assert wait_until(lambda: rover.status()["y"] > 1)
    wanted.clear()
    thread.join(timeout=1)
    assert 0 < results[0].moved < 50
