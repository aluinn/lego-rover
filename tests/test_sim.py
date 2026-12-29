"""The simulated rover."""

import pytest

from driving import sim
from driving.rover import Rover
from driving.sim import SimRover


@pytest.fixture
def rover():
    rover = SimRover(cm_per_second=2000, degrees_per_second=20000)
    rover.connect()
    return rover


def pose(rover):
    status = rover.status()
    return status["x"], status["y"], status["heading"]


def test_starts_disconnected_at_the_origin():
    rover = SimRover()
    assert rover.status()["connection"] == "disconnected"
    assert pose(rover) == (0, 0, 0)


def test_never_invents_a_battery_a_sensor_or_extra_parts(rover):
    status = rover.status()
    assert status["battery"] is None
    assert status["distance"]["attached"] is False and rover.read_distance() is None
    assert status["devices"]["C"] is None and status["devices"]["D"] is None


def test_forward_goes_up_the_map(rover):
    result = rover.forward(30)
    assert result.finished and result.moved == 30
    assert pose(rover) == (0, 30, 0)


def test_backward_goes_down_the_map(rover):
    rover.backward(20)
    assert pose(rover) == (0, -20, 0)


def test_turning_right_then_driving_goes_right(rover):
    rover.turn(90)
    rover.forward(10)
    assert pose(rover) == (10, 0, 90)


def test_turning_left_then_driving_goes_left(rover):
    rover.turn(-90)
    rover.forward(10)
    assert pose(rover) == (-10, 0, 270)


def test_a_square_ends_where_it_started(rover):
    for _ in range(4):
        rover.forward(25)
        rover.turn(90)
    x, y, heading = pose(rover)
    assert abs(x) < 0.1 and abs(y) < 0.1 and heading == 0
    assert len(rover.status()["path"]) == 5


def test_reset_path(rover):
    rover.forward(10)
    rover.reset_path()
    assert pose(rover) == (0, 0, 0) and rover.status()["path"] == [(0, 0)]


def test_blink_needs_a_connection():
    with pytest.raises(ConnectionError):
        SimRover().blink_light()


def test_blink_leaves_the_light_on(rover, monkeypatch):
    monkeypatch.setattr(sim, "BLINK_SECONDS", 0)
    rover.blink_light()
    assert rover.status()["light_on"] is True


def test_has_the_same_methods_as_the_real_rover():
    def methods(cls):
        return {name for name in dir(cls) if not name.startswith("_")}
    assert methods(SimRover) == methods(Rover)
    assert {"forward", "backward", "turn", "stop", "read_distance", "status"} <= methods(Rover)


def test_reports_the_same_things_as_the_real_rover():
    real, simulated = Rover().status(), SimRover().status()
    assert set(real) == set(simulated)
    assert set(real["distance"]) == set(simulated["distance"])
