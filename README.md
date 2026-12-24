# LEGO rover control

A local control page for the Orion Cognition project
**[Can a language model steer a LEGO rover?](https://www.orioncognition.co.uk/projects/lego-rover)**

It runs on a Mac and talks to a LEGO Boost (17101) Move Hub over Bluetooth.
There is also a simulator, so you can try it without the rover.

## Status

| Phase | What it adds | Built | Simulator tested | Real rover tested |
| --- | --- | --- | --- | --- |
| 1 | The page, connecting, blinking the light, battery, attached devices | Yes | ☑ 24 Dec 2026 | ☑ 24 Dec 2026 |
| 2 | Driving, live distance, the map, calibration | Not yet | ☐ | ☐ |
| 3 | The language model | Not yet | ☐ | ☐ |
| 4 | The experiment and its results | Not yet | ☐ | ☐ |

A box is only ticked after a person has tried that phase and said it works.
The automated tests use a fake hub, so they cannot show that real hardware works.

## Set it up (once)

You need Python 3.10 or newer. This was built with Python 3.12.

```bash
cd ~/Desktop/lego-rover
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

No API key is needed until Phase 3.

## Use it

```bash
cd ~/Desktop/lego-rover
source .venv/bin/activate
python app.py
```

Your browser opens <http://127.0.0.1:17101>. Press Ctrl+C in the terminal to finish.

The page always starts in the simulator. To use the real rover:

1. Close the LEGO BOOST app on your phone and tablet.
2. Choose **Real rover**, then press **Connect**.
3. Press the green button on the hub. You have 20 seconds.
4. The first time, macOS asks whether your terminal app may use Bluetooth. Choose **Allow**.

## Safety

Nothing in Phase 1 can turn a motor. These rules are already in place:

- **STOP** is always on screen. It never waits for anything else to finish.
- The motors are told to stop when you connect, when you disconnect, on Ctrl+C, when the
  terminal window closes, when the page closes, and when the page goes quiet for 3 seconds.
- If Bluetooth drops, STOP cannot reach the rover. The page says so, and the warning stays until
  you confirm the hub is off.
- Only one page can be in charge at a time.
- The server listens on 127.0.0.1 only and refuses requests from other websites.

**What it cannot do:** if Python is force-quit or the Mac crashes, no stop command is sent. Be ready
to switch the hub off by hand: hold its green button until the light goes out.

## If something goes wrong

The page explains the common problems. Some it cannot show:

- **Python quits as soon as you press Connect** (with a word like `abort`): macOS stopped it
  because your terminal app has no Bluetooth permission. Open System Settings, Privacy & Security,
  Bluetooth, and turn on your terminal app. Then quit that app, open it again, and retry.
- **`No module named flask`**: run `source .venv/bin/activate` first.
- **`Port 17101 is already in use`**: the page is already running in another terminal window.

## Run the tests

They need no rover, Bluetooth or API key.

```bash
python -m pytest
```

## What each file does

| File | Job |
| --- | --- |
| `app.py` | Starts the server and decides which rover and which page is in charge |
| `rover.py` | The real rover |
| `sim.py` | The simulated rover, with the same methods |
| `hub_link.py` | The Bluetooth connection |
| `help_text.py` | Plain-English help when connecting fails |
| `static/` | The page: HTML, CSS, JavaScript and fonts |
| `tests/` | The tests, including a fake hub |

`safety.py`, `pilot.py` and `evaluate.py` arrive in later phases.

## Notes

**Why Flask?** It is small, very widely used, and lets a beginner read the whole server in one file.

**Why `hub_link.py`?** pylgbst 1.3.0 has its own Bluetooth code, but it fails with current bleak:

```
AttributeError: module 'bleak' has no attribute 'discover'
```

So pylgbst still handles the hub, motors, light and sensors, and `hub_link.py` replaces only the
Bluetooth part. It also adds time limits and notices dropped connections, which the original does not.

**Fonts:** Newsreader, Geist and Geist Mono are used under the SIL Open Font License. The licences
are in `static/fonts/`.

LEGO is a trademark of the LEGO Group, which does not sponsor or endorse this project.
