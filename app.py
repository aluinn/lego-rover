"""
app.py: starts everything. Run it with:  python app.py

It is a small web server that only this Mac can reach. It serves the page in
static/ and passes the page's requests to the rover. The rover itself lives in
rover.py (real) and sim.py (simulator).
"""

import io
import logging
import signal
import sys
import threading
import time
import uuid
import webbrowser
from collections import deque

from flask import Flask, abort, jsonify, request, send_file, send_from_directory
from werkzeug.exceptions import HTTPException
from werkzeug.serving import make_server

from driving import config
from experiment import graphs
from model import pilot
from experiment import report
from experiment import results
from driving.calibration import Calibration, CalibrationError
from driving.help_text import MODEL_HELP, connection_help
from driving.history import History
from experiment.measure import Measuring, MeasureError
from model.pilot import Cancelled, NoModel, Pilot, PilotError
from driving.rover import Rover
from driving.safety import MoveRefused
from driving.sim import SimRover

HOST = "127.0.0.1"   # this Mac only, never the rest of the network
PORT = 17101         # the LEGO Boost set number (macOS already uses port 5000)
PAGE_TIMEOUT = 3     # seconds without hearing from the page before we stop
HOLD_TIMEOUT = 1     # the same, but while a drive button is being held
LOG_LENGTH = 200     # how many command log entries to keep
MAX_LETTERS = 500    # longest instruction

log = logging.getLogger("rover.app")


class Busy(Exception):
    """Something else is already using the rover."""


