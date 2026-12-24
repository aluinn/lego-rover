"""
rover.py: the real LEGO Boost rover.

Phase 1 can connect, blink the hub's light, read the battery, list what is
plugged in, and send a stop. Driving is added in Phase 2.

sim.py has a pretend rover with the same methods.
"""

import logging
import queue
import threading
import time
from struct import pack

from pylgbst.hub import MoveHub
from pylgbst.messages import MsgGenericError, MsgHubAction, MsgHubProperties, MsgPortOutput
from pylgbst.peripherals import COLOR_BLACK, COLOR_BLUE, EncodedMotor, Motor, VisionSensor

from hub_link import HUB_HANDLE, HubLink

log = logging.getLogger("rover")

REPLY_TIMEOUT = 5   # seconds to wait for the hub to answer a question
BLINKS = 3
BLINK_SECONDS = 0.4


class HubIncomplete(Exception):
    """We connected, but the hub never reported its motors and light."""


class BoostHub(MoveHub):
    """pylgbst's MoveHub, with time limits so that nothing can hang for ever."""

    def __init__(self, link):
        self._one_at_a_time = threading.Lock()
        self.switched_off = False  # True once the hub says it is turning off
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

    def _handle_action(self, msg):
        # The hub says goodbye when you switch it off with its button.
        if msg.action == MsgHubAction.UPSTREAM_SHUTDOWN:
            self.switched_off = True
        super()._handle_action(msg)


class Rover:
    """The real rover. The page and, later, the language model both use this."""

    def __init__(self):
        self._link = None
        self._hub = None
        self._battery = None
        # One of: disconnected, connecting, connected, lost.
        # "lost" means Bluetooth dropped without warning, so the rover may
        # still be moving.
        self._connection = "disconnected"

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

            self._hub, self._link = hub, link
            # In case it was still driving when an earlier connection dropped.
            self.stop()
            self._connection = "connected"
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

    def stop(self):
        """
        Brake every motor now.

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
        self._link.write(HUB_HANDLE, MsgPortOutput(port, command, values).bytes())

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
        }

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
