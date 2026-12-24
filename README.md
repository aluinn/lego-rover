# LEGO rover control

A local control page for the Orion Cognition project
**[Can a language model steer a LEGO rover?](https://www.orioncognition.co.uk/projects/lego-rover)**

It runs on a Mac and talks to a LEGO Boost (17101) Move Hub over Bluetooth.
There is also a simulator, so you can try it without the rover.

## Status

| Phase | What it adds | Built | Simulator tested | Real rover tested |
| --- | --- | --- | --- | --- |
| 1 | The page, connecting, blinking the light, battery, attached devices | Yes | ☑ 24 Dec 2026 | ☑ 24 Dec 2026 |
| 2 | Driving, live distance, the map, calibration | Yes | ☑ 24 Dec 2026 | ☑ 24 Dec 2026 |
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

### Drive

Hold an arrow button on the page, or an arrow key, and let go to stop. **Space is STOP**, except
while you are typing. One press goes 50 cm or turns 180° at most, then you press again.

On the real rover, one press goes *about* that far until you calibrate.

### Calibrate the real rover (once)

You need clear floor and a tape measure. Press **Calibrate first** above the arrow buttons.
There are three short test drives, and each one asks what you saw:

1. **Direction:** did it go forward, go backward or spin round?
2. **Distance:** it tries to go 30 cm. How far did it really go?
3. **Turn:** it tries to turn right by half a turn. Which way did it go, and how far?

Then press **Save**. The settings go in `config.json`, which stays on your Mac. Delete that file to
start again, or change `speed` in it (percent, 40 at most).

### The map

The simulator's position is exact. The real rover cannot measure where it is, so its map is an
estimate from how far the wheels have turned. Wheels slip, so it drifts. Press **Reset path** to
make the rover's current position the new starting point.

### The log

Everything that happens is written to a file for each day in `logs/`, one line of JSON at a time.
Each line says whether it was the simulator or the real rover.

## Safety

These rules are in Python, in `safety.py`, so nothing on the page can get round them:

- **Limits for each move:** 50 cm, 180° and 40% speed. Anything else is refused, and nothing moves.
- **Every move has a time limit,** from 2 to 12 seconds depending on its size.
- **Only one thing can drive at a time.**
- **With the distance sensor attached,** the rover will not go forward if something is nearer than
  10 cm, and it stops if something gets that near during a move. This assumes the sensor points
  forward.
- **While you hold a button,** the rover stops if the page is silent for one second.
- **STOP** is always on screen. It never waits for anything else to finish.
- The motors are told to stop when you connect, when you disconnect, on Ctrl+C, when the
  terminal window closes, when the page closes, when the page goes quiet for 3 seconds, and after any error.
- If Bluetooth drops, STOP cannot reach the rover. The page says so, and the warning stays until
  you confirm the hub is off.
- Only one page can be in charge at a time.
- The server listens on 127.0.0.1 only and refuses requests from other websites.

**What it cannot do:**

- **It cannot see edges.** Drive on the floor, never on a table or near stairs.
- The sensor only looks ahead, and only about 25 cm. It can miss dark, thin or low things. Nothing
  watches behind the rover or while it turns.
- If Python is force-quit or the Mac crashes, no stop command is sent. The hub should finish the
  move it was given, 50 cm at most, and then brake by itself.

Always be ready to switch the hub off by hand: hold its green button until the light goes out.

## If something goes wrong

The page explains the common problems. Some it cannot show:

- **Python quits as soon as you press Connect** (with a word like `abort`): macOS stopped it
  because your terminal app has no Bluetooth permission. Open System Settings, Privacy & Security,
  Bluetooth, and turn on your terminal app. Then quit that app, open it again, and retry.
- **`No module named flask`**: run `source .venv/bin/activate` first.
- **The rover goes the wrong way or the wrong distance**: calibrate it again.
- **It says the wheels may be stuck:** check for something caught in them, and check the battery.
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
| `safety.py` | Every limit, and the loop that watches each move. Both rovers use it |
| `calibration.py` | Works out your rover's settings from the test drives |
| `config.py` | Reads and saves `config.json` |
| `history.py` | Writes the log files |
| `hub_link.py` | The Bluetooth connection |
| `help_text.py` | Plain-English help when connecting fails |
| `static/` | The page: HTML, CSS, JavaScript and fonts |
| `tests/` | The tests, including a fake hub |

`pilot.py` and `evaluate.py` arrive in later phases.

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
