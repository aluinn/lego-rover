"""Each connection problem should give the right advice."""

import pytest
from bleak.exc import BleakBluetoothNotAvailableError, BleakBluetoothNotAvailableReason

from driving.help_text import connection_help
from driving.hub_link import HubNotFound, PermissionNotAnswered


def not_available(reason):
    return BleakBluetoothNotAvailableError("x", BleakBluetoothNotAvailableReason[reason])


@pytest.mark.parametrize("error, title", [
    (HubNotFound(), "No hub found"),
    (PermissionNotAnswered(), "macOS is waiting for your answer"),
    (not_available("POWERED_OFF"), "Bluetooth is off"),
    (not_available("DENIED_BY_USER"), "macOS is blocking Bluetooth"),
    (TimeoutError("slow"), "The connection did not finish"),
    (RuntimeError("anything else"), "The connection did not finish"),
])
def test_titles(error, title):
    advice = connection_help(error)
    assert advice["title"] == title
    assert advice["reason"] and advice["steps"]


def test_permission_help_names_your_terminal_app(monkeypatch):
    monkeypatch.setenv("TERM_PROGRAM", "Apple_Terminal")
    advice = connection_help(not_available("DENIED_BY_USER"))
    assert advice["reason"] == "Bluetooth permission is missing for Terminal."
