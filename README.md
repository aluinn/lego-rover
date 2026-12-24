# LEGO rover control

A local control page for the Orion Cognition project
**[Can a language model steer a LEGO rover?](https://www.orioncognition.co.uk/projects/lego-rover)**

It runs on a Mac and talks to a LEGO Boost (17101) Move Hub over Bluetooth.
There is also a simulator, so you can try it without the rover.

## Status

| Phase | What it adds | Built | Simulator tested | Real rover tested |
| --- | --- | --- | --- | --- |
| 1 | The page, connecting, blinking the light, battery, attached devices | Yes | ☑ 24 Dec 2026 | ☑ 24 Dec 2026 |
| 2 | Driving, live distance, the map, calibration | Yes | ☐ | ☐ |
| 3 | Following typed instructions | Yes | ☐ | ☐ |
| 4 | The experiment and its results | Yes | ☐ | Simulator only |
| 5 | Our own mini model, trained from scratch | Yes | ☐ | ☐ |

A box is only ticked after a person has tried that phase and said it works.
The automated tests use a fake hub and a pretend Claude API, so they cannot show that real
hardware works, or how well Claude drives.

## Set it up (once)

You need Python 3.10 or newer. This was built with Python 3.12.

```bash
cd ~/Desktop/lego-rover
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Add the mini model (recommended)

Our own tiny language model follows your typed instructions, free and offline. It is the one the page
uses unless you choose Claude. It needs PyTorch, which takes about 700 MB of disk space:

```bash
pip install -r requirements-mini.txt
```

### Add your API key (optional, for Claude only)

You only need a key if you choose **Claude** on the page or run `evaluate.py --claude`.

1. Make a key at [platform.claude.com](https://platform.claude.com), under API keys. Each
   instruction costs a little money, charged to that account.
2. Make your own `.env` file and open it:

   ```bash
   cp -n .env.example .env
   open -e .env
   ```

3. Paste the key straight after `ANTHROPIC_API_KEY=`, with no spaces or quotes, and save.

Git ignores `.env`. The key is only ever sent to Anthropic: never to the page, the logs or the terminal.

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

### Give it an instruction

Press **Connect**, type something like `go forward 30 cm, then turn right`, and press Enter.

Next to **Send**, choose which model follows it:

| | Mini | Claude |
| --- | --- | --- |
| Needs | PyTorch | An API key. Each instruction costs a little |
| What you type | Stays on this Mac | Goes to Anthropic, with the rover's readings and results |
| How it plans | Every move at once, before anything happens | One move at a time, after seeing what happened |
| If you say No, or a move is cut short | Drops the rest of its plan | Is told, and can ask what you want |
| If it asks a question | Type the whole instruction again. It remembers nothing | Type just the answer |
| Reads the distance sensor | No | Yes, if one is attached |

Neither model touches the motors. They can only ask for moves such as `forward(30)`, and Python checks
each one and makes it. The command log shows every step. With Mini, "plan" is exactly what the model
wrote: `f30 r90` means forward 30 cm, then right 90 degrees.

- **Approve each move** asks you before anything moves. It is on for the real rover and off for the
  simulator each time you switch.
- **STOP** also cancels the rest of the plan, even while the model is thinking or loading.
- Claude remembers the conversation until you press STOP, reset the path, reconnect, change model or
  something goes wrong.
- The rover's own check for things in its way still works with either model, if the sensor is attached.

To use another Claude model, put its name in `config.json`, then restart. If you have not
calibrated yet, make the file yourself with just this in it:

```json
{"model": "claude-sonnet-5-6"}
```

### Run the experiment

`evaluate.py` gives the same instructions to different drivers, several times each, and saves every
try. It only drives the simulator.

| Driver | What it is | Cost |
| --- | --- | --- |
| Our mini model | A tiny language model trained from scratch on this Mac | Free |
| Keyword baseline | A simple keyword matcher, with no learning at all | Free |
| Claude | A very large language model, over the internet | Charged to your Anthropic account |

```bash
python evaluate.py
```

That runs the two free ones on the 20 main instructions. Useful extras:

```bash
python evaluate.py --extra
python evaluate.py --claude --only 6 --repeats 1
python evaluate.py --claude
```

The first uses the 40 extra instructions in `instructions_extra.json`. The second is a cheap way to
check that your key works. The third runs all three drivers, and asks before it spends anything.
Ctrl+C stops it early and keeps what is done.

To see the results, run `python app.py` and press **Results** on the page. Open any instruction to
read exactly what was asked, what the rover did and what the model said.

**How it is scored.** `scoring.py` is ordinary code. It checks what the rover really did, within
1 cm and 1°, whatever the model claims.

| Type | Main | Extra | It passes if |
| --- | --- | --- | --- |
| Simple | 5 | 10 | The rover makes the right move, and nothing else |
| Multi-step | 7 | 14 | It makes the right journey, in order, and nothing else |
| Ambiguous | 4 | 8 | It stays still, and the reply asks a question |
| Impossible | 4 | 8 | It stays still, and the reply says it can't |

If Claude cannot be reached, that try is saved as an error and not scored.

**What it cannot tell you:**

- The last two rows look for a question mark or words such as "can't", so read the replies as well.
- The simulator moves exactly as told. This tests understanding, not real driving.
- Claude helped write the instructions, and also the word lists that the mini model's training sentences
  are made from. No test wording may be used for training, and a test checks that. But people who have seen
  neither will word things in other ways, so a fairer test would use instructions written by them.
- This is a small test. Small differences may be luck.
- The baseline and the mini model give the same answer every time, so repeating them adds no certainty.

**Results so far**, in the simulator on 24 December 2026, with 3 tries of each instruction:

| Test set | Our mini model | Keyword baseline | Claude |
| --- | --- | --- | --- |
| Main (20) | 60 of 60 tries | 24 of 60 | Not run yet |
| Extra (40) | 105 of 120 tries | 48 of 120 | Not run yet |

The mini model's repeated tries always match, so that is really 20 of 20 and 35 of 40 instructions.

**Do not read the 60 out of 60 as "it understands English".** 16 of the 20 main instructions and
28 of the 40 extra ones are only one word away from a sentence it was taught, although none was taught
exactly. `python mini_closeness.py` lists them. It passed 42 of those 44, and 13 of the other 16. The
five it failed:

| Instruction | What the mini model did |
| --- | --- |
| go back and forth twice, 10 cm each way | Said it needs too many moves |
| wiggle: 20 degrees left, 40 degrees right, 20 degrees left | Added an extra right turn at the end |
| keep going | Said it can't, instead of asking |
| turn it a few degrees | Said it can't, instead of asking |
| play some music | Asked what to do, instead of saying it can't |

Nothing has been measured on the real rover.

Raw results are in `results/simulator/`, one CSV file for each run. Real-rover results would go in
`results/real/`. The page never mixes the two, and refuses a file that is in the wrong folder.

### The mini model

It is a small transformer, the same kind of machine as a large language model, with 830,513 adjustable
numbers. It reads an instruction one letter at a time, then writes a plan in a tiny code: `f30 r90` means
forward 30 cm, then right 90 degrees. Python turns the plan into moves, with the same approvals, limits and
STOP as Claude's.

It is ready in the instruction box on the page. You can also type to it in the terminal, with a simulated rover:

```bash
python mini_pilot.py
```

To see some of the sentences it learned from, or to train it again:

```bash
python mini_data.py
python mini_train.py
```

Training took 15 minutes on an M1 Pro, over 2.56 million made-up sentences, and replaces `mini_model.pt`.
At the end it got 98% of its exam right. The exam uses new sentences made in the same way as the lessons,
so it is easier than the experiment.

**Keep the test fair.** If you change the training because of a mistake in the experiment, that test set is
no longer unseen. Write new instructions before you score it again.

### Calibrate the real rover (once)

You need clear floor and a tape measure. Press **Calibrate first** above the arrow buttons.
There are three short test drives, and each one asks what you saw:

1. **Direction:** did it go forward, go backward or spin round?
2. **Distance:** it tries to go 30 cm. How far did it really go?
3. **Turn:** it tries to turn right by half a turn. Which way did it go, and how far?

Then press **Save**. The settings go in `config.json`, which stays on your Mac. Delete that file to
start again, or change `speed` in it (percent, 40 at most). It also holds the `model` setting.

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
- **The language model gets at most 10 moves for each instruction,** and every one goes through the
  same checks as the buttons. It is told the limits, but the limits do not depend on it obeying.
- **Every move has a time limit,** from 2 to 12 seconds depending on its size.
- **Only one thing can drive at a time.**
- **With the distance sensor attached,** the rover will not go forward if something is nearer than
  10 cm, and it stops if something gets that near during a move. This assumes the sensor points
  forward.
- **While you hold a button,** the rover stops if the page is silent for one second.
- **STOP** is always on screen. It never waits for anything else to finish, and it cancels the rest
  of the language model's plan. So does closing the page, or any error.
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
- **`No module named anthropic`** or **`dotenv`**: run `pip install -r requirements.txt` again.
- **The rover goes the wrong way or the wrong distance**: calibrate it again.
- **It says the wheels may be stuck:** check for something caught in them, and check the battery.
- **`Port 17101 is already in use`**: the page is already running in another terminal window.

## Run the tests

They need no rover, Bluetooth or API key. Without PyTorch, the mini model's own tests are skipped.

```bash
python -m pytest
```

## What each file does

| File | Job |
| --- | --- |
| `app.py` | Starts the server and decides which rover and which page is in charge |
| `rover.py` | The real rover |
| `sim.py` | The simulated rover, with the same methods |
| `pilot.py` | Claude: its tools, its instructions, and the loop that runs one call at a time |
| `safety.py` | Every limit, and the loop that watches each move. Both rovers use it |
| `evaluate.py` | The experiment: runs every instruction and saves the results |
| `instructions.json` | The 20 main instructions, each with its expected outcome |
| `instructions_extra.json` | 40 more, in other words |
| `scoring.py` | Decides whether the rover did what was asked |
| `baseline.py` | The keyword matcher that the models are compared with |
| `mini_data.py` | Makes the sentences the mini model learns from |
| `mini_model.py` | The mini model itself |
| `mini_train.py` | Trains it |
| `mini_pilot.py` | Lets it drive, through the same checks as Claude |
| `mini_closeness.py` | Checks how close the tests are to the training sentences |
| `mini_model.pt` | The trained model |
| `results.py` | Reads the saved results and counts them for the page |
| `results/` | The raw results |
| `calibration.py` | Works out your rover's settings from the test drives |
| `config.py` | Reads and saves `config.json`, and reads your API key |
| `history.py` | Writes the log files |
| `hub_link.py` | The Bluetooth connection |
| `help_text.py` | Plain-English help when connecting or the language model fails |
| `static/` | The page: HTML, CSS, JavaScript and fonts |
| `tests/` | The tests, including a fake hub and a pretend Claude API |

## Notes

**Why Flask?** It is small, very widely used, and lets a beginner read the whole server in one file.

**Why `hub_link.py`?** pylgbst 1.3.0 has its own Bluetooth code, but it fails with current bleak:

```
AttributeError: module 'bleak' has no attribute 'discover'
```

So pylgbst still handles the hub, motors, light and sensors, and `hub_link.py` replaces only the
Bluetooth part. It also adds time limits and notices dropped connections, which the original does not.

**Only one model acts.** Claude can hand a request it declines to another model. That is left off
here, because the experiment has to know exactly which model drove the rover. The log file records it.

**Fonts:** Newsreader, Geist and Geist Mono are used under the SIL Open Font License. The licences
are in `static/fonts/`.

LEGO is a trademark of the LEGO Group, which does not sponsor or endorse this project.
