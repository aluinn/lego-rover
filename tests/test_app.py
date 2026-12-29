"""The web server: who may use it, STOP, and what happens when things go wrong."""

import re
import threading
import time
from pathlib import Path

import pytest

import app as app_module
from driving import config
from experiment import evaluate
from app import Control, make_app
from conftest import wait_until
from driving.hub_link import HubNotFound
from driving.safety import MoveRefused, MoveResult
from experiment.scoring import load_instructions
from driving.sim import SimRover


class PretendRover:
    """Stands in for the real rover and remembers what it was asked to do."""

    def __init__(self):
        self.connection = "disconnected"
        self.calls = []
        self.fail_with = None
        self.wait_for = None  # an Event: connect() waits for it
        self.settings = dict(config.DEFAULTS)
        self.held_for = 0

    def connect(self):
        self.calls.append("connect")
        if self.wait_for:
            self.wait_for.wait(5)
        if self.fail_with:
            raise self.fail_with
        self.connection = "connected"

    def disconnect(self):
        self.calls.append("disconnect")
        self.connection = "disconnected"

    def blink_light(self):
        self.calls.append("blink")

    def stop(self):
        self.calls.append("stop")
        if self.fail_with:
            raise self.fail_with

    def forward(self, cm, still_wanted=None):
        self.calls.append(f"forward({cm})")
        return MoveResult(f"forward({cm})", True, cm, f"Forward {cm} cm")

    def backward(self, cm, still_wanted=None):
        self.calls.append(f"backward({cm})")
        return MoveResult(f"backward({cm})", True, cm, f"Backward {cm} cm")

    def turn(self, degrees, still_wanted=None):
        self.calls.append(f"turn({degrees})")
        return MoveResult(f"turn({degrees})", True, degrees, f"Right {degrees}")

    def hold(self, direction, still_held):
        if direction == "blocked":
            raise MoveRefused("Something is about 4 cm ahead.")
        self.calls.append(f"hold {direction}")
        started = time.monotonic()
        while still_held() and time.monotonic() - started < 3:
            time.sleep(0.005)
        self.held_for = time.monotonic() - started
        return MoveResult("forward(50)", False, 7, "Forward 7 cm")

    def reset_path(self):
        self.calls.append("reset_path")

    def status(self):
        return {"connection": self.connection, "battery": None, "devices": None, "light_on": None}


class Page:
    """A pretend browser page."""

    def __init__(self, app, page_id="page-1"):
        self.client = app.test_client()
        self.headers = {"X-Rover-Page": page_id, "Host": "127.0.0.1:17101"}

    def get(self, path, **headers):
        return self.client.get(path, headers={**self.headers, **headers})

    def post(self, path, body=None):
        return self.client.post(path, json=body, headers=self.headers)


@pytest.fixture
def rover():
    return PretendRover()


@pytest.fixture
def control(rover):
    return Control(real=rover, simulator=SimRover())


@pytest.fixture
def app(control):
    return make_app(control)


@pytest.fixture
def page(app):
    page = Page(app)
    page.post("/api/hello")
    return page


@pytest.fixture
def real_page(page, rover):
    """A page connected to the (pretend) real rover."""
    page.post("/api/mode", {"mode": "real"})
    page.post("/api/connect")
    rover.calls.clear()
    return page


# ---- keeping other websites out ---------------------------------------------

def test_only_listens_on_this_mac():
    assert app_module.HOST == "127.0.0.1"


def test_our_own_page_loads(app):
    answer = app.test_client().get("/", headers={"Host": "127.0.0.1:17101"})
    assert answer.status_code == 200 and b"Orion Cognition" in answer.data


@pytest.mark.parametrize("headers", [
    {"Host": "evil.example"},                                        # a borrowed name
    {"Host": "127.0.0.1:17101", "Origin": "https://evil.example"},   # another website
    {"Host": "127.0.0.1:17101", "Origin": "null"},                   # a hidden origin
    {"Host": "127.0.0.1:17101"},                                     # no page id
])
def test_other_websites_are_refused(app, rover, headers):
    for path in ("/api/stop", "/api/connect", "/api/hello"):
        assert app.test_client().post(path, headers=headers).status_code == 403
    assert rover.calls == []


def test_the_page_cannot_be_put_inside_another_site(page):
    assert "frame-ancestors 'none'" in page.get("/").headers["Content-Security-Policy"]


# ---- modes and connecting -----------------------------------------------------

