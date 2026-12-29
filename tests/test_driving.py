"""The real Rover class driving a fake hub. No Bluetooth is used."""

import threading

import pytest

from driving import safety
from conftest import wait_until
from fake_hub import FakeHub, install
from pylgbst.messages import DevTypes
from driving.rover import Rover
from driving.safety import MoveRefused

SENSOR_ON_C = {0x02: DevTypes.VISION_SENSOR}


@pytest.fixture
def make_rover(monkeypatch):
    """Returns a function that builds a rover connected to a fake hub."""
    rovers = []

    def build(settings=None, **hub_settings):
        hub = FakeHub(**hub_settings)
        install(monkeypatch, hub)
        rover = Rover()
        rover.settings.update(settings or {})
        rovers.append(rover)
        rover.connect()
        if hub.plugged_in:
            assert wait_until(lambda: rover.status()["distance"]["cm"] is not None)
        hub.received.clear()
        return rover, hub

    yield build
    for rover in rovers:
        try:
            rover.disconnect()
        except Exception:
            pass


def motor_orders(hub):
    """The (degrees, speed A, speed B) of every order to turn the motors."""
    def signed(n):
        return n - 256 if n > 127 else n
    return [
        (int.from_bytes(m[6:10], "little"), signed(m[10]), signed(m[11]))
        for m in hub.received if m[2] == 0x81 and m[3] == 0x10 and m[5] == 0x0C
    ]


# ---- turning centimetres and degrees into wheel turns -----------------------------

def test_forward_turns_both_wheels_the_same_way(make_rover):
    rover, hub = make_rover({"cm_per_wheel_turn": 10})
    result = rover.forward(30)
    assert result.finished and result.moved == 30
    assert motor_orders(hub) == [(1080, 30, 30)]  # three turns of the wheels


def test_backward(make_rover):
    rover, hub = make_rover({"cm_per_wheel_turn": 10})
    rover.backward(5)
    assert motor_orders(hub) == [(180, -30, -30)]


def test_turning_right_and_left(make_rover):
    rover, hub = make_rover({"degrees_per_wheel_turn": 90})
    rover.turn(90)
    rover.turn(-45)
    assert motor_orders(hub) == [(360, 30, -30), (180, -30, 30)]


@pytest.mark.parametrize("settings, forward, right", [
    ({"reverse_a": True}, (-30, 30), (-30, -30)),
    ({"reverse_b": True}, (30, -30), (30, 30)),
    ({"reverse_a": True, "reverse_b": True}, (-30, -30), (-30, 30)),
    ({"left_motor": "B"}, (30, 30), (-30, 30)),
])
def test_reversed_and_swapped_motors(make_rover, settings, forward, right):
    rover, hub = make_rover(settings)
    rover.forward(10)
    rover.turn(90)
    assert [order[1:] for order in motor_orders(hub)] == [forward, right]


def test_never_faster_than_the_limit(make_rover):
    rover, hub = make_rover({"speed": 90})
    result = rover.forward(10)
    assert motor_orders(hub) == [] and result.problem


# ---- following a move ----------------------------------------------------------------

def test_the_map_follows_the_wheels(make_rover):
    rover, hub = make_rover()
    rover.turn(90)
    rover.forward(20)
    status = rover.status()
    assert (status["x"], status["y"], status["heading"]) == (20, 0, 90)


def test_an_early_stop_is_measured_from_the_wheels(make_rover):
    rover, hub = make_rover({"cm_per_wheel_turn": 10})
    hub.degrees_per_second = 1000
    results = []
    thread = threading.Thread(target=lambda: results.append(rover.forward(50)))
    thread.start()
    assert wait_until(lambda: rover.status()["y"] > 5)
    rover.stop()
    thread.join(timeout=2)
    really_moved = (hub.angles[0x00] - 1000) / 360 * 10
    assert not results[0].finished
    assert results[0].moved == pytest.approx(really_moved, abs=0.2)
    assert 5 < really_moved < 50


