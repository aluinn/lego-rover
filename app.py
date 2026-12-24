"""
app.py: starts everything. Run it with:  python app.py

It is a small web server that only this Mac can reach. It serves the page in
static/ and passes the page's requests to the rover. The rover itself lives in
rover.py (real) and sim.py (simulator).
"""

import logging
import signal
import sys
import threading
import time
import webbrowser
from collections import deque

from flask import Flask, jsonify, request
from werkzeug.exceptions import HTTPException
from werkzeug.serving import make_server

import config
from calibration import Calibration, CalibrationError
from help_text import connection_help
from history import History
from rover import Rover
from safety import MoveRefused
from sim import SimRover

HOST = "127.0.0.1"   # this Mac only, never the rest of the network
PORT = 17101         # the LEGO Boost set number (macOS already uses port 5000)
PAGE_TIMEOUT = 3     # seconds without hearing from the page before we stop
HOLD_TIMEOUT = 1     # the same, but while a drive button is being held
LOG_LENGTH = 200     # how many command log entries to keep

log = logging.getLogger("rover.app")


class Busy(Exception):
    """Something else is already using the rover."""


class Control:
    """Decides which rover is in use, which page is in charge, and who may act."""

    def __init__(self, real, simulator, history=None):
        self.rovers = {"real": real, "simulator": simulator}
        self.mode = "simulator"
        self.page = None                    # the id of the page in charge
        self.last_heard = time.monotonic()  # when that page last spoke to us
        self.doing = None                   # the action in progress, if any
        self.calibration = None             # a Calibration while that screen is open
        self.history = history              # writes to logs/, or None in tests
        self._held = None                   # the id of the button press being held
        self._released = deque(maxlen=50)   # ids of button presses that have ended
        self._turn = threading.Lock()       # held by whoever is using the rover
        self._entries = []
        self._next_id = 1
        self._entries_lock = threading.Lock()
        self._was_lost = False

    @property
    def rover(self):
        return self.rovers[self.mode]

    # ---- the command log ----------------------------------------------------

    def note(self, kind, text, **details):
        """
        Add a line to the command log, and to the file in logs/.
        kind is "manual" or "error". Any details only go in the file.
        """
        if self.history:
            self.history.write(self.mode, kind, text, **details)
        with self._entries_lock:
            self._entries.append({
                "id": self._next_id, "kind": kind, "mode": self.mode, "text": text,
            })
            self._next_id += 1
            del self._entries[:-LOG_LENGTH]

    def entries_after(self, last_id):
        with self._entries_lock:
            return [entry for entry in self._entries if entry["id"] > last_id]

    # ---- one thing at a time ------------------------------------------------

    def act(self, name, work):
        """Run one action. Refuses if another is still going. STOP never waits here."""
        if not self._turn.acquire(blocking=False):
            raise Busy(f"Please wait: still busy with {self.doing or 'something else'}.")
        self.doing = name
        try:
            return work()
        finally:
            self.doing = None
            self._turn.release()

    # ---- what the page can ask for ------------------------------------------

    def open_page(self, page):
        """A page has just loaded. It takes over, and always starts in the simulator."""
        self.page = page
        self.last_heard = time.monotonic()
        self.let_go()

    def close_page(self, page):
        """The page has closed. Stop, disconnect, and go back to the simulator."""
        if page == self.page:
            self.page = None
            self.let_go()

    def let_go(self):
        """Stop and disconnect everything, and go back to the simulator."""
        self._released.append(self._held)
        if self.doing in ("driving", "calibrating"):
            try:
                self.rover.stop()
            except Exception as error:
                log.warning("Problem while stopping the rover: %r", error)
            # The move now ends by itself. Give it a moment to write down how far
            # it got, while we still know which rover it was.
            if self._turn.acquire(timeout=1):
                self._turn.release()
        self.close_calibration()
        for rover in self.rovers.values():
            try:
                self._leave(rover)
            except Exception as error:
                log.warning("Problem while letting go of the rover: %r", error)
        self.mode = "simulator"

    @staticmethod
    def _leave(rover):
        """Disconnect, unless the connection was lost: that warning must stay up."""
        if rover.status()["connection"] != "lost":
            rover.disconnect()  # this stops the motors first

    def hub_is_off(self):
        """You have confirmed the hub is off, so the warning can go."""
        self.rovers["real"].disconnect()
        self.note("manual", "You confirmed the hub is off")

    def set_mode(self, mode):
        def work():
            if mode != self.mode:
                self.close_calibration()
                self._leave(self.rover)
                self.mode = mode
        self.act("changing mode", work)

    def connect(self):
        page = self.page
        rover = self.rover

        def work():
            if self.mode == "real":
                log.info("Asking macOS for Bluetooth. If Python quits here, "
                         "see Troubleshooting in README.md.")
            rover.connect()
            if self.page != page:  # the page closed while we were connecting
                rover.disconnect()
                return
            self.note("manual", "Connected")
        self.act("connecting", work)

    def disconnect(self):
        def work():
            self.close_calibration()
            self.rover.disconnect()
            self.note("manual", "Disconnected")
        self.act("disconnecting", work)

    def blink(self):
        def work():
            self.rover.blink_light()
            self.note("manual", "Blinked the light")
        self.act("blinking the light", work)

    def stop(self):
        """STOP does not wait for its turn, so it works during anything else."""
        self._released.append(self._held)
        self.rover.stop()
        self.note("manual", "Stop")

    # ---- driving ------------------------------------------------------------

    def hold(self, press, direction):
        """
        Drive for as long as a button or arrow key is held down.

        press is an id the page makes up for this one press. If the release
        arrives before the press does, the id is already in _released and
        nothing moves.
        """
        def still_held():
            heard_lately = time.monotonic() - self.last_heard < HOLD_TIMEOUT
            return press not in self._released and heard_lately

        def work():
            if not still_held():
                return None
            self._held = press
            try:
                return self.note_move(self.rover.hold(direction, still_held))
            finally:
                self._held = None
        return self.act("driving", work)

    def release(self, press):
        """The button was let go."""
        self._released.append(press)
        if press and press == self._held:
            self.rover.stop()  # brake now, without waiting for the next check

    def note_move(self, result):
        self.note(
            "error" if result.problem else "manual", result.message,
            command=result.command, moved=result.moved, finished=result.finished,
        )
        return result

    def reset_path(self):
        self.act("resetting the path", self.rover.reset_path)

    # ---- calibration --------------------------------------------------------

    def open_calibration(self):
        if self.mode != "real" or self.rover.status()["connection"] != "connected":
            raise CalibrationError("Connect to the real rover first.")
        if self.calibration is None:
            self.calibration = Calibration(self.rover)

    def close_calibration(self):
        """Close without saving, and go back to the old settings."""
        if self.calibration:
            self.calibration.cancel()
            self.calibration = None

    def calibrate(self, action, answer):
        """Do one thing on the calibration screen."""
        if action == "open":
            return self.act("opening calibration", self.open_calibration)
        if action == "close":
            return self.act("closing calibration", self.close_calibration)
        calibration = self.calibration
        if calibration is None:
            raise CalibrationError("Open the calibration screen first.")

        def test():
            return self.note_move(calibration.test())

        def save():
            calibration.save()
            self.calibration = None
            self.rover.reset_path()
            self.note("manual", "Saved the calibration", settings=self.rover.settings)

        work = {
            "test": test,
            "answer": lambda: calibration.answer(answer.get("saw"), answer.get("amount")),
            "repeat": lambda: calibration.repeat(answer.get("step")),
            "save": save,
        }.get(action)
        if work is None:
            raise CalibrationError("There is no such button.")
        return self.act("calibrating", work)

    # ---- what the page shows ------------------------------------------------

    def status(self, last_id=0):
        return {
            "mode": self.mode,
            "doing": self.doing,
            "may_be_moving": self.rovers["real"].status()["connection"] == "lost",
            "log": self.entries_after(last_id),
            "calibrated": self.rovers["real"].settings["calibrated"],
            "calibration": self.calibration.status() if self.calibration else None,
            **self.rover.status(),
        }

    # ---- the watchdog -------------------------------------------------------

    def check(self):
        """Runs twice a second in the background, looking for trouble."""
        connection = self.rover.status()["connection"]

        lost = self.rovers["real"].status()["connection"] == "lost"
        if lost and not self._was_lost:
            self.note("error", "Bluetooth connection lost")
        self._was_lost = lost

        silent_for = time.monotonic() - self.last_heard
        if self.page and connection == "connected" and silent_for > PAGE_TIMEOUT:
            log.warning("The page has gone quiet, so the motors were told to stop.")
            self.last_heard = time.monotonic()  # check again in a few seconds
            self.rover.stop()

    def watch(self):
        while True:
            time.sleep(0.5)
            try:
                self.check()
            except Exception as error:
                log.warning("Watchdog problem: %r", error)


