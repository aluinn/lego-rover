"""
rover.py: the real LEGO Boost rover.

This file only knows how to talk to the hub: connect, start the motors, brake,
and read the sensors. The rules about what is allowed are in safety.py, which
sim.py (the pretend rover) uses too.
"""

import logging
import queue
import threading
import time
from struct import pack

from pylgbst.hub import MoveHub
from pylgbst.messages import (
    MsgGenericError,
    MsgHubAction,
    MsgHubProperties,
    MsgPortOutput,
    MsgPortOutputFeedback,
)
from pylgbst.peripherals import COLOR_BLACK, COLOR_BLUE, EncodedMotor, Motor, VisionSensor

from driving import config
from driving.hub_link import HUB_HANDLE, HubLink
from driving.safety import TOO_CLOSE_CM, SafeRover, SensorNotReady, check_speed

log = logging.getLogger("rover")

REPLY_TIMEOUT = 5   # seconds to wait for the hub to answer a question
BLINKS = 3
BLINK_SECONDS = 0.4

CM_PER_INCH = 2.54
SENSOR_RANGE_INCHES = 10   # the sensor says 10 when nothing is near
ANGLE_STEP = 15            # ask the motors to report every 15 degrees


class HubIncomplete(Exception):
    """We connected, but the hub never reported its motors and light."""


class BoostHub(MoveHub):
    """pylgbst's MoveHub, with time limits so that nothing can hang for ever."""

    def __init__(self, link):
        self._one_at_a_time = threading.Lock()
        self.switched_off = False  # True once the hub says it is turning off
        self._busy = {}            # port number -> True while a command is running
        self._started = {}         # port number -> True once the hub said it began
        self._sent_at = {}         # port number -> when we last sent a command
        super().__init__(link)

    def _wait_for_devices(self, get_dev_set=None):
        # pylgbst calls this once it is ready to hear about motors and sensors.
        self.connection.start_reading()
        super()._wait_for_devices(get_dev_set)

    def send(self, msg):
        """
        Send a message and return the hub's reply.

        pylgbst's own version waits for ever if no reply comes. This one gives up.
        """
        with self._one_at_a_time:
            data = msg.bytes()  # this also works out whether a reply is needed
            if not msg.needs_reply:
                self.connection.write(HUB_HANDLE, data)
                return None

            # Throw away any late reply to an earlier question.
            while not self._sync_replies.empty():
                self._sync_replies.get_nowait()

            with self._sync_lock:
                self._sync_request = msg
            try:
                self.connection.write(HUB_HANDLE, data)
                reply = self._sync_replies.get(timeout=REPLY_TIMEOUT)
            except queue.Empty:
                raise TimeoutError("The hub did not answer in time.") from None
            finally:
                with self._sync_lock:
                    self._sync_request = None

            if isinstance(reply, MsgGenericError):
                raise RuntimeError(f"The hub reported a problem: {reply.message()}")
            return reply

    # ---- knowing when a motor command has finished ----

    def _notify(self, handle, data):
        # The hub can report on several ports in one message, which pylgbst
        # cannot read. Split it into one message for each port.
        if data[2] == MsgPortOutputFeedback.TYPE:
            for i in range(3, len(data) - 1, 2):
                port, state = data[i], data[i + 1]
                self._busy[port] = bool(state & 0x01)      # 0x01 means "in progress"
                if state & 0x01:
                    self._started[port] = True
                super()._notify(handle, bytes([5, 0, data[2], port, state]))
        else:
            super()._notify(handle, data)

    def command_sent(self, port):
        """Call this just before telling a motor to do something."""
        self._busy[port] = True
        self._started[port] = False
        self._sent_at[port] = time.monotonic()

    def is_finished(self, port):
        """True once the hub has reported that the last command is complete."""
        if self._busy.get(port):
            return False
        # A late report about the command before this one could arrive first. So
        # wait to hear that this one started, or give it half a second.
        waited = time.monotonic() - self._sent_at.get(port, 0)
        return self._started.get(port, False) or waited > 0.5

    def wait_until_free(self, port, seconds=1):
        """Let the hub finish reporting an earlier stop."""
        end = time.monotonic() + seconds
        while self._busy.get(port) and time.monotonic() < end:
            time.sleep(0.01)

    def _handle_action(self, msg):
        # The hub says goodbye when you switch it off with its button.
        if msg.action == MsgHubAction.UPSTREAM_SHUTDOWN:
            self.switched_off = True
        super()._handle_action(msg)


