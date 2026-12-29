"""
hub_link.py: the Bluetooth pipe between this Mac and the LEGO hub.

Why this file exists
--------------------
pylgbst knows the LEGO hub's language, but its own Bluetooth code calls
bleak.discover(), which newer versions of bleak removed. So we keep pylgbst
for everything else and give it this small replacement pipe.

pylgbst is ordinary code that waits for each step to finish. bleak is "async"
code that needs an event loop. We run bleak's loop in a background thread, and
pass work to it from the ordinary code.
"""

import asyncio
import logging
import queue
import threading

from bleak import BleakClient, BleakScanner
from pylgbst.comms import MOVE_HUB_HW_UUID_CHAR, MOVE_HUB_HW_UUID_SERV, Connection

log = logging.getLogger("rover.link")

HUB_NAME = "LEGO Move Hub"

# Time limits, in seconds. Nothing here is allowed to wait for ever.
PERMISSION_TIMEOUT = 60  # time for you to answer the macOS Bluetooth question
SCAN_TIMEOUT = 20        # looking for the hub
CONNECT_TIMEOUT = 15     # opening the connection once the hub is found
WRITE_TIMEOUT = 3        # sending one message

# pylgbst passes this number along with each message. We do not need it,
# because the hub uses one channel for everything.
HUB_HANDLE = 0x0E

# The hub hangs up unless it hears something soon after connecting.
# This message asks for its name, which is harmless.
ASK_FOR_NAME = bytes([0x05, 0x00, 0x01, 0x01, 0x05])


class HubNotFound(Exception):
    """The scan finished without seeing a Move Hub."""


class PermissionNotAnswered(Exception):
    """macOS never told us whether we may use Bluetooth."""


class HubLink(Connection):
    """A Bluetooth connection in the shape that pylgbst expects."""

    def __init__(self, on_closed=None):
        # on_closed is called once, with no arguments, if the connection ends.
        self._on_closed = on_closed
        self._client = None
        self._write_lock = None      # made inside the loop, in _open()
        self._handler = None         # pylgbst's function for incoming messages
        self._incoming = queue.Queue()

        # Start bleak's event loop in the background.
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, name="bluetooth", daemon=True).start()

    # ---- opening and closing ------------------------------------------------

    def open(self):
        """Find the hub and connect. Raises an exception that says what went wrong."""
        limit = PERMISSION_TIMEOUT + SCAN_TIMEOUT + CONNECT_TIMEOUT + 5
        try:
            self._run(self._open(), timeout=limit)
        except BaseException:
            self.disconnect()
            raise

    async def _open(self):
        self._write_lock = asyncio.Lock()
        found = asyncio.Event()
        hubs = []

        def on_seen(device, advert):
            if HUB_NAME in (advert.local_name, device.name):
                hubs.append(device)
                found.set()

        # macOS only shows us devices if we say which service we want.
        scanner = BleakScanner(on_seen, service_uuids=[MOVE_HUB_HW_UUID_SERV])

        # The first time, macOS asks you for permission and this line waits.
        try:
            await asyncio.wait_for(scanner.start(), PERMISSION_TIMEOUT)
        except asyncio.TimeoutError:
            raise PermissionNotAnswered() from None

        try:
            await asyncio.wait_for(found.wait(), SCAN_TIMEOUT)
        except asyncio.TimeoutError:
            raise HubNotFound() from None
        finally:
            await scanner.stop()

        self._client = BleakClient(
            hubs[0],
            disconnected_callback=lambda client: self._closed(),
            timeout=CONNECT_TIMEOUT,
        )
        await self._client.connect()

    def disconnect(self):
        """Close the connection. Safe to call more than once."""
        if self._client is not None and self._client.is_connected:
            try:
                self._run(self._client.disconnect(), timeout=5)
            except Exception as error:
                log.warning("Problem while disconnecting: %r", error)
        self._incoming.put(None)  # tells the reader thread to finish

    def _closed(self):
        """bleak calls this whenever the connection ends, for any reason."""
        self._incoming.put(None)
        if self._on_closed is not None:
            # A new thread, so slow code cannot hold up the Bluetooth loop.
            threading.Thread(target=self._on_closed, daemon=True).start()

    def is_alive(self):
        return self._client is not None and self._client.is_connected

    # ---- the parts pylgbst calls --------------------------------------------

    def set_notify_handler(self, handler):
        self._handler = handler

    def enable_notifications(self):
        """Ask the hub to start talking. Its messages wait until start_reading()."""
        self._run(
            self._client.start_notify(
                MOVE_HUB_HW_UUID_CHAR,
                lambda sender, data: self._incoming.put(bytes(data)),
            ),
            timeout=CONNECT_TIMEOUT,
        )
        self.write(HUB_HANDLE, ASK_FOR_NAME)

    def start_reading(self):
        """
        Begin passing the hub's messages to pylgbst.

        This is separate because pylgbst sets motor_A, led and so on to None
        while it starts up. If the hub announced its motors before that, they
        would be wiped out again.
        """
        threading.Thread(target=self._read_messages, name="hub-reader", daemon=True).start()

    def write(self, handle, data):
        """Send one message to the hub."""
        if not self.is_alive():
            raise ConnectionError("The hub is not connected.")
        self._run(self._write(bytes(data)), timeout=WRITE_TIMEOUT)

    async def _write(self, data):
        # bleak cannot send two messages at once on a Mac, so take turns.
        async with self._write_lock:
            await self._client.write_gatt_char(MOVE_HUB_HW_UUID_CHAR, data, response=True)

    # ---- helpers ------------------------------------------------------------

    def _read_messages(self):
        """Pass each message from the hub to pylgbst, one at a time."""
        while True:
            data = self._incoming.get()
            if data is None:
                return
            try:
                self._handler(HUB_HANDLE, data)
            except Exception as error:
                # One odd message must not stop us hearing the rest.
                log.warning("Could not read hub message %s: %r", data.hex(), error)

    def _run(self, coroutine, timeout):
        """Run some async work on the Bluetooth thread and wait for the answer."""
        future = asyncio.run_coroutine_threadsafe(coroutine, self._loop)
        try:
            return future.result(timeout)
        except TimeoutError:
            future.cancel()
            raise TimeoutError("The hub took too long to answer.") from None
