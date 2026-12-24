"""
help_text.py: turns errors into plain-English help for the page.
"""

import os

import anthropic
from bleak.exc import BleakBluetoothNotAvailableError, BleakBluetoothNotAvailableReason

from hub_link import HubNotFound, PermissionNotAnswered
from pilot import PilotError
from rover import HubIncomplete

# macOS gives Bluetooth permission to the app you typed the command in, not to
# Python. Most of those apps say who they are in TERM_PROGRAM.
TERMINAL_APPS = {
    "Apple_Terminal": "Terminal",
    "iTerm.app": "iTerm",
    "vscode": "your code editor (for example Visual Studio Code)",
    "WarpTerminal": "Warp",
    "ghostty": "Ghostty",
}


def terminal_app():
    return TERMINAL_APPS.get(os.environ.get("TERM_PROGRAM"), "the app you ran python app.py in")


def permission_steps():
    return [
        "Open System Settings, then Privacy & Security, then Bluetooth.",
        f"Turn on the switch for {terminal_app()}. If it is not listed, press + and add it.",
        "Quit that app completely, open it again, and run python app.py again.",
    ]


def connection_help(error):
    """Return a title, a short explanation and steps to try for this error."""

    if isinstance(error, HubNotFound):
        return {
            "title": "No hub found",
            "reason": "Bluetooth is working, but no LEGO Move Hub answered.",
            "steps": [
                "Press the green button on the hub. Its light should blink while it waits.",
                "Close the LEGO BOOST app on every phone and tablet nearby. "
                "The hub only talks to one device at a time.",
                "Bring the hub within a metre or two of this Mac.",
                "Still nothing? Try fresh batteries, then press Connect again.",
            ],
        }

    if isinstance(error, PermissionNotAnswered):
        return {
            "title": "macOS is waiting for your answer",
            "reason": "A Bluetooth permission question may be open behind another window.",
            "steps": ["Look for the question and choose Allow, then press Connect again."]
            + permission_steps(),
        }

    if isinstance(error, BleakBluetoothNotAvailableError):
        reason = error.reason
        if reason == BleakBluetoothNotAvailableReason.POWERED_OFF:
            return {
                "title": "Bluetooth is off",
                "reason": "This Mac's Bluetooth is switched off.",
                "steps": [
                    "Turn it on in Control Centre or in System Settings, then Bluetooth.",
                    "Press Connect again.",
                ],
            }
        if reason in (
            BleakBluetoothNotAvailableReason.DENIED_BY_USER,
            BleakBluetoothNotAvailableReason.DENIED_BY_SYSTEM,
            BleakBluetoothNotAvailableReason.DENIED_BY_UNKNOWN,
        ):
            return {
                "title": "macOS is blocking Bluetooth",
                "reason": f"Bluetooth permission is missing for {terminal_app()}.",
                "steps": permission_steps(),
            }

    if isinstance(error, HubIncomplete):
        reason = "The hub connected but did not report its motors and light."
    else:
        reason = "The hub was found, but the connection did not finish."
    return {
        "title": "The connection did not finish",
        "reason": reason,
        "steps": [
            "Hold the green button until the hub switches off, then press it again.",
            "Make sure the LEGO BOOST app is closed on your phone and tablet.",
            "Try fresh batteries if the light looks dim.",
            "Press Connect again.",
        ],
        "detail": f"{type(error).__name__}: {error}",
    }


# ---- the language model --------------------------------------------------------

KEY_HELP = {
    "kind": "API key needed",
    "title": "Add your Anthropic API key",
    "steps": [
        # Finder hides files whose names start with a dot, so these steps use Terminal.
        "Or choose Mini instead. It is free and needs no key.",
        "Make a key at platform.claude.com, under API keys. Each instruction costs a little money.",
        "Open a new Terminal window and run: cd ~/Desktop/lego-rover && cp -n .env.example .env",
        "Then run: open -e .env   Paste your key after ANTHROPIC_API_KEY= and save the file.",
        "Press Send again. You do not need to restart anything.",
    ],
}


MINI_HELP = {
    "kind": "Mini model not ready",
    "title": "Set up the mini model",
    "steps": [
        "In the Terminal window that is running this page, press Ctrl+C.",
        "Run: source .venv/bin/activate",
        "Run: pip install -r requirements-mini.txt",
        "Run: python app.py   Or choose Claude instead, which needs an API key.",
    ],
}


def model_problem(error):
    """Explain in one or two sentences why the language model could not carry on."""
    if isinstance(error, PilotError):
        return str(error)
    if isinstance(error, anthropic.AuthenticationError):
        return "Anthropic did not accept your API key. Check it in .env."
    if isinstance(error, anthropic.PaymentRequiredError):
        return "Your Anthropic account has no credit left. Add some at platform.claude.com, under Billing."
    if isinstance(error, anthropic.PermissionDeniedError):
        return "Your API key is not allowed to use this model."
    if isinstance(error, anthropic.NotFoundError):
        return "Anthropic has no model with that name. Check \"model\" in config.json."
    if isinstance(error, anthropic.RateLimitError):
        return "Too many requests for now. Wait a minute, then try again."
    if isinstance(error, anthropic.InternalServerError):
        return "Claude is busy or having problems. Try again in a minute."
    if isinstance(error, anthropic.APITimeoutError):
        return "The model took too long to answer. Try again."
    if isinstance(error, anthropic.APIConnectionError):
        return "Could not reach Anthropic. Check your internet connection."
    if isinstance(error, anthropic.APIStatusError):
        return f"Anthropic refused the request: {error.api_message or error.status_code}"
    return f"Something went wrong: {error}"
