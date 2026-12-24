"""
safety.py: every limit, and the code that enforces them.

SafeRover is the shared half of both rovers. rover.py (real) and sim.py
(simulator) only say how to start moving, how to brake and how far they have
got. Everything that decides whether a move is allowed, and when it must be cut
short, is here. So the two rovers always follow the same rules.
"""

import logging
import math
import threading
import time
from dataclasses import dataclass

log = logging.getLogger("rover.safety")

# ---- the limits -------------------------------------------------------------

MAX_CM = 50           # furthest a single move may go
MAX_DEGREES = 180     # biggest single turn
MAX_SPEED = 40        # percent of full motor speed
MAX_MOVES = 10        # moves for one instruction to the language model (Phase 3)
MIN_CM = 1
MIN_DEGREES = 1

TOO_CLOSE_CM = 10     # do not go forward if something is nearer than this

BASE_SECONDS = 2      # every move gets this long...
EXTRA_SECONDS = 10    # ...plus a share of this, depending on its size
CHECK_EVERY = 0.02    # seconds between checks while moving

PATH_LENGTH = 500     # how many points of the path to remember


class MoveRefused(Exception):
    """The move was not allowed, so nothing moved."""


class SensorNotReady(Exception):
    """A distance sensor is attached but has not sent a reading yet."""


@dataclass
class MoveResult:
    """What really happened when a move was tried."""

    command: str            # for example "forward(30)"
    finished: bool          # True if it did everything it was asked to
    moved: float | None     # centimetres or degrees. None means we do not know
    message: str            # the same thing in plain English
    problem: bool = False   # True if something went wrong
    danger: bool = False    # True if the rover may still be moving


# ---- checking values ----------------------------------------------------------

