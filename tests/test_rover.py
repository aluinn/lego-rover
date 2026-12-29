"""The real Rover class, talking to a fake hub. No Bluetooth is used."""

import threading
import time

import pytest
from bleak.exc import BleakBluetoothNotAvailableError, BleakBluetoothNotAvailableReason
from pylgbst.messages import DevTypes

from driving import hub_link
from driving import rover as rover_module
from conftest import wait_until
from fake_hub import FakeHub, install
from driving.hub_link import HubNotFound
from driving.rover import Rover

# length, hub, "motor command", port AB, run now + report, both motors, brake, brake
STOP_BYTES = bytes([0x08, 0x00, 0x81, 0x10, 0x11, 0x02, 127, 127])


@pytest.fixture
def make_rover(monkeypatch):
    """Returns a function that builds a rover connected to a fake hub."""
    rovers = []

    def build(connect=True, **settings):
        hub = FakeHub(**settings)
        install(monkeypatch, hub)
        rover = Rover()
        rovers.append(rover)
        if connect:
            rover.connect()
        return rover, hub

    yield build
    for rover in rovers:
        try:
            rover.disconnect()
        except Exception:
            pass


def test_connects_and_reads_the_battery(make_rover):
    rover, hub = make_rover(battery=64)
    assert rover.status()["connection"] == "connected"
    assert wait_until(lambda: rover.status()["battery"] == 64)


def test_battery_updates_when_the_hub_reports_a_change(make_rover):
    rover, hub = make_rover(battery=64)
    hub.say(0x01, 0x06, 0x06, 41)
    assert wait_until(lambda: rover.status()["battery"] == 41)


def test_nothing_plugged_in_is_reported_as_nothing(make_rover):
    rover, hub = make_rover()
    devices = rover.status()["devices"]
    assert devices["A"] == devices["B"] == "Drive motor"
    assert devices["C"] is None and devices["D"] is None


@pytest.mark.parametrize("sensor_port, motor_port", [("C", "D"), ("D", "C")])
def test_detects_which_port_has_which_part(make_rover, sensor_port, motor_port):
    number = {"C": 0x02, "D": 0x03}
    rover, hub = make_rover(plugged_in={
        number[sensor_port]: DevTypes.VISION_SENSOR,
        number[motor_port]: DevTypes.MOTOR_EXTERNAL_TACHO,
    })
    assert wait_until(lambda: rover.status()["devices"][sensor_port] == "Colour and distance sensor")
    assert wait_until(lambda: rover.status()["devices"][motor_port] == "External motor")


def test_unplugging_a_part_removes_it(make_rover):
    rover, hub = make_rover(plugged_in={0x02: DevTypes.VISION_SENSOR})
    assert wait_until(lambda: rover.status()["devices"]["C"])
    hub.detach(0x02)
    assert wait_until(lambda: rover.status()["devices"]["C"] is None)


def test_blink_changes_the_light(make_rover, monkeypatch):
    monkeypatch.setattr(rover_module, "BLINK_SECONDS", 0)
    rover, hub = make_rover()
    hub.received.clear()
    rover.blink_light()
    colours = [m[-1] for m in hub.received if m[2] == 0x81 and m[3] == 0x32]
    assert colours == [0, 3] * rover_module.BLINKS  # off, blue, off, blue...


def test_connecting_and_blinking_never_drive_a_motor(make_rover, monkeypatch):
    monkeypatch.setattr(rover_module, "BLINK_SECONDS", 0)
    rover, hub = make_rover()
    rover.blink_light()
    motor_commands = [m for m in hub.received if m[2] == 0x81 and m[3] != 0x32]
    assert set(motor_commands) == {STOP_BYTES}


def test_stop_brakes_both_motors_immediately(make_rover):
    rover, hub = make_rover()
    hub.received.clear()
    rover.stop()
    assert hub.received == [STOP_BYTES]


def test_stop_works_while_another_command_is_waiting(make_rover, monkeypatch):
    monkeypatch.setattr(rover_module, "REPLY_TIMEOUT", 1)
    rover, hub = make_rover()
    hub.silent = True  # so the blink is stuck waiting for a reply
    blink = threading.Thread(target=lambda: pytest.raises(TimeoutError, rover.blink_light))
    blink.start()
    time.sleep(0.1)
    hub.received.clear()
    started = time.time()
    rover.stop()
    assert time.time() - started < 0.5
    assert STOP_BYTES in hub.received
    rover.disconnect()
    blink.join(timeout=10)


def test_a_silent_hub_times_out(make_rover, monkeypatch):
    monkeypatch.setattr(rover_module, "REPLY_TIMEOUT", 0.2)
    rover, hub = make_rover()
    hub.silent = True
    with pytest.raises(TimeoutError):
        rover.blink_light()


def test_dropped_bluetooth_is_reported_as_lost(make_rover):
    rover, hub = make_rover()
    hub.drop()
    assert wait_until(lambda: rover.status()["connection"] == "lost")
    assert rover.status()["battery"] is None and rover.status()["devices"] is None
    with pytest.raises(ConnectionError):
        rover.stop()


def test_lost_warning_stays_if_reconnecting_fails(make_rover, monkeypatch):
    monkeypatch.setattr(hub_link, "SCAN_TIMEOUT", 0.1)
    rover, hub = make_rover()
    hub.drop()
    assert wait_until(lambda: rover.status()["connection"] == "lost")
    hub.visible = False
    with pytest.raises(HubNotFound):
        rover.connect()
    assert rover.status()["connection"] == "lost"


def test_switching_the_hub_off_is_not_a_lost_connection(make_rover):
    rover, hub = make_rover()
    hub.say(0x02, 0x30)  # "hub will switch off"
    assert wait_until(lambda: rover.status()["connection"] == "disconnected")


def test_disconnect_stops_the_motors_first(make_rover):
    rover, hub = make_rover()
    hub.received.clear()
    rover.disconnect()
    assert hub.received == [STOP_BYTES]
    assert rover.status()["connection"] == "disconnected"


def test_can_connect_again_after_disconnecting(make_rover):
    rover, hub = make_rover()
    rover.disconnect()
    rover.connect()
    assert rover.status()["connection"] == "connected"


def test_no_hub_found(make_rover, monkeypatch):
    monkeypatch.setattr(hub_link, "SCAN_TIMEOUT", 0.1)
    rover, hub = make_rover(connect=False)
    hub.visible = False
    with pytest.raises(HubNotFound):
        rover.connect()
    assert rover.status()["connection"] == "disconnected"


def test_missing_permission_is_passed_on(make_rover):
    rover, hub = make_rover(connect=False)
    hub.scan_error = BleakBluetoothNotAvailableError(
        "denied", BleakBluetoothNotAvailableReason.DENIED_BY_USER
    )
    with pytest.raises(BleakBluetoothNotAvailableError):
        rover.connect()