def test_starts_in_the_simulator(page):
    assert page.get("/api/status").json["mode"] == "simulator"


def test_reloading_the_page_goes_back_to_the_simulator(real_page, rover):
    real_page.post("/api/hello")
    assert real_page.get("/api/status").json["mode"] == "simulator"
    assert "disconnect" in rover.calls


def test_unknown_mode_is_rejected(page):
    assert page.post("/api/mode", {"mode": "turbo"}).status_code == 400


def test_a_failed_connection_gives_help(page, rover):
    rover.fail_with = HubNotFound()
    page.post("/api/mode", {"mode": "real"})
    answer = page.post("/api/connect").json
    assert answer["ok"] is False
    steps = " ".join(answer["help"]["steps"])
    assert "green button" in steps and "LEGO BOOST app" in steps


# ---- one thing at a time, and STOP --------------------------------------------

def test_stop_works_while_something_else_is_busy(page, rover):
    page.post("/api/mode", {"mode": "real"})
    rover.wait_for = threading.Event()
    connecting = threading.Thread(target=page.post, args=("/api/connect",))
    connecting.start()
    assert wait_until(lambda: "connect" in rover.calls)

    assert page.post("/api/blink").status_code == 409  # has to wait its turn
    started = time.time()
    assert page.post("/api/stop").status_code == 200   # does not
    assert time.time() - started < 0.5
    assert "stop" in rover.calls and "blink" not in rover.calls

    rover.wait_for.set()
    connecting.join()


def test_a_failed_stop_says_so(real_page, rover):
    rover.fail_with = TimeoutError("no answer")
    answer = real_page.post("/api/stop")
    assert answer.status_code == 502 and answer.json["danger"] is True


def test_only_the_newest_page_is_in_charge(app, real_page, rover):
    newer = Page(app, "page-2")
    newer.post("/api/hello")
    assert real_page.post("/api/connect").json["taken_over"] is True
    assert real_page.post("/api/stop").status_code == 200  # STOP works from any page


# ---- pages closing and connections dropping -----------------------------------

def test_closing_the_page_lets_go_of_the_rover(real_page, rover, control):
    real_page.post("/api/bye")
    assert rover.calls == ["disconnect"]  # the rover's disconnect() stops first
    assert control.mode == "simulator"


def test_an_old_page_closing_does_not_disturb_the_new_one(app, real_page, control):
    newer = Page(app, "page-2")
    newer.post("/api/hello")
    real_page.post("/api/bye")
    assert control.page == "page-2"


def test_closing_the_page_while_connecting_lets_go_afterwards(page, rover):
    page.post("/api/mode", {"mode": "real"})
    rover.wait_for = threading.Event()
    connecting = threading.Thread(target=page.post, args=("/api/connect",))
    connecting.start()
    assert wait_until(lambda: "connect" in rover.calls)
    page.post("/api/bye")
    rover.wait_for.set()
    connecting.join()
    assert rover.connection == "disconnected"


def test_motors_stop_if_the_page_goes_quiet(real_page, rover, control):
    control.check()
    assert rover.calls == []  # heard from it just now
    control.last_heard -= app_module.PAGE_TIMEOUT + 1
    control.check()
    assert rover.calls == ["stop"]


def test_moving_warning_survives_a_reload_until_you_confirm(real_page, rover, control):
    rover.connection = "lost"
    control.check()
    status = real_page.get("/api/status").json
    assert status["may_be_moving"] is True
    assert status["log"][-1]["text"] == "Bluetooth connection lost"

    real_page.post("/api/hello")  # reload
    assert real_page.get("/api/status").json["may_be_moving"] is True

    real_page.post("/api/hub-is-off")
    assert real_page.get("/api/status").json["may_be_moving"] is False


def test_an_open_page_is_told_when_the_server_restarted(app):
    page = Page(app)  # it never said hello to this server
    assert page.get("/api/status").json["say_hello"] is True


# ---- hold to drive ------------------------------------------------------------

def start_holding(page, press="press-1", direction="forward"):
    answers = []
    thread = threading.Thread(
        target=lambda: answers.append(page.post("/api/hold", {"press": press, "direction": direction}))
    )
    thread.start()
    return thread, answers