def make_app(control, port=PORT):
    """Build the web server. The tests call this with a pretend rover."""
    app = Flask(__name__)
    our_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    our_origins = {f"http://{host}" for host in our_hosts}

    # ---- keeping other websites out -----------------------------------------

    @app.before_request
    def refuse_other_websites():
        # Another site could point its own name at 127.0.0.1, so check the name.
        if request.host not in our_hosts:
            return problem("This page only works at its own address.", 403)
        # Browsers say which site a request came from.
        origin = request.headers.get("Origin")
        if origin is not None and origin not in our_origins:
            return problem("Requests from other websites are refused.", 403)
        if request.path.startswith("/api/"):
            # Other sites cannot add this header, so it proves the page is ours.
            page = request.headers.get("X-Rover-Page")
            if not page:
                return problem("Requests from other websites are refused.", 403)
            # Any of our pages may press STOP. Only the newest may do more.
            if request.path not in ("/api/hello", "/api/bye", "/api/stop"):
                if control.page is None:
                    # We restarted while the page stayed open.
                    return problem("Please say hello first.", 409, say_hello=True)
                if page != control.page:
                    return problem("The rover page is open somewhere else.", 409, taken_over=True)
                control.last_heard = time.monotonic()

    @app.after_request
    def add_safety_headers(response):
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
            "img-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    def problem(message, code, **extra):
        response = jsonify(ok=False, message=message, **extra)
        response.status_code = code
        return response

    @app.errorhandler(Exception)
    def something_failed(error):
        if isinstance(error, HTTPException):
            return problem(error.description, error.code)
        if isinstance(error, Busy):
            return problem(str(error), 409)
        if isinstance(error, CalibrationError):
            return problem(str(error), 400)
        if isinstance(error, MoveRefused):
            control.note("error", str(error))
            return problem(str(error), 400)
        log.error("Unexpected problem: %r", error)
        control.note("error", str(error) or type(error).__name__)
        return problem(str(error) or type(error).__name__, 500)

    # ---- the page -----------------------------------------------------------

    @app.get("/")
    def page():
        return app.send_static_file("index.html")

    @app.post("/api/hello")
    def hello():
        control.open_page(request.headers["X-Rover-Page"])
        return jsonify(ok=True)

    @app.post("/api/bye")
    def bye():
        control.close_page(request.headers["X-Rover-Page"])
        return jsonify(ok=True)

    @app.get("/api/status")
    def status():
        return jsonify(ok=True, **control.status(request.args.get("after", 0, type=int)))

    @app.post("/api/mode")
    def mode():
        wanted = (request.get_json(silent=True) or {}).get("mode")
        if wanted not in control.rovers:
            return problem("The mode must be simulator or real.", 400)
        control.set_mode(wanted)
        return jsonify(ok=True)

    @app.post("/api/connect")
    def connect():
        try:
            control.connect()
        except Busy:
            raise
        except Exception as error:
            advice = connection_help(error)
            log.warning("Could not connect: %r", error)
            control.note("error", advice["title"])
            return jsonify(ok=False, message=advice["title"], help=advice)
        return jsonify(ok=True)

    @app.post("/api/disconnect")
    def disconnect():
        control.disconnect()
        return jsonify(ok=True)

    @app.post("/api/blink")
    def blink():
        control.blink()
        return jsonify(ok=True)

    def moved(result):
        """Tell the page how a move went."""
        if result is None:  # the button was released before the move began
            return jsonify(ok=True)
        return jsonify(ok=not result.problem, message=result.message, danger=result.danger)

    @app.post("/api/hold")
    def hold():
        asked = request.get_json(silent=True) or {}
        press = asked.get("press")
        if not isinstance(press, str) or not press:
            return problem("Each press needs an id.", 400)
        return moved(control.hold(press, asked.get("direction")))

    @app.post("/api/release")
    def release():
        control.release((request.get_json(silent=True) or {}).get("press"))
        return jsonify(ok=True)

    @app.post("/api/reset-path")
    def reset_path():
        control.reset_path()
        return jsonify(ok=True)

    @app.post("/api/calibration/<action>")
    def calibrate(action):
        result = control.calibrate(action, request.get_json(silent=True) or {})
        return moved(result if action == "test" else None)

    @app.post("/api/hub-is-off")
    def hub_is_off():
        control.hub_is_off()
        return jsonify(ok=True)

    @app.post("/api/stop")
    def stop():
        was_connected = control.rover.status()["connection"] == "connected"
        try:
            control.stop()
        except Exception as error:
            log.error("STOP failed: %r", error)
            control.note("error", f"Stop failed: {error}")
            # "danger" tells the page to say: switch the hub off by hand.
            return problem(str(error), 502, danger=was_connected)
        return jsonify(ok=True)

    return app


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)  # hide a line per request

    control = Control(real=Rover(config.load()), simulator=SimRover(), history=History())
    address = f"http://{HOST}:{PORT}"
    try:
        # threaded=True gives every request its own thread, so a slow action
        # such as connecting never holds up STOP.
        server = make_server(HOST, PORT, make_app(control), threaded=True)
    except (OSError, SystemExit):
        sys.exit(f"Port {PORT} is already in use. Is the rover page already running in another window?")

    # Treat Ctrl+C, "quit" and "terminal window closed" all the same way.
    def interrupt(*_):
        raise KeyboardInterrupt
    for ending in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(ending, interrupt)

    threading.Thread(target=control.watch, daemon=True).start()
    print(f"\n  Rover page: {address}\n  Press Ctrl+C here to stop.\n")
    if "--no-browser" not in sys.argv:
        webbrowser.open(address)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        # Ignore a second Ctrl+C, so it cannot interrupt the stop command.
        for ending in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(ending, signal.SIG_IGN)
        print("\n  Stopping the motors and disconnecting...")
        control.let_go()
        print("  Done.")


if __name__ == "__main__":
    main()
