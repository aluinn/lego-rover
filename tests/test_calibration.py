"""Calibration, settings and the log file."""

import json

import pytest

import calibration
import config
from calibration import Calibration, CalibrationError
from history import History
from safety import MoveResult


class PretendRover:
    """
    A rover whose true wiring and wheels are different from its settings.
    It works out what you would really see.
    """

    def __init__(self, cm_per_turn=20.0, degrees_per_turn=150.0, wrong_a=False, wrong_b=False, left="A"):
        self.settings = dict(config.DEFAULTS)
        self.true = dict(cm=cm_per_turn, degrees=degrees_per_turn, a=wrong_a, b=wrong_b, left=left)
        self.finishes = True

    def _wheels(self, left, right):
        """Which way each wheel really goes: 1 is forward and -1 is backward."""
        a, b = (left, right) if self.settings["left_motor"] == "A" else (right, left)
        if self.settings["reverse_a"] != self.true["a"]:
            a = -a
        if self.settings["reverse_b"] != self.true["b"]:
            b = -b
        return (a, b) if self.true["left"] == "A" else (b, a)

    def forward(self, cm):
        left, right = self._wheels(1, 1)
        self.saw = "spun" if left != right else "forward" if left > 0 else "backward"
        self.amount = cm / self.settings["cm_per_wheel_turn"] * self.true["cm"]
        return MoveResult("", self.finishes, cm, "")

    def turn(self, degrees):
        left, right = self._wheels(1, -1)
        self.saw = "right" if left > right else "left"
        self.amount = degrees / self.settings["degrees_per_wheel_turn"] * self.true["degrees"]
        return MoveResult("", self.finishes, degrees, "")


@pytest.fixture(autouse=True)
def file(tmp_path, monkeypatch):
    """Keep the tests away from your real config.json."""
    path = tmp_path / "config.json"
    monkeypatch.setattr(calibration.config, "save", lambda settings: save(settings, path))
    return path


save = config.save


@pytest.mark.parametrize("wrong_a", [False, True])
@pytest.mark.parametrize("wrong_b", [False, True])
@pytest.mark.parametrize("left", ["A", "B"])
def test_honest_answers_fix_any_wiring_and_wheels(file, wrong_a, wrong_b, left):
    rover = PretendRover(wrong_a=wrong_a, wrong_b=wrong_b, left=left)
    calibrating = Calibration(rover)
    tests = 0
    while calibrating.step != "finished":
        calibrating.test()
        calibrating.answer(saw=rover.saw, amount=rover.amount)
        tests += 1
        assert tests <= 5
    calibrating.save()

    saved = config.load(file)
    assert saved["calibrated"] is True
    assert saved["cm_per_wheel_turn"] == pytest.approx(20)
    assert saved["degrees_per_wheel_turn"] == pytest.approx(150)
    rover.forward(30)
    assert rover.saw == "forward" and rover.amount == pytest.approx(30)
    rover.turn(90)
    assert rover.saw == "right" and rover.amount == pytest.approx(90)


def test_cannot_answer_before_testing():
    with pytest.raises(CalibrationError, match="test first"):
        Calibration(PretendRover()).answer(saw="forward")


def test_a_test_that_was_stopped_does_not_count():
    rover = PretendRover()
    rover.finishes = False
    calibrating = Calibration(rover)
    calibrating.test()
    with pytest.raises(CalibrationError):
        calibrating.answer(saw="forward")


@pytest.mark.parametrize("amount", [None, "30", 0, -5, float("nan"), True, 0.1, 9000])
def test_silly_measurements_are_refused_and_change_nothing(amount):
    rover = PretendRover()
    calibrating = Calibration(rover)
    calibrating.test()
    calibrating.answer(saw="forward")
    calibrating.test()
    before = dict(rover.settings)
    with pytest.raises(CalibrationError):
        calibrating.answer(amount=amount)
    assert rover.settings == before and calibrating.step == "distance"


def test_cancel_puts_the_old_settings_back(file):
    rover = PretendRover(wrong_a=True, wrong_b=True)
    before = dict(rover.settings)
    calibrating = Calibration(rover)
    calibrating.test()
    calibrating.answer(saw="backward")
    assert rover.settings != before
    calibrating.cancel()
    assert rover.settings == before and not file.exists()


def test_cannot_save_half_way():
    with pytest.raises(CalibrationError):
        Calibration(PretendRover()).save()


# ---- config.json ------------------------------------------------------------------

def test_missing_settings_use_the_defaults(tmp_path):
    assert config.load(tmp_path / "none.json") == config.DEFAULTS


@pytest.mark.parametrize("text", [
    "", "not json", "[1, 2]", "5", '{"speed": 90}', '{"cm_per_wheel_turn": 0}',
    '{"cm_per_wheel_turn": "big"}', '{"left_motor": "C"}', '{"reverse_a": 1}',
    '{"model": ""}', '{"model": 5}',
])
def test_damaged_settings_use_the_defaults(tmp_path, text):
    path = tmp_path / "config.json"
    path.write_text(text)
    assert config.load(path) == config.DEFAULTS


def test_you_can_set_only_the_model(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"model": "claude-haiku-5-5"}')
    assert config.load(path) == {**config.DEFAULTS, "model": "claude-haiku-5-5"}


# ---- the API key -------------------------------------------------------------------

@pytest.fixture
def key_file(tmp_path, monkeypatch):
    """Keep the tests away from your real key."""
    path = tmp_path / ".env"
    monkeypatch.setattr(config, "KEY_FILE", path)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return path


def test_no_key(key_file):
    assert config.api_key() is None
    key_file.write_text("ANTHROPIC_API_KEY=\n")
    assert config.api_key() is None


def test_the_key_comes_from_the_file_or_the_environment(key_file, monkeypatch):
    key_file.write_text("ANTHROPIC_API_KEY= from-the-file \n")
    assert config.api_key() == "from-the-file"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")  # set but empty does not count
    assert config.api_key() == "from-the-file"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-the-environment")
    assert config.api_key() == "from-the-environment"


# ---- the log file --------------------------------------------------------------------

def test_history_writes_one_json_line_each(tmp_path):
    history = History(tmp_path / "logs")
    history.write("simulator", "move", "Forward 30 cm", command="forward(30)", moved=30)
    history.write("real", "stop", "Stop")
    (path,) = (tmp_path / "logs").iterdir()
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert [line["mode"] for line in lines] == ["simulator", "real"]
    assert lines[0]["command"] == "forward(30)" and "time" in lines[0]


def test_history_never_gets_in_the_way(tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("this is a file, not a folder")
    History(blocked).write("real", "stop", "Stop")  # must not raise