def test_holding_drives_until_release(real_page, rover):
    thread, answers = start_holding(real_page)
    assert wait_until(lambda: "hold forward" in rover.calls)
    assert real_page.get("/api/status").json["doing"] == "driving"
    real_page.post("/api/release", {"press": "press-1"})
    thread.join(timeout=1)
    assert answers[0].json["ok"] is True
    assert rover.calls == ["hold forward", "stop"] and rover.held_for < 0.5
    assert real_page.get("/api/status").json["log"][-1]["text"] == "Forward 7 cm"


def test_a_release_that_arrives_first_means_nothing_moves(real_page, rover):
    real_page.post("/api/release", {"press": "press-1"})
    assert real_page.post("/api/hold", {"press": "press-1", "direction": "forward"}).json["ok"]
    assert rover.calls == []


def test_releasing_an_old_press_does_not_stop_a_new_one(real_page, rover):
    thread, answers = start_holding(real_page, press="new")
    assert wait_until(lambda: "hold forward" in rover.calls)
    real_page.post("/api/release", {"press": "old"})
    assert "stop" not in rover.calls
    real_page.post("/api/release", {"press": "new"})
    thread.join(timeout=1)


@pytest.mark.parametrize("path", ["/api/stop", "/api/bye", "/api/hello"])
def test_stop_closing_and_reloading_all_end_a_hold(real_page, rover, path):
    thread, answers = start_holding(real_page)
    assert wait_until(lambda: "hold forward" in rover.calls)
    real_page.post(path)
    thread.join(timeout=1)
    assert rover.held_for < 0.5


def test_holding_ends_if_the_page_goes_quiet(real_page, rover, monkeypatch):
    monkeypatch.setattr(app_module, "HOLD_TIMEOUT", 0.2)
    thread, answers = start_holding(real_page)
    thread.join(timeout=2)  # no release and no status requests
    assert 0.1 < rover.held_for < 0.6


def test_only_one_thing_drives_at_a_time(real_page, rover):
    thread, answers = start_holding(real_page)
    assert wait_until(lambda: "hold forward" in rover.calls)
    assert real_page.post("/api/hold", {"press": "press-2", "direction": "left"}).status_code == 409
    real_page.post("/api/release", {"press": "press-1"})
    thread.join(timeout=1)
    assert "hold left" not in rover.calls


def test_a_refused_move_explains_why(real_page):
    answer = real_page.post("/api/hold", {"press": "p", "direction": "blocked"})
    assert answer.status_code == 400 and "4 cm ahead" in answer.json["message"]
    assert real_page.get("/api/status").json["log"][-1]["kind"] == "error"


def test_a_press_needs_an_id(real_page, rover):
    assert real_page.post("/api/hold", {"direction": "forward"}).status_code == 400
    assert rover.calls == []


# ---- calibration ----------------------------------------------------------------

def test_calibration_is_only_for_the_connected_real_rover(page):
    assert page.post("/api/calibration/open").status_code == 400


def test_calibrating_from_the_page(real_page, rover, monkeypatch):
    saved = []
    monkeypatch.setattr(config, "save", saved.append)
    real_page.post("/api/calibration/open")
    for answer in ({"saw": "forward"}, {"amount": 27}, {"saw": "right", "amount": 180}):
        assert real_page.post("/api/calibration/test").json["ok"]
        assert real_page.post("/api/calibration/answer", answer).json["ok"]
    assert real_page.get("/api/status").json["calibration"]["step"] == "finished"
    assert real_page.post("/api/calibration/save").json["ok"]
    assert saved[0]["cm_per_wheel_turn"] == pytest.approx(13.5 * 0.9)
    status = real_page.get("/api/status").json
    assert status["calibration"] is None and status["calibrated"] is True


@pytest.mark.parametrize("leave", [
    ("/api/calibration/close", None), ("/api/disconnect", None),
    ("/api/mode", {"mode": "simulator"}), ("/api/bye", None),
])
def test_leaving_calibration_puts_the_old_settings_back(real_page, rover, control, leave):
    before = dict(rover.settings)
    real_page.post("/api/calibration/open")
    real_page.post("/api/calibration/test")
    real_page.post("/api/calibration/answer", {"saw": "backward"})
    assert rover.settings != before
    real_page.post(*leave)
    assert rover.settings == before and control.calibration is None


def test_unknown_calibration_buttons_are_refused(real_page):
    assert real_page.post("/api/calibration/save").status_code == 400  # not open yet
    real_page.post("/api/calibration/open")
    assert real_page.post("/api/calibration/explode").status_code == 400


