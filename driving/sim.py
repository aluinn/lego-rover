"""
sim.py: a pretend rover with the same methods as the real one in rover.py.

It needs no hardware, so you can try the page and run the tests anywhere.
It moves in real time, and exactly as far as it is asked to. A real rover never
quite does that. The safety rules come from safety.py, as they do for the real one.
"""

import time

from driving.rover import BLINK_SECONDS, BLINKS
from driving.safety import SafeRover


class SimRover(SafeRover):
    def __init__(self, cm_per_second=15, degrees_per_second=90):
        super().__init__()
        self.cm_per_second = cm_per_second
        self.degrees_per_second = degrees_per_second
        self._light_on = False
        self._amount = 0          # the current move
        self._seconds = 0         # how long it takes in total
        self._started = 0
        self._braked_at = None

    # ---- connecting and the light ----

    def connect(self):
        self.reset_path()
        self._connection = "connected"
        self._light_on = True

    def disconnect(self):
        self.stop()
        self._connection = "disconnected"
        self._light_on = False

    def blink_light(self):
        if self._connection != "connected":
            raise ConnectionError("The simulator is not connected.")
        for _ in range(BLINKS):
            self._light_on = False
            time.sleep(BLINK_SECONDS)
            self._light_on = self._connection == "connected"
            time.sleep(BLINK_SECONDS)

    # ---- moving (safety.py calls these) ----

    def _begin(self, kind, amount):
        speed = self.cm_per_second if kind == "drive" else self.degrees_per_second
        self._amount = amount
        self._seconds = abs(amount) / speed
        self._braked_at = None
        self._started = time.monotonic()

    def _elapsed(self):
        return (self._braked_at or time.monotonic()) - self._started

    def _finished(self):
        return self._elapsed() >= self._seconds

    def _progress(self):
        if not self._seconds:
            return 0
        return self._amount * min(1, self._elapsed() / self._seconds)

    def _measure(self):
        return self._progress()

    def _brake(self):
        if self._braked_at is None:
            self._braked_at = time.monotonic()

    # ---- information ----

    def read_distance(self):
        """The simulator has no distance sensor, and does not pretend to."""
        return None

    def status(self):
        connected = self._connection == "connected"
        return {
            "connection": self._connection,
            "battery": None,  # a pretend rover has no battery, so do not invent one
            "devices": {
                "A": "Simulated motor",
                "B": "Simulated motor",
                "C": None,
                "D": None,
            } if connected else None,
            "light_on": self._light_on,
            "distance": {"attached": False, "cm": None, "far": False, "too_close": False},
            **self._motion_status(),
        }
