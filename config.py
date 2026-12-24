"""
config.py: settings that are saved between runs, in config.json.

config.json is made when you save a calibration. You can also write it yourself,
with only the settings you want to change. Anything missing uses the value below.
The wheel settings are guesses for a typical LEGO Boost rover, so calibrate yours.

Your API key is not a setting. It stays in .env and is never saved here.
"""

import json
import logging
import os
from pathlib import Path

from dotenv import dotenv_values

from safety import MoveRefused, check_speed

log = logging.getLogger("rover.config")

CONFIG_FILE = Path(__file__).parent / "config.json"
KEY_FILE = Path(__file__).parent / ".env"

DEFAULTS = {
    # How far the rover goes when its wheels turn once, in cm.
    "cm_per_wheel_turn": 13.5,
    # How far it turns on the spot when its wheels turn once in opposite
    # directions, in degrees.
    "degrees_per_wheel_turn": 100.0,
    # Which motor drives the left wheel.
    "left_motor": "A",
    # Motors that go backward when told to go forward.
    "reverse_a": False,
    "reverse_b": False,
    # Motor speed, in percent. safety.py does not allow more than 40.
    "speed": 30,
    # True once a calibration has been saved.
    "calibrated": False,
    # Which Claude model drives the rover.
    "model": "claude-sonnet-5-6",
}

# Anything outside these is a typing mistake, not a real rover.
SENSIBLE = {
    "cm_per_wheel_turn": (3, 60),
    "degrees_per_wheel_turn": (10, 720),
}


class BadSetting(Exception):
    """A setting makes no sense."""


def check(settings):
    """Return the settings if they all make sense. Raise BadSetting if not."""
    for name, (lowest, highest) in SENSIBLE.items():
        value = settings[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not lowest <= value <= highest:
            raise BadSetting(f"{name} should be between {lowest} and {highest}, not {value!r}.")
    if settings["left_motor"] not in ("A", "B"):
        raise BadSetting("left_motor should be A or B.")
    if not isinstance(settings["model"], str) or not settings["model"].strip():
        raise BadSetting("model should be the name of a Claude model.")
    for name in ("reverse_a", "reverse_b", "calibrated"):
        if not isinstance(settings[name], bool):
            raise BadSetting(f"{name} should be true or false.")
    try:
        check_speed(settings["speed"])
    except MoveRefused as error:
        raise BadSetting(str(error)) from None
    return settings


def load(path=CONFIG_FILE):
    """Read config.json. If it is missing or damaged, use the defaults."""
    try:
        saved = json.loads(path.read_text())
        return check({**DEFAULTS, **saved})
    except FileNotFoundError:
        pass
    except (ValueError, TypeError, BadSetting) as error:
        log.warning("Ignoring %s because it is not right: %s", path.name, error)
    return dict(DEFAULTS)


def save(settings, path=CONFIG_FILE):
    """Write config.json. A half-written file can never replace a good one."""
    check(settings)
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(settings, indent=2) + "\n")
    draft.replace(path)


def api_key():
    """
    Your Anthropic API key, or None. Comes from ANTHROPIC_API_KEY or from .env.

    Read afresh each time, so you can add a key without restarting. Never print
    this, log it, or send it to the page.
    """
    key = os.environ.get("ANTHROPIC_API_KEY") or dotenv_values(KEY_FILE).get("ANTHROPIC_API_KEY")
    return (key or "").strip() or None