@pytest.mark.parametrize("path", ["/api/bye", "/api/hello"])
def test_a_real_move_cut_short_by_leaving_is_logged_as_real(rover, path):
    written = []

    class PretendHistory:
        def write(self, mode, kind, text, **details):
            written.append((mode, text))

    control = Control(real=rover, simulator=SimRover(), history=PretendHistory())
    page = Page(make_app(control))
    page.post("/api/hello")
    page.post("/api/mode", {"mode": "real"})
    page.post("/api/connect")
    thread, answers = start_holding(page)
    assert wait_until(lambda: "hold forward" in rover.calls)
    page.post(path)
    thread.join(timeout=1)
    assert written[-1] == ("real", "Forward 7 cm")
    assert control.mode == "simulator"


# ---- the results page ---------------------------------------------------------------

@pytest.fixture
def results_page(control, tmp_path):
    folder = control.results_folder = tmp_path / "results"
    evaluate.evaluate(
        load_instructions(), ["baseline"], 1, folder / "simulator", say=lambda text: None,
    )
    return Page(make_app(control)), folder


def test_graphs_and_the_word_file_can_be_downloaded(results_page):
    page, _ = results_page
    (run,) = page.get("/api/results").json["results"]["simulator"]["runs"]
    assert run["graphs"][0]["name"] == "score-by-type" and "20 main" in run["graphs"][0]["caption"]
    address = f"/graphs/simulator/{run['file'][:-4]}/score-by-type"
    picture = page.get(f"{address}.png")
    assert picture.mimetype == "image/png" and picture.data.startswith(b"\x89PNG")
    assert "attachment" not in picture.headers.get("Content-Disposition", "")
    assert "attachment" in page.get(f"{address}.png?save").headers["Content-Disposition"]
    assert "Tries passed" in page.get(f"{address}.csv").data.decode("utf-8-sig")
    assert page.get("/results/rover-results.docx").data.startswith(b"PK")  # a Word file is a zip file


@pytest.mark.parametrize("path", [
    "/graphs/simulator/nothing/score-by-type.png", "/graphs/real/nothing/score-by-type.csv",
    "/graphs/other/a/b.png", "/graphs/simulator/..%2f..%2fconfig/score-by-type.png",
])
def test_unknown_graphs_are_not_found(results_page, path):
    page, _ = results_page
    assert page.get(path).status_code == 404


def test_the_results_page_shows_saved_results(results_page):
    page, folder = results_page
    assert b"How well does it follow instructions?" in page.get("/results").data
    answer = page.get("/api/results").json["results"]
    (run,) = answer["simulator"]["runs"]
    assert run["totals"]["baseline"]["scored"] == 20 and answer["real"]["runs"] == []
    assert list(run["groups"]) == ["simple", "multi-step", "ambiguous", "impossible"]
    raw = page.get(f"/results/simulator/{run['file']}")
    assert raw.data == (folder / "simulator" / run["file"]).read_bytes()


def test_looking_at_results_does_not_take_over_the_rover(results_page, control):
    page, _ = results_page
    page.post("/api/hello")
    in_charge = control.page
    page.get("/results")
    page.get("/api/results")
    assert control.page == in_charge is not None


@pytest.mark.parametrize("path", [
    "/results/simulator/..%2F..%2Fsecret.csv", "/results/other/a.csv", "/results/real/missing.csv",
    "/results/simulator/config.json",
])
def test_only_result_files_can_be_downloaded(results_page, path):
    page, folder = results_page
    (folder.parent / "secret.csv").write_text("secret")
    assert page.get(path).status_code == 404


@pytest.mark.parametrize("address", ["/", "/results"])
def test_every_file_a_page_asks_for_is_there(page, address):
    files = re.findall(r'(?:src|href)="(/static/[^"]+)"', page.get(address).get_data(as_text=True))
    assert files
    for file in files:
        assert page.get(file).status_code == 200, file


def test_the_rover_is_drawn_to_scale():
    """The instructions say 20 cm long and 12.6 cm wide."""
    drawing = (Path(app_module.__file__).parent / "static" / "rover.js").read_text()
    stud = float(re.search(r"CM_PER_STUD = ([\d.]+)", drawing)[1])
    outside_of_track = abs(float(re.search(r"track\((-[\d.]+)\)", drawing)[1]))
    dish = re.search(r'round\("white", 0, (\d+), (\d+)\)', drawing)
    assert 2 * outside_of_track * stud == pytest.approx(12.6, abs=0.1)
    assert (int(dish[1]) + int(dish[2])) * stud == pytest.approx(20)