def test_a_move_right_after_a_stop_is_still_supervised(make_rover):
    rover, hub = make_rover()
    for _ in range(5):
        rover.stop()
        assert rover.forward(20).finished
        assert hub.turning is None or hub.turning.done()


def test_a_late_report_about_a_stop_does_not_end_the_next_move(make_rover):
    rover, hub = make_rover({"cm_per_wheel_turn": 10})
    hub.degrees_per_second = 3000
    hub.repeat_brake_report = 0.03  # seconds
    rover.stop()
    before = hub.angles[0x00]
    assert rover.forward(20).finished
    assert hub.angles[0x00] - before > 680  # of 720, so it watched the whole move


def test_reports_about_several_ports_at_once_are_understood(make_rover):
    rover, hub = make_rover()
    hub.joined_reports = True
    assert rover.forward(20).finished


def test_stuck_wheels_time_out_and_brake(make_rover, monkeypatch):
    monkeypatch.setattr(safety, "BASE_SECONDS", 0.2)
    monkeypatch.setattr(safety, "EXTRA_SECONDS", 0)
    rover, hub = make_rover()
    hub.stuck = True
    result = rover.forward(20)
    assert result.problem and "too long" in result.message and result.moved == 0
    assert any(m[2] == 0x81 and m[5] == 0x02 for m in hub.received)  # the brake


def test_bluetooth_dropping_during_a_move(make_rover):
    rover, hub = make_rover()
    hub.degrees_per_second = 500
    results = []
    thread = threading.Thread(target=lambda: results.append(rover.forward(50)))
    thread.start()
    assert wait_until(lambda: rover.status()["moving"])
    hub.drop()
    thread.join(timeout=2)
    assert results[0].problem and results[0].danger
    assert results[0].moved is None                         # we cannot know
    assert rover.status()["position_known"] is False
    assert rover.status()["connection"] == "lost"


# ---- the distance sensor --------------------------------------------------------------

def test_no_sensor(make_rover):
    rover, hub = make_rover()
    assert rover.read_distance() is None
    assert rover.status()["distance"] == {
        "attached": False, "cm": None, "far": False, "too_close": False,
    }


@pytest.mark.parametrize("port", [0x02, 0x03])
def test_live_distance_from_either_port(make_rover, port):
    rover, hub = make_rover(plugged_in={port: DevTypes.VISION_SENSOR})
    assert rover.status()["distance"]["far"] is True
    hub.set_distance(5)
    assert wait_until(lambda: rover.status()["distance"]["cm"] == 13)
    assert rover.status()["distance"] == {"attached": True, "cm": 13, "far": False, "too_close": False}
    hub.set_distance(3)
    assert wait_until(lambda: rover.status()["distance"]["too_close"])


def test_refuses_forward_when_something_is_close(make_rover):
    rover, hub = make_rover(plugged_in=SENSOR_ON_C)
    hub.set_distance(2)
    assert wait_until(lambda: rover.status()["distance"]["cm"] == 5)
    with pytest.raises(MoveRefused, match="5 cm ahead"):
        rover.forward(10)
    assert motor_orders(hub) == []


def test_brakes_when_something_appears_during_a_move(make_rover):
    rover, hub = make_rover(plugged_in=SENSOR_ON_C)
    hub.degrees_per_second = 500
    results = []
    thread = threading.Thread(target=lambda: results.append(rover.forward(50)))
    thread.start()
    assert wait_until(lambda: rover.status()["y"] > 1)
    hub.set_distance(3)
    thread.join(timeout=2)
    assert "8 cm ahead" in results[0].message and results[0].moved < 50


def test_a_sensor_plugged_in_later_is_noticed(make_rover):
    rover, hub = make_rover()
    hub.plugged_in = SENSOR_ON_C
    hub.attach(0x02, DevTypes.VISION_SENSOR)
    assert wait_until(lambda: rover.status()["distance"]["cm"] is not None)
    hub.detach(0x02)
    assert wait_until(lambda: rover.read_distance() is None)