class Rover(SafeRover):
    """The real rover. The page and, later, the language model both use this."""

    def __init__(self, settings=None):
        super().__init__()
        self.settings = settings or dict(config.DEFAULTS)  # from calibration
        self._link = None
        self._hub = None
        self._battery = None
        self._sensor = None        # the distance sensor we are listening to
        self._inches = None        # its latest reading
        self._angles = {}          # how far each motor has turned, in degrees
        self._angles_before = {}   # the same, when the current move began
        self._last_turned = 0      # when a motor last reported a new position
        self._signs = (1, 1)       # which way motors A and B turn in this move
        self._wheel_degrees = 0    # how far they should turn
        self._amount = 0           # the current move, in cm or degrees
        # self._connection is one of: disconnected, connecting, connected, lost.
        # "lost" means Bluetooth dropped without warning, so the rover may
        # still be moving.

    # ---- connecting ---------------------------------------------------------

    def connect(self):
        """Find the hub and connect. Raises an exception if it cannot."""
        if self._connection == "connected":
            return
        before = self._connection
        self._connection = "connecting"
        self._battery = None

        link = HubLink(on_closed=lambda: self._link_closed(link))
        try:
            link.open()
            hub = BoostHub(link)
            if not (hub.motor_A and hub.motor_B and hub.led):
                raise HubIncomplete()

            # Ask for the battery level now, and to be told when it changes.
            hub.add_message_handler(MsgHubProperties, self._on_property)
            hub.send(MsgHubProperties(MsgHubProperties.VOLTAGE_PERC, MsgHubProperties.UPD_ENABLE))

            self._listen_to_motors(hub)
            self._hub, self._link = hub, link
            # In case it was still driving when an earlier connection dropped.
            self.stop()
            self.reset_path()  # it may have been carried somewhere else
            self._connection = "connected"
            threading.Thread(target=self._keep_sensor_going, args=(hub,), daemon=True).start()
        except BaseException:
            self._hub = self._link = self._battery = None
            # If it was "lost" before, it still is: the warning must stay up.
            self._connection = "lost" if before == "lost" else "disconnected"
            link.disconnect()
            raise

    def disconnect(self):
        """Stop the motors, then close the connection."""
        link = self._link
        ending = "disconnected"
        try:
            if link is not None:
                self.stop()
        except Exception:
            ending = "lost"  # the stop did not get through, so keep the warning up
            raise
        finally:
            # Forget the link first, so _link_closed() knows we meant to do this.
            self._link = self._hub = self._battery = None
            self._connection = ending
            if link is not None:
                link.disconnect()

    def _link_closed(self, link):
        """Runs whenever a Bluetooth connection ends."""
        if link is not self._link:
            return  # we closed it ourselves, or it never finished opening
        switched_off = self._hub.switched_off
        self._link = self._hub = self._battery = None
        self._connection = "disconnected" if switched_off else "lost"
        log.warning("The hub was switched off." if switched_off else "Bluetooth connection lost.")

    # ---- actions ------------------------------------------------------------

    def _brake(self):
        """
        Brake every motor now. safety.py's stop() calls this.

        This skips the usual wait-your-turn queue in BoostHub.send(), so it
        works even while another command is waiting for an answer.
        """
        link, hub = self._link, self._hub
        if link is None:
            raise ConnectionError("The rover is not connected, so no stop command was sent.")

        parts = dict(hub.peripherals)
        brake = Motor.END_STATE_BRAKE
        if hub.PORT_AB in parts:  # both drive motors together
            self._send_now(hub.PORT_AB, Motor.SUBCMD_START_POWER_GROUPED, pack("<bb", brake, brake))
        else:
            self._send_now(hub.PORT_A, Motor.SUBCMD_START_POWER, pack("<b", brake))
            self._send_now(hub.PORT_B, Motor.SUBCMD_START_POWER, pack("<b", brake))
        for port in (hub.PORT_C, hub.PORT_D):
            if isinstance(parts.get(port), EncodedMotor):
                self._send_now(port, Motor.SUBCMD_START_POWER, pack("<b", brake))

    def _send_now(self, port, command, values):
        # MsgPortOutput's usual flags are 0x11: "execute immediately" and "report
        # back". Do not turn its do_feedback off. pylgbst has the two flags the
        # wrong way round, and the stop would then queue behind the current move.
        self._hub.command_sent(port)
        self._link.write(HUB_HANDLE, MsgPortOutput(port, command, values).bytes())

    # ---- moving (safety.py calls these) ---------------------------------------

    def _begin(self, kind, amount):
        """Start both motors, and return without waiting for them to finish."""
        hub, settings = self._hub, self.settings
        speed = check_speed(settings["speed"]) / 100

        # How far must the wheels turn, and which way?
        direction = 1 if amount > 0 else -1
        if kind == "drive":
            wheel_turns = abs(amount) / settings["cm_per_wheel_turn"]
            left, right = direction, direction
        else:  # to turn right, the left wheel goes forward and the right one back
            wheel_turns = abs(amount) / settings["degrees_per_wheel_turn"]
            left, right = direction, -direction

        # Which motor is on which side, and is either one back to front?
        a, b = (left, right) if settings["left_motor"] == "A" else (right, left)
        if settings["reverse_a"]:
            a = -a
        if settings["reverse_b"]:
            b = -b

        self._amount = amount
        self._signs = (a, b)
        self._wheel_degrees = max(1, round(wheel_turns * 360))
        self._angles_before = dict(self._angles)

        if hub.motor_AB is None:
            raise RuntimeError("the hub has not reported its pair of drive motors")
        hub.wait_until_free(hub.PORT_AB)
        hub.command_sent(hub.PORT_AB)
        # The hub counts the degrees itself and brakes at the end. So even if
        # Bluetooth drops, this one move is all it has been told to do.
        hub.motor_AB.angled(self._wheel_degrees, a * speed, b * speed, wait_complete=False)

    def _finished(self):
        hub = self._hub
        if hub is None or not hub.is_finished(hub.PORT_AB):
            return False
        # The hub says the move is over, but that could be a stray report about
        # an earlier stop. So check that the wheels agree: they have turned far
        # enough, or they have come to rest.
        turned = self._wheels_turned()
        if turned is None or turned >= self._wheel_degrees - 2 * ANGLE_STEP:
            return True
        return time.monotonic() - self._last_turned > 0.3

    def _wheels_turned(self):
        """Average degrees the wheels have turned in this move. None if unknown."""
        turned = []
        for port, sign in zip("AB", self._signs):
            if port not in self._angles or port not in self._angles_before:
                return None
            turned.append((self._angles[port] - self._angles_before[port]) * sign)
        return sum(turned) / 2

    def _progress(self):
        """Work out how far we have got from how far the wheels have turned."""
        turned = self._wheels_turned()
        if turned is None or not self._wheel_degrees:
            return turned
        return self._amount * turned / self._wheel_degrees

    def _measure(self):
        """After an early stop, ask the motors exactly where they ended up."""
        hub = self._hub
        try:
            time.sleep(0.15)  # let the wheels come to rest
            for port, motor in (("A", hub.motor_A), ("B", hub.motor_B)):
                self._angles[port] = motor.get_sensor_data(EncodedMotor.SENSOR_ANGLE)[0]
        except Exception as error:
            log.warning("Could not read the motor positions: %r", error)
            return None
        return self._progress()

    def _listen_to_motors(self, hub):
        """Ask both drive motors to tell us how far they have turned."""
        self._angles = {}
        try:
            for port, motor in (("A", hub.motor_A), ("B", hub.motor_B)):
                def remember(degrees, port=port):
                    self._angles[port] = degrees
                    self._last_turned = time.monotonic()
                motor.subscribe(remember, EncodedMotor.SENSOR_ANGLE, granularity=ANGLE_STEP)
                remember(motor.get_sensor_data(EncodedMotor.SENSOR_ANGLE)[0])
        except Exception as error:
            # Driving still works. Only the map is less sure after an early stop.
            log.warning("The motors are not reporting their positions: %r", error)

    def blink_light(self):
        """Blink the hub's light, to prove that commands reach it."""
        hub = self._hub
        if hub is None:
            raise ConnectionError("The rover is not connected.")
        for _ in range(BLINKS):
            hub.led.set_color(COLOR_BLACK)  # black means off
            time.sleep(BLINK_SECONDS)
            hub.led.set_color(COLOR_BLUE)
            time.sleep(BLINK_SECONDS)

    # ---- information --------------------------------------------------------

    def status(self):
        """Everything the page needs. Only facts the hub has told us."""
        return {
            "connection": self._connection,
            "battery": self._battery,
            "devices": self._devices(),
            "light_on": None,  # the hub cannot tell us this
            "distance": self._distance_status(),
            **self._motion_status(),
        }

    # ---- the distance sensor --------------------------------------------------

    def read_distance(self):
        """
        Rough distance to whatever is ahead, in cm. None if there is no sensor.

        The sensor only sees about 25 cm. If nothing is that near, it says 25.
        """
        sensor = self._find_sensor(self._hub)
        if sensor is None:
            return None
        if sensor is not self._sensor or self._inches is None:
            raise SensorNotReady("The distance sensor has not sent a reading yet. Try again in a moment.")
        return self._inches * CM_PER_INCH

    def _distance_status(self):
        try:
            cm = self.read_distance()
            attached = cm is not None
        except SensorNotReady:
            cm, attached = None, True
        return {
            "attached": attached,
            "cm": None if cm is None else round(cm),
            "far": cm is not None and cm >= SENSOR_RANGE_INCHES * CM_PER_INCH,
            "too_close": cm is not None and cm < TOO_CLOSE_CM,
        }

    @staticmethod
    def _find_sensor(hub):
        """Look on both ports, since the sensor can be plugged into either."""
        if hub is None:
            return None
        parts = dict(hub.peripherals)
        for port in (hub.PORT_C, hub.PORT_D):
            if isinstance(parts.get(port), VisionSensor):
                return parts[port]
        return None

    def _keep_sensor_going(self, hub):
        """
        The sensor sends nothing until it is asked. This runs in the background
        while we are connected, and asks whenever a sensor is plugged in.
        """
        self._sensor = self._inches = None
        while self._hub is hub:
            sensor = self._find_sensor(hub)
            if sensor is not self._sensor:
                self._sensor = self._inches = None
                if sensor is not None:
                    try:
                        mode = VisionSensor.COLOR_DISTANCE_FLOAT
                        sensor.subscribe(self._on_distance, mode)
                        # It only reports changes, so ask for the first reading.
                        first = sensor.get_sensor_data(mode)
                        self._inches = first[1]
                        self._sensor = sensor
                    except Exception as error:
                        log.warning("The distance sensor is not answering: %r", error)
            time.sleep(0.3)

    def _on_distance(self, colour, inches):
        self._inches = inches

    def _devices(self):
        hub = self._hub
        if hub is None:
            return None
        # Read hub.peripherals each time. pylgbst keeps it up to date when
        # something is unplugged, but not hub.vision_sensor and friends.
        parts = dict(hub.peripherals)
        return {
            "A": "Drive motor" if hub.PORT_A in parts else None,
            "B": "Drive motor" if hub.PORT_B in parts else None,
            "C": self._part_name(parts.get(hub.PORT_C)),
            "D": self._part_name(parts.get(hub.PORT_D)),
        }

    @staticmethod
    def _part_name(part):
        if part is None:
            return None
        if isinstance(part, VisionSensor):
            return "Colour and distance sensor"
        if isinstance(part, EncodedMotor):
            return "External motor"
        return "Unknown part"

    def _on_property(self, msg):
        """The hub sends this when its battery level changes."""
        if (
            msg.property == MsgHubProperties.VOLTAGE_PERC
            and msg.operation == MsgHubProperties.UPSTREAM_UPDATE
        ):
            self._battery = msg.parameters[0]
