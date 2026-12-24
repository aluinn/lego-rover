"""The web server: who may use it, STOP, and what happens when things go wrong."""

import threading
import time

import pytest

import app as app_module
from app import Control, make_app
from conftest import wait_until
from hub_link import HubNotFound
from sim import SimRover


class PretendRover:
    """Stands in for the real rover and remembers what it was asked to do."""

    def __init__(self):
        self.connection = "disconnected"
        self.calls = []
        self.fail_with = None
        self.hold = None  # an Event: connect() waits for it

    def connect(self):
        self.calls.append("connect")
        if self.hold:
            self.hold.wait(5)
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
    rover.hold = threading.Event()
    connecting = threading.Thread(target=page.post, args=("/api/connect",))
    connecting.start()
    assert wait_until(lambda: "connect" in rover.calls)

    assert page.post("/api/blink").status_code == 409  # has to wait its turn
    started = time.time()
    assert page.post("/api/stop").status_code == 200   # does not
    assert time.time() - started < 0.5
    assert "stop" in rover.calls and "blink" not in rover.calls

    rover.hold.set()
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
    rover.hold = threading.Event()
    connecting = threading.Thread(target=page.post, args=("/api/connect",))
    connecting.start()
    assert wait_until(lambda: "connect" in rover.calls)
    page.post("/api/bye")
    rover.hold.set()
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
