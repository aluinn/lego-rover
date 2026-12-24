"""
sim.py: a pretend rover with the same methods as the real one in rover.py.

It needs no hardware, so you can try the page and run the tests anywhere.
It keeps track of where the rover would be: x and y in centimetres, and the
heading in degrees. Heading 0 points up the map, and 90 points right.
"""

import time

from rover import BLINK_SECONDS, BLINKS


class SimRover:
    def __init__(self):
        self._connection = "disconnected"
        self._light_on = False
        self.x = 0.0
        self.y = 0.0
        self.heading = 0.0

    def connect(self):
        self._connection = "connected"
        self._light_on = True

    def disconnect(self):
        self._connection = "disconnected"
        self._light_on = False

    def stop(self):
        """Nothing moves until Phase 2, so there is nothing to stop yet."""

    def blink_light(self):
        if self._connection != "connected":
            raise ConnectionError("The simulator is not connected.")
        for _ in range(BLINKS):
            self._light_on = False
            time.sleep(BLINK_SECONDS)
            self._light_on = self._connection == "connected"
            time.sleep(BLINK_SECONDS)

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
            "x": self.x,
            "y": self.y,
            "heading": self.heading,
        }