def _check_number(value, what, lowest, highest, unit):
    """Accept only ordinary numbers in range. Python counts True as 1, so say no to that."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MoveRefused(f"The {what} must be a number.")
    try:
        value = float(value)
    except OverflowError:  # a whole number too long for Python to convert
        value = math.inf
    if not math.isfinite(value):
        raise MoveRefused(f"The {what} must be an ordinary number.")
    if not lowest <= value <= highest:
        raise MoveRefused(
            f"The {what} must be between {lowest} and {highest}{unit}. You asked for {value:g}{unit}."
        )
    return value


def check_cm(cm):
    return _check_number(cm, "distance", MIN_CM, MAX_CM, " cm")


def check_degrees(degrees):
    """Right turns are positive and left turns are negative."""
    is_number = isinstance(degrees, (int, float)) and not isinstance(degrees, bool)
    size = _check_number(abs(degrees) if is_number else degrees, "turn", MIN_DEGREES, MAX_DEGREES, "°")
    return size if degrees > 0 else -size


def check_speed(percent):
    return _check_number(percent, "speed", 1, MAX_SPEED, "%")


# ---- the shared half of both rovers -------------------------------------------

class SafeRover:
    """
    A rover that cannot break the rules above.

    There are two kinds of move: "drive" (in cm, forward is positive) and "turn"
    (in degrees, right is positive). Each rover provides:

        _begin(kind, amount)   start moving, and return straight away
        _finished()            True once the move is complete
        _progress()            how much has been done so far, or None if unknown
        _measure()             the same, but may take a moment to be accurate
        _brake()               stop the motors now
        read_distance()        cm to whatever is ahead, or None if no sensor
    """

    def __init__(self):
        self._connection = "disconnected"
        self._stops = 0                       # how many times stop() has been called
        self._driving = threading.Lock()      # held during a move
        self._pose_lock = threading.Lock()
        self._move = None                     # the (kind, amount) happening now
        self.reset_path()

    # ---- what everything else uses ----
    # still_wanted is optional. It is a function that says False once the move
    # is no longer wanted, for example because the plan it was part of has been
    # cancelled. It is checked just before the motors start, and all the way through.

    def forward(self, cm, still_wanted=None):
        return self._run("drive", check_cm(cm), still_wanted)

    def backward(self, cm, still_wanted=None):
        return self._run("drive", -check_cm(cm), still_wanted)

    def turn(self, degrees, still_wanted=None):
        """Turn on the spot. Positive is right (clockwise), negative is left."""
        return self._run("turn", check_degrees(degrees), still_wanted)

    def hold(self, direction, still_held):
        """
        Keep going until still_held() says no.

        This is one ordinary move of the largest size, cut short on release. So
        if the release never arrives, the rover still stops at the usual limit.
        """
        moves = {
            "forward": ("drive", MAX_CM),
            "backward": ("drive", -MAX_CM),
            "right": ("turn", MAX_DEGREES),
            "left": ("turn", -MAX_DEGREES),
        }
        if direction not in moves:
            raise MoveRefused("The direction must be forward, backward, left or right.")
        return self._run(*moves[direction], still_held, why_not="released")

    def stop(self):
        """Stop now. This also cuts short any move that is in progress."""
        self._stops += 1  # first, so a move that is just starting will notice
        self._brake()

    # ---- running a move ----

    def _run(self, kind, amount, still_wanted=None, why_not="STOP was pressed"):
        """Every move by either rover goes through here."""
        stops_before = self._stops
        if self._connection != "connected":
            raise MoveRefused("The rover is not connected.")
        if not self._driving.acquire(blocking=False):
            raise MoveRefused("The rover is already moving.")
        try:
            going_forward = kind == "drive" and amount > 0
            has_sensor = going_forward and self._look_before_moving()

            def reason_to_stop():
                if still_wanted and not still_wanted():
                    return why_not
                if self._stops != stops_before:
                    return "STOP was pressed"
                if self._connection != "connected":
                    return "the Bluetooth connection dropped"
                if has_sensor:
                    return self._look_while_moving()
                return None

            reason = reason_to_stop()
            if reason:  # it was called off before the motors started
                return self._describe(kind, amount, 0, reason, False)
            danger = False
            try:
                self._begin(kind, amount)
                with self._pose_lock:
                    self._move = (kind, amount)
                reason = self._wait(kind, amount, reason_to_stop)
                # Braking also ends a move, so check it was not a STOP that did it.
                if reason is None and self._stops != stops_before:
                    reason = "STOP was pressed"
            except Exception as error:
                log.warning("A move failed: %r", error)
                reason = f"something went wrong ({error})"

            if reason:
                try:
                    self._brake()
                except Exception as error:
                    log.error("Could not brake: %r", error)
                    danger = True
            moved = self._measure() if reason else amount
            self._remember(kind, moved)
            return self._describe(kind, amount, moved, reason, danger)
        finally:
            self._driving.release()

    def _wait(self, kind, amount, reason_to_stop):
        """Watch the move. Returns None if it finished, or why it must be cut short."""
        biggest = MAX_CM if kind == "drive" else MAX_DEGREES
        deadline = time.monotonic() + BASE_SECONDS + EXTRA_SECONDS * abs(amount) / biggest
        while True:
            reason = reason_to_stop()
            if reason:
                return reason
            if self._finished():
                return None
            if time.monotonic() > deadline:
                return "it took too long, so the wheels may be stuck"
            time.sleep(CHECK_EVERY)

    # ---- looking ahead ----

    def _look_before_moving(self):
        """Refuse to go forward if something is close. Returns True if there is a sensor."""
        try:
            distance = self.read_distance()
        except SensorNotReady as error:
            raise MoveRefused(str(error)) from None
        if distance is not None and distance < TOO_CLOSE_CM:
            raise MoveRefused(
                f"Something is about {distance:.0f} cm ahead. "
                f"Going forward needs at least {TOO_CLOSE_CM} cm."
            )
        return distance is not None

    def _look_while_moving(self):
        try:
            distance = self.read_distance()
        except SensorNotReady:
            distance = None
        if distance is None:
            return "the distance sensor stopped working"
        if distance < TOO_CLOSE_CM:
            return f"something is about {distance:.0f} cm ahead"
        return None

    # ---- position ----
    # x and y are in cm from the start. Heading 0 is up the map, and 90 is right.

    def reset_path(self):
        """Call where the rover is now the starting point."""
        with self._pose_lock:
            self._x = self._y = self._heading = 0.0
            self._path = [(0.0, 0.0)]
            self._position_known = True

    def _remember(self, kind, moved):
        with self._pose_lock:
            self._move = None
            if moved is None:
                self._position_known = False
                return
            self._x, self._y, self._heading = self._pose_after(kind, moved)
            if kind == "drive":
                self._path.append((round(self._x, 1), round(self._y, 1)))
                del self._path[:-PATH_LENGTH]

    def _pose_after(self, kind, amount):
        if kind == "turn":
            return self._x, self._y, (self._heading + amount) % 360
        angle = math.radians(self._heading)
        return self._x + amount * math.sin(angle), self._y + amount * math.cos(angle), self._heading

    def _motion_status(self):
        """The part of status() that is the same for both rovers."""
        with self._pose_lock:
            x, y, heading = self._x, self._y, self._heading
            if self._move:
                x, y, heading = self._pose_after(self._move[0], self._progress() or 0)
            return {
                "moving": self._move is not None,
                "x": round(x, 1),
                "y": round(y, 1),
                "heading": round(heading, 1),
                "path": list(self._path),
                "position_known": self._position_known,
            }

    # ---- plain English ----

    @staticmethod
    def _describe(kind, amount, moved, reason, danger):
        if kind == "drive":
            command = f"{'forward' if amount > 0 else 'backward'}({abs(amount):g})"
            way, unit = ("Forward" if amount > 0 else "Backward"), " cm"
        else:
            command = f"turn({amount:g})"
            way, unit = ("Right" if amount > 0 else "Left"), "°"

        how_far = "an unknown amount" if moved is None else f"{abs(moved):.0f}{unit}"
        message = f"{way} {how_far}"
        if reason and reason != "released":
            message += f", then stopped: {reason}"
        if danger:
            message += ". The stop command may not have reached the rover"
        return MoveResult(
            command=command,
            finished=reason is None,
            moved=moved,
            message=message,
            problem=danger or reason not in (None, "released", "STOP was pressed"),
            danger=danger,
        )