class Control:
    """Decides which rover is in use, which page is in charge, and who may act."""

    def __init__(self, real, simulator, history=None, load_model=pilot.load, results_folder=results.FOLDER):
        self.rovers = {"real": real, "simulator": simulator}
        self.pilots = {mode: Pilot(rover) for mode, rover in self.rovers.items()}
        self.load_model = load_model
        self._model = None                  # (our mini model, how it was trained), once loaded
        self._model_lock = threading.Lock()
        self.approve_moves = False          # ask before each of the model's moves
        self.question = None                # the move waiting for a yes or no
        self._plan = None                   # an Event for the current instruction,
                                            # set when it must be cancelled
        self.mode = "simulator"
        self.page = None                    # the id of the page in charge
        self.last_heard = time.monotonic()  # when that page last spoke to us
        self.doing = None                   # the action in progress, if any
        self.calibration = None             # a Calibration while that screen is open
        self.measuring = None               # a Measuring while the scoring screen is open
        self.results_folder = results_folder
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
        kind is "manual" for what you do, "error" for problems, and for the
        language model "instruction", "plan", "command", "result" or "model".
        Any details only go in the file.
        """
        self.record(kind, text, **details)
        with self._entries_lock:
            self._entries.append({
                "id": self._next_id, "kind": kind, "mode": self.mode, "text": text,
                "failed": details.get("failed", False),
            })
            self._next_id += 1
            del self._entries[:-LOG_LENGTH]

    def record(self, kind, text, **details):
        """Write to the file in logs/, but not to the page."""
        if self.history:
            self.history.write(self.mode, kind, text, **details)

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
        self.cancel_plan()
        if self.doing in ("driving", "calibrating", "your instruction", "a scored try"):
            try:
                self.rover.stop()
            except Exception as error:
                log.warning("Problem while stopping the rover: %r", error)
            # The move now ends by itself. Give it a moment to write down how far
            # it got, while we still know which rover it was.
            if self._turn.acquire(timeout=1):
                self._turn.release()
        self.close_calibration()
        self.close_measuring()
        for rover in self.rovers.values():
            try:
                self._leave(rover)
            except Exception as error:
                log.warning("Problem while letting go of the rover: %r", error)
        self.mode = "simulator"
        self.approve_moves = False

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
                self.close_measuring()
                self._leave(self.rover)
                self.mode = mode
                # Always start with approval on for the real rover.
                self.approve_moves = mode == "real"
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
            self.close_measuring()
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
        had_plan = self.cancel_plan()
        self.rover.stop()
        self.note("manual", "Stop. The rest of the plan is cancelled." if had_plan else "Stop")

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

    # ---- the language model -------------------------------------------------

    def get_model(self):
        """Our mini model, loaded the first time it is needed. Raises NoModel."""
        with self._model_lock:
            if self._model is None:
                self._model = self.load_model()
            return self._model

    def warm_up(self):
        """Load the model early, so your first instruction does not have to wait."""
        try:
            self.get_model()
        except Exception as error:
            log.warning("The mini model is not ready. %s", error)

    def instruct(self, text):
        """
        Give the language model an instruction. This returns straight away. The
        plan runs in the background, and the page follows it in the log.
        """
        text = text.strip() if isinstance(text, str) else ""
        if not 0 < len(text) <= MAX_LETTERS:
            raise MoveRefused(f"Type an instruction of up to {MAX_LETTERS} letters.")
        if self.measuring:
            raise MoveRefused("Close the scoring screen first.")
        self._start_plan("your instruction", text, tell=self.note)

    def _start_plan(self, doing, text, tell, always_ask=False, ended=lambda problem=None: None):
        """
        Load the model, then follow an instruction in the background.
        tell hears everything that happens. ended is called at the end, with a
        reason if the plan did not finish.
        """
        if self.rover.status()["connection"] != "connected":
            raise MoveRefused("Connect first.")
        if self.calibration:
            raise MoveRefused("Finish calibrating first.")
        if not self._turn.acquire(blocking=False):
            raise Busy(f"Please wait: still busy with {self.doing or 'something else'}.")
        self.doing = doing
        plan = self._plan = threading.Event()
        pilot = self.pilots[self.mode]
        try:
            # The model can take a few seconds to load the first time. STOP already
            # works, because the plan exists, and nothing has moved yet.
            model, about = self.get_model()
        except BaseException:
            self._end_plan()
            raise
        threading.Thread(
            target=self._follow, args=(text, pilot, model, about["name"], plan, tell, always_ask, ended), daemon=True,
        ).start()

    def _end_plan(self):
        self._plan = None
        self.doing = None
        self._turn.release()

    def _follow(self, text, pilot, model, name, plan, tell, always_ask, ended):
        """Runs in the background until the model has finished or been stopped."""
        problem = None
        try:
            self.note("instruction", text, model=name, approve_moves=always_ask or self.approve_moves)
            pilot.follow(
                text, model, name, tell=tell, cancelled=plan.is_set,
                may_move=lambda command, words: self._may_move(command, words, plan, always_ask),
            )
        except Cancelled:
            problem = "STOP was pressed."  # whoever cancelled it has already said so
        except Exception as error:
            log.warning("The plan ended early: %r", error)
            problem = str(error) if isinstance(error, PilotError) else f"Something went wrong: {error}"
            self.note("error", problem)
            try:
                self.rover.stop()
            except Exception as stop_error:
                log.error("Could not stop after a problem: %r", stop_error)
        finally:
            ended(problem)
            self._end_plan()

    def cancel_plan(self):
        """Stop the language model doing anything more. Returns True if it was."""
        plan = self._plan
        if plan is None:
            return False
        plan.set()
        return True

    def _may_move(self, command, words, plan, always_ask=False):
        """Ask you about a move, if approval is on. Waits for your answer."""
        if not (always_ask or self.approve_moves):
            return True
        question = {"id": str(uuid.uuid4()), "command": command, "words": words, "answer": None}
        self.question = question
        try:
            while question["answer"] is None and not plan.is_set():
                time.sleep(0.05)
        finally:
            self.question = None
        allowed = question["answer"] is True
        if not plan.is_set():
            self.record("approval", f"{'Approved' if allowed else 'Said no to'} {command}")
        return allowed

    def answer(self, question_id, allowed):
        """
        Your answer to a move that is waiting. The id makes sure that a late
        click can never approve a different move.
        """
        question = self.question
        if question is None or question["id"] != question_id:
            raise Busy("That move is no longer waiting.")
        question["answer"] = allowed is True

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

    # ---- scoring the rover by hand ------------------------------------------

    def open_measuring(self):
        if self.rover.status()["connection"] != "connected":
            raise MeasureError("Connect first.")
        if self.calibration:
            raise MeasureError("Finish calibrating first.")
        real = self.mode == "real"
        if real and not self.rover.settings["calibrated"]:
            raise MeasureError("Calibrate the rover first, or its distances will mean nothing.")
        if self.measuring is None:
            _, about = self.get_model()
            # In the simulator this is only practice, so there is no folder to save in.
            folder = self.results_folder / "real" if real else None
            self.measuring = Measuring(about["name"], folder, self._conditions if real else dict)

    def close_measuring(self):
        if self.measuring:
            self.measuring.close()
            self.measuring = None

    def _conditions(self):
        """Saved with every real try, so you can describe the rover in a paper."""
        settings = self.rovers["real"].settings
        return {
            "battery": self.rovers["real"].status()["battery"], "speed": settings["speed"],
            "cm_per_wheel_turn": round(settings["cm_per_wheel_turn"], 2),
            "degrees_per_wheel_turn": round(settings["degrees_per_wheel_turn"], 1),
        }

    def measure(self, action, answer):
        """Do one thing on the scoring screen."""
        if action == "open":
            return self.act("opening the scoring screen", self.open_measuring)
        if action == "close":
            if self.doing == "a scored try":
                raise MeasureError("Press STOP first, then close.")
            return self.act("closing the scoring screen", self.close_measuring)
        measuring = self.measuring
        if measuring is None:
            raise MeasureError("Open the scoring screen first.")
        if action == "measured":  # the plan is waiting for this, so do not wait for a turn
            return measuring.measured(answer.get("saw"), answer.get("amount"))
        if action == "go":
            return self._start_try(measuring)

        def score():
            measuring.save() if action == "save" else measuring.count_as_fail()
            self._note_try(measuring)

        def do_not_count():
            measuring.do_not_count(answer.get("reason"))
            self._note_try(measuring)

        work = {
            "begin": lambda: measuring.begin(answer.get("set"), answer.get("repeats")),
            "carry-on": lambda: measuring.carry_on(answer.get("file")),
            "skip": measuring.skip,
            "save": score,
            "fail": score,
            "do-not-count": do_not_count,
            "next": measuring.next,
        }.get(action)
        if work is None:
            raise MeasureError("There is no such button.")
        return self.act("scoring", work)

    def _note_try(self, measuring):
        line = measuring.lines[-1]
        words = {"pass": "Pass", "fail": "Fail", "void": "Not counted"}[line["result"]]
        self.note("manual", f"Instruction {line['id']}, try {line['try']}: {words}. {line['reason']}", measured=line)

    def _start_try(self, measuring):
        """Drive one try. It waits for you before each move, and again after it."""
        measuring.go()

        def tell(kind, text, **details):
            self.note(kind, text, **details)
            measuring.hear(kind, text, details, cancelled=self._plan.is_set)

        try:
            self.rover.reset_path()  # the map shows just this try
            self._start_plan("a scored try", measuring.instruction["say"], tell, always_ask=True, ended=measuring.ended)
        except BaseException:
            measuring.step = "ready"  # nothing began, so it can be started again
            raise

    # ---- what the page shows ------------------------------------------------

    def status(self, last_id=0):
        return {
            "mode": self.mode,
            "doing": self.doing,
            "may_be_moving": self.rovers["real"].status()["connection"] == "lost",
            "log": self.entries_after(last_id),
            "calibrated": self.rovers["real"].settings["calibrated"],
            "calibration": self.calibration.status() if self.calibration else None,
            "measuring": self.measuring.status() if self.measuring else None,
            "model": self._model[1]["name"] if self._model else "Mini model",
            "approve_moves": self.approve_moves,
            "question": self._question_status(),
            **self.rover.status(),
        }

    def _question_status(self):
        question = self.question
        return {key: question[key] for key in ("id", "command", "words")} if question else None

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
            if self.cancel_plan():
                self.note("error", "The page went quiet, so the plan was cancelled")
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
    app.json.sort_keys = False  # keep simple, multi-step, ambiguous, impossible in that order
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
            # Any of our pages may press STOP or read results. Only the newest may do more.
            if request.path not in ("/api/hello", "/api/bye", "/api/stop", "/api/results"):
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
        if isinstance(error, (CalibrationError, MeasureError)):
            return problem(str(error), 400)
        if isinstance(error, NoModel):
            return problem(str(error), 400, help={**MODEL_HELP, "reason": str(error)})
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

    @app.get("/results")
    def results_page():
        return app.send_static_file("results.html")

    @app.get("/api/results")
    def all_results():
        everything = results.all_runs(control.results_folder)
        for mode, found in everything.items():
            for run in found["runs"]:
                run["graphs"] = [{"name": graph.name, "title": graph.title, "caption": graph.caption}
                                 for graph in graphs.for_run(run, mode, everything)]
        return jsonify(ok=True, results=everything)

    @app.get("/results/<any(simulator, real):mode>/<name>.csv")
    def raw_results(mode, name):
        # send_from_directory never leaves the folder it is given.
        return send_from_directory(control.results_folder / mode, f"{name}.csv", as_attachment=True)

    @app.get("/graphs/<any(simulator, real):mode>/<run_name>/<graph_name>.<any(png, csv):kind>")
    def one_graph(mode, run_name, graph_name, kind):
        """A graph's picture, or its numbers. Add ?save to download the picture."""
        everything = results.all_runs(control.results_folder)
        run = next((run for run in everything[mode]["runs"] if run["file"] == f"{run_name}.csv"), None)
        graph = next((one for one in graphs.for_run(run, mode, everything) if one.name == graph_name), None) if run else None
        if graph is None:
            abort(404)
        content, mimetype = (graphs.picture(graph), "image/png") if kind == "png" else (graphs.numbers(graph), "text/csv")
        return send_file(
            io.BytesIO(content), mimetype, as_attachment=kind == "csv" or "save" in request.args,
            download_name=f"{mode}-{run_name}-{graph_name}.{kind}",
        )

    @app.get("/results/rover-results.docx")
    def word_file():
        content = report.build(results.all_runs(control.results_folder))
        return send_file(
            io.BytesIO(content), "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            as_attachment=True, download_name="rover-results.docx",
        )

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

    @app.post("/api/instruct")
    def instruct():
        control.instruct((request.get_json(silent=True) or {}).get("text"))
        return jsonify(ok=True)

    @app.post("/api/answer")
    def answer():
        given = request.get_json(silent=True) or {}
        control.answer(given.get("id"), given.get("allowed"))
        return jsonify(ok=True)

    @app.post("/api/approve-moves")
    def approve_moves():
        wanted = (request.get_json(silent=True) or {}).get("on")
        if not isinstance(wanted, bool):
            return problem("Approval must be on or off.", 400)
        control.approve_moves = wanted
        return jsonify(ok=True)

    @app.post("/api/calibration/<action>")
    def calibrate(action):
        result = control.calibrate(action, request.get_json(silent=True) or {})
        return moved(result if action == "test" else None)

    @app.post("/api/measure/<action>")
    def measure(action):
        control.measure(action, request.get_json(silent=True) or {})
        return jsonify(ok=True)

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
    logging.getLogger("werkzeug").setLevel(logging.WARNING)  # hide a line for every request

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
    threading.Thread(target=control.warm_up, daemon=True).start()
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
