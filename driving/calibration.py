"""
calibration.py: works out your rover's settings from short test drives.

There are three steps. Each one drives a short test and asks what you saw:
  1. direction: did it go forward?      -> which motors are back to front
  2. distance:  how far did it go?      -> cm for each turn of the wheels
  3. turn:      which way, and how far? -> which motor is on the left, and
                                           degrees for each turn of the wheels

New values are used straight away, so the next test shows whether they are
right. They are only written to config.json when you press Save.
"""

import math

from driving import config

TEST_DIRECTION_CM = 10
TEST_DISTANCE_CM = 30
TEST_TURN_DEGREES = 180

STEPS = ("direction", "distance", "turn", "finished")


class CalibrationError(Exception):
    """The answer cannot be used. The message says why."""


class Calibration:
    def __init__(self, rover):
        self.rover = rover
        self._before = dict(rover.settings)  # to go back to on Cancel
        self.step = "direction"
        self.tested = False  # True once this step's test drive has finished
        self.message = ""

    def test(self):
        """Drive this step's test. The usual limits and STOP still apply."""
        moves = {
            "direction": lambda: self.rover.forward(TEST_DIRECTION_CM),
            "distance": lambda: self.rover.forward(TEST_DISTANCE_CM),
            "turn": lambda: self.rover.turn(TEST_TURN_DEGREES),
        }
        if self.step not in moves:
            raise CalibrationError("There is nothing left to test.")
        self.tested = False
        result = moves[self.step]()
        self.tested = result.finished
        self.message = "" if result.finished else "The test did not finish, so run it again."
        return result

    def answer(self, saw=None, amount=None):
        """Use what you saw to correct the settings, then move to the next step."""
        if not self.tested:
            raise CalibrationError("Run the test first.")
        settings = dict(self.rover.settings)
        next_step, message = self.step, ""

        if self.step == "direction":
            if saw == "forward":
                next_step = "distance"
            elif saw == "backward":  # both motors are back to front
                settings["reverse_a"] = not settings["reverse_a"]
                settings["reverse_b"] = not settings["reverse_b"]
                message = "Both motors are now reversed. Run the test again to check."
            elif saw == "spun":      # just one of them is
                settings["reverse_b"] = not settings["reverse_b"]
                message = "Motor B is now reversed. Run the test again to check."
            else:
                raise CalibrationError("Choose forward, backward or spun round.")

        elif self.step == "distance":
            measured = self._measured(amount, "distance")
            settings["cm_per_wheel_turn"] *= measured / TEST_DISTANCE_CM
            next_step = "turn"

        elif self.step == "turn":
            measured = self._measured(amount, "angle")
            if saw == "left":  # it should have turned right
                settings["left_motor"] = "B" if settings["left_motor"] == "A" else "A"
            elif saw != "right":
                raise CalibrationError("Choose left or right.")
            settings["degrees_per_wheel_turn"] *= measured / TEST_TURN_DEGREES
            next_step = "finished"

        self._use(settings)
        self.step, self.message, self.tested = next_step, message, False

    def repeat(self, step):
        """Go back and test a step again, to check it or make it more exact."""
        if step not in STEPS[:3]:
            raise CalibrationError("There is no such step.")
        self.step, self.message, self.tested = step, "", False

    def save(self):
        if self.step != "finished":
            raise CalibrationError("Finish all three steps before saving.")
        settings = {**self.rover.settings, "calibrated": True}
        config.save(settings)
        self.rover.settings = settings

    def cancel(self):
        self.rover.settings = self._before

    def status(self):
        settings = self.rover.settings
        return {
            "step": self.step,
            "number": min(STEPS.index(self.step) + 1, 3),
            "tested": self.tested,
            "message": self.message,
            "cm_per_wheel_turn": round(settings["cm_per_wheel_turn"], 2),
            "degrees_per_wheel_turn": round(settings["degrees_per_wheel_turn"], 1),
            "left_motor": settings["left_motor"],
            "reverse_a": settings["reverse_a"],
            "reverse_b": settings["reverse_b"],
        }

    # ---- helpers ----

    @staticmethod
    def _measured(amount, what):
        is_number = isinstance(amount, (int, float)) and not isinstance(amount, bool)
        if not is_number or not math.isfinite(amount) or amount <= 0:
            raise CalibrationError(f"Type the {what} you measured, as a number above zero.")
        return amount

    def _use(self, settings):
        try:
            self.rover.settings = config.check(settings)
        except config.BadSetting:
            raise CalibrationError(
                "That does not look right for a LEGO rover. Measure again, or repeat the test."
            ) from None
