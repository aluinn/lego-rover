"""The simulated rover."""

import pytest

import sim
from rover import Rover
from sim import SimRover


def test_starts_disconnected_at_the_origin():
    status = SimRover().status()
    assert status["connection"] == "disconnected"
    assert (status["x"], status["y"], status["heading"]) == (0, 0, 0)


def test_never_invents_a_battery_or_extra_parts():
    rover = SimRover()
    rover.connect()
    status = rover.status()
    assert status["battery"] is None
    assert status["devices"]["C"] is None and status["devices"]["D"] is None


def test_blink_needs_a_connection():
    with pytest.raises(ConnectionError):
        SimRover().blink_light()


def test_blink_leaves_the_light_on(monkeypatch):
    monkeypatch.setattr(sim, "BLINK_SECONDS", 0)
    rover = SimRover()
    rover.connect()
    rover.blink_light()
    assert rover.status()["light_on"] is True


def test_has_the_same_methods_as_the_real_rover():
    def methods(cls):
        return {name for name in vars(cls) if not name.startswith("_")}
    assert methods(SimRover) == methods(Rover)


def test_reports_the_same_things_as_the_real_rover():
    assert set(Rover().status()) <= set(SimRover().status())
