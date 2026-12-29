"""
A pretend LEGO hub for the tests.

It replaces only the Bluetooth radio. The real pylgbst library and our own
hub_link.py and rover.py run on top of it, exchanging the same bytes they would
with a real hub. It proves our code is consistent, not that the hardware works.
"""

import asyncio
from types import SimpleNamespace

from pylgbst.messages import DevTypes

HUB_NAME = "LEGO Move Hub"
BUILT_IN = {
    0x00: DevTypes.MOTOR_INTERNAL_TACHO,
    0x01: DevTypes.MOTOR_INTERNAL_TACHO,
    0x32: DevTypes.RGB_LIGHT,
    0x3A: DevTypes.TILT_INTERNAL,
    0x3B: DevTypes.CURRENT,
    0x3C: DevTypes.VOLTAGE,
}


class FakeHub:
    """Holds the hub's state and everything it was sent."""

    def __init__(self, plugged_in=None, battery=76):
        self.plugged_in = plugged_in or {}  # for example {0x02: DevTypes.VISION_SENSOR}
        self.battery = battery
        self.visible = True   # False: the scan finds nothing
        self.silent = False   # True: it stops answering questions
        self.scan_error = None
        self.received = []
        self.client = None
        self.writes_in_progress = 0
        # Motors and sensor
        self.angles = {0x00: 1000, 0x01: -500}  # they do not start at zero in real life
        self.degrees_per_second = 20000         # fast, so the tests are quick
        self.stuck = False                      # True: the wheels cannot turn
        self.joined_reports = False             # True: report on several ports at once
        self.repeat_brake_report = 0            # seconds until a second, late report
        self.inches = 10                        # 10 means nothing is near
        self.listening = set()                  # ports that send us their readings
        self.turning = None                     # the task that turns the motors

    # ---- what the tests can do to it ----

    def say(self, *data):
        """Send a message up to the Mac, from the Bluetooth thread."""
        message = bytearray([len(data) + 2, 0x00, *data])
        self.client.loop.call_soon_threadsafe(self.client.notify, None, message)

    def attach(self, port, kind):
        self.say(0x04, port, 0x01, *kind.value.to_bytes(2, "little"), *([0] * 8))

    def detach(self, port):
        self.say(0x04, port, 0x00)

    def drop(self):
        """Lose the Bluetooth connection without warning."""
        self.client.loop.call_soon_threadsafe(self.client.drop)

    def set_distance(self, inches):
        """Put something in front of the distance sensor."""
        self.inches = inches
        for port, part in self.plugged_in.items():
            if part is DevTypes.VISION_SENSOR and port in self.listening:
                self.say_value(port)

    # ---- how it answers ----

    def say_value(self, port):
        if port in self.angles:
            self.say(0x45, port, *int(self.angles[port]).to_bytes(4, "little", signed=True))
        else:  # colour, whole inches, unused, fraction
            self.say(0x45, port, 0xFF, self.inches, 0x00, 0x00)

    def report(self, port, state):
        if self.joined_reports:
            self.say(0x82, 0x32, 0x0A, port, state)  # the light first, then this port
        else:
            self.say(0x82, port, state)

    async def turn_motors(self, degrees, speed_a, speed_b):
        """Turn motors A and B, reporting as a real hub does."""
        self.report(0x10, 0x01)  # started
        start = dict(self.angles)
        began = asyncio.get_running_loop().time()
        done = 0
        while done < degrees:
            await asyncio.sleep(0.005)
            if self.stuck:
                continue
            done = min(degrees, (asyncio.get_running_loop().time() - began) * self.degrees_per_second)
            for port, speed in ((0x00, speed_a), (0x01, speed_b)):
                self.angles[port] = start[port] + (done if speed > 0 else -done)
                if port in self.listening:
                    self.say_value(port)
        self.report(0x10, 0x0A)  # finished

    def motor_command(self, data):
        if self.turning:
            self.turning.cancel()
            self.turning = None
        if data[5] == 0x0C:  # turn both motors by so many degrees
            degrees = int.from_bytes(data[6:10], "little")
            speeds = [n - 256 if n > 127 else n for n in data[10:12]]
            self.turning = asyncio.ensure_future(self.turn_motors(degrees, *speeds))
        else:                # brake
            self.report(data[3], 0x0A)
            if self.repeat_brake_report:
                self.client.loop.call_later(self.repeat_brake_report, self.report, data[3], 0x0A)

    def handle(self, data):
        self.received.append(data)
        if self.silent:
            return
        kind = data[2]
        if kind == 0x01 and data[4] in (0x02, 0x05):  # asked about itself
            values = {0x01: HUB_NAME.encode(), 0x06: bytes([self.battery]), 0x0D: bytes(6)}
            self.say(0x01, data[3], 0x06, *values[data[3]])
        elif kind == 0x03:  # asked about a low battery alert
            self.say(0x03, data[3], 0x04, 0x00)
        elif kind == 0x41:  # asked to change a port's mode
            if data[9]:
                self.listening.add(data[3])
            self.say(0x47, *data[3:10])
        elif kind == 0x21:  # asked for one reading
            self.say_value(data[3])
        elif kind == 0x81 and data[3] == 0x10:
            self.motor_command(data)
        elif kind == 0x81:  # told to do something else, such as change the light
            self.say(0x82, data[3], 0x0A)

    def announce_parts(self):
        for port, part in {**BUILT_IN, **self.plugged_in}.items():
            self.attach(port, part)
        # The two drive motors also appear together, as one virtual port.
        self.say(0x04, 0x10, 0x02, 0x27, 0x00, 0x00, 0x01)


def install(monkeypatch, hub):
    """Make hub_link.py use this fake hub in place of the Bluetooth radio."""

    class FakeScanner:
        def __init__(self, on_seen, service_uuids=None):
            assert service_uuids, "macOS finds nothing unless we name a service"
            self.on_seen = on_seen

        async def start(self):
            if hub.scan_error:
                raise hub.scan_error
            if hub.visible:
                self.on_seen(SimpleNamespace(name=HUB_NAME), SimpleNamespace(local_name=HUB_NAME))

        async def stop(self):
            pass

    class FakeClient:
        def __init__(self, device, disconnected_callback=None, timeout=None):
            self.on_disconnect = disconnected_callback
            self.is_connected = False
            hub.client = self

        async def connect(self):
            self.loop = asyncio.get_running_loop()
            self.is_connected = True

        async def start_notify(self, channel, callback):
            self.notify = callback
            hub.announce_parts()

        async def write_gatt_char(self, channel, data, response=None):
            assert self.is_connected
            # The real bleak breaks if two writes overlap on a Mac.
            assert hub.writes_in_progress == 0, "two Bluetooth writes overlapped"
            hub.writes_in_progress += 1
            await asyncio.sleep(0.002)
            hub.writes_in_progress -= 1
            hub.handle(bytes(data))

        def drop(self):
            if self.is_connected:
                self.is_connected = False
                self.on_disconnect(self)

        async def disconnect(self):
            self.drop()

    monkeypatch.setattr("driving.hub_link.BleakScanner", FakeScanner)
    monkeypatch.setattr("driving.hub_link.BleakClient", FakeClient)
