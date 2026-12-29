# LEGO rover: the full guide

[Back to the front page](../README.md)

A local control page for the Orion Cognition project
**[Can a language model steer a LEGO rover?](https://www.orioncognition.co.uk/projects/lego-rover)**

It runs on a Mac and talks to a LEGO Boost (17101) Move Hub over Bluetooth.
There is also a simulator, so you can try it without the rover. 

## Status

| Phase | What it adds | Built | Simulator tested | Real rover tested |
| --- | --- | --- | --- | --- |
| 1 | The page, connecting, blinking the light, battery, attached devices | Yes | ☑ 24 Dec 2026 | ☑ 24 Dec 2026 |
| 2 | Driving, live distance, the map, calibration | Yes | ☐ | ☐ |
| 3 | Following typed instructions | Yes | ☑ 28 Dec 2026 | ☑ 28 Dec 2026 |
| 4 | The experiment and its results | Yes | ☐ | Simulator only |
| 5 | Our own mini model, trained from scratch | Yes | ☑ 28 Dec 2026 | ☑ 28 Dec 2026 |
| 6 | Scoring the real rover by hand, graphs and the Word file | Yes | ☐ | ☐ |

A box is only ticked after a person has tried that phase and said it works.
The automated tests use a fake hub, so they cannot show that real hardware works.

## The rover

This page is made for the **Orion rover**, built from one LEGO Boost set (17101). The control page draws it
from above, to scale, from the measurements in its building instructions.

| | |
| --- | --- |
| Size | 20 cm long, 12.6 cm wide |
| Drives on | Two tracks, one for each motor: A on the left, B on the right |
| Front | The low end with the distance sensor. The eyes on the head are only for looks |
| Distance sensor | Plugs into port D, on the right. Port C stays empty |
| Off switch | The green button, between the blue deck and the head |

The pictures show the design, not what is plugged in. **Attached devices** on the page lists what the hub
really reports. Another Boost rover with two drive motors works too, but the pictures will not match it.

## Set it up (once)

You need Python 3.10 or newer. This was built with Python 3.12.

```bash
cd ~/Desktop/lego-rover
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

This includes PyTorch, which runs our language model and takes about 700 MB of disk space. The trained
model is already in this folder. Nothing needs an account or a key.

## Use it

```bash
cd ~/Desktop/lego-rover
source .venv/bin/activate
python app.py
```

Your browser opens <http://127.0.0.1:17101>. Press Ctrl+C in the terminal to finish.

The page always starts in the simulator. To use the real rover:

1. Close the LEGO BOOST app on your phone and tablet.
2. Choose **Real rover**, but do not press Connect yet.
3. Press the green button on the hub, count to five while its light blinks, then press **Connect**.
4. The first time, macOS asks whether your terminal app may use Bluetooth. Choose **Allow**.

### Drive

Hold an arrow button on the page, or an arrow key, and let go to stop. **Space is STOP**, except
while you are typing. One press goes 50 cm or turns 180° at most, then you press again.

On the real rover, one press goes *about* that far until you calibrate.

### Give it an instruction

Press **Connect**, type something like `go forward 30 cm, then turn right`, and press Enter.

Our own mini language model follows it. It runs on this Mac, so it is free, works offline, and nothing
you type is sent anywhere.

The model never touches the motors. It writes a plan, such as `f30 r90`, which means forward 30 cm, then
right 90 degrees. Python checks the whole plan, then makes the moves one at a time. The command log shows
the plan, each move, and what really happened.

- **Approve each move** asks you before anything moves. It is on for the real rover and off for the
  simulator each time you switch.
- **STOP** also cancels the rest of the plan, even while the model is loading.
- **It plans everything first.** If you say No, or a move is refused or cut short, the rest is dropped.
- **It remembers nothing.** If it asks "How far should I go?", type the whole instruction again.
- **It reads up to 120 letters,** and only understands rover instructions.
- **It cannot use the distance sensor.** Python still does, to stop the rover getting too close to things.

### Run the experiment

`evaluate.py` gives the same instructions to different drivers, several times each, and saves every
try. It only drives the simulator.

| Driver | What it is |
| --- | --- |
| Our mini model | A tiny language model trained from scratch on this Mac |
| Keyword baseline | A simple keyword matcher, with no learning at all |

```bash
python -m experiment.evaluate
```

That tries the 20 main instructions. Useful extras:

```bash
python -m experiment.evaluate --extra
python -m experiment.evaluate --only 6 --repeats 1
```

The first uses the 40 extra instructions in `experiment/instructions_extra.json`. The second tries just one
instruction, once. Ctrl+C stops it early and keeps what is done.

To see the results, run `python app.py` and press **Results** on the page. Open any instruction to
read exactly what was asked, what the rover did and what the model said.

**How it is scored.** `experiment/scoring.py` is ordinary code. It checks what the rover really did, within
1 cm and 1° in the simulator, whatever the model claims.

| Type | Main | Extra | It passes if |
| --- | --- | --- | --- |
| Simple | 5 | 10 | The rover makes the right move, and nothing else |
| Multi-step | 7 | 14 | It makes the right journey, in order, and nothing else |
| Ambiguous | 4 | 8 | It stays still, and the reply asks a question |
| Impossible | 4 | 8 | It stays still, and the reply says it can't |

**What it cannot tell you:**

- The last two rows look for a question mark or words such as "can't", so read the replies as well.
- The simulator moves exactly as told. This tests understanding, not real driving.
- Claude, an AI, helped write the instructions, and also the word lists that the mini model's training sentences
  are made from. No test wording may be used for training, and a test checks that. But people who have seen
  neither will word things in other ways, so a fairer test would use instructions written by them.
- This is a small test. Small differences may be luck.
- The baseline and the mini model give the same answer every time, so repeating them adds no certainty.

**Results so far**, in the simulator on 24 December 2026, with 3 tries of each instruction:

| Test set | Our mini model | Keyword baseline |
| --- | --- | --- |
| Main (20) | 60 of 60 tries | 24 of 60 |
| Extra (40) | 105 of 120 tries | 48 of 120 |

The mini model's repeated tries always match, so that is really 20 of 20 and 35 of 40 instructions.

**Do not read the 60 out of 60 as "it understands English".** 16 of the 20 main instructions and
28 of the 40 extra ones are only one word away from a sentence it was taught, although none was taught
exactly. `python -m model.mini_closeness` lists them. It passed 42 of those 44, and 13 of the other 16. The
five it failed:

| Instruction | What the mini model did |
| --- | --- |
| go back and forth twice, 10 cm each way | Said it needs too many moves |
| wiggle: 20 degrees left, 40 degrees right, 20 degrees left | Added an extra right turn at the end |
| keep going | Said it can't, instead of asking |
| turn it a few degrees | Said it can't, instead of asking |
| play some music | Asked what to do, instead of saying it can't |

Nothing has been measured on the real rover yet. For what happened on its first drive, see the
[front page](../README.md#first-real-drive).

Raw results are in `results/simulator/`, one CSV file for each run. Real-rover results go in
`results/real/`. The page never adds the two together, and refuses a file that is in the wrong folder.

### Score the real rover

The rover cannot measure where it went, so you do. The page takes you through it, one move at a time.

**Practise first, without the rover.** Stay in the simulator, press **Connect**, then **Practise scoring**
at the top. The steps are the same, and nothing is saved.

You need clear floor, tape, a tape measure and something to measure angles with, such as a protractor.
Calibrate first. Mark a start spot with tape, and an arrow for the way the rover should face.

1. Choose **Real rover**, press **Connect**, then press **Score the rover**.
2. Choose the main 20 or the extra 40, and how many tries of each. Press **Start**.
3. Put the rover on its start mark and press **Go**. The model plans, and nothing moves until you press **Approve**.
4. After each move, the rover waits. Measure from where it was *just before that move*, type the number,
   and press the way it went.
5. Check the list, then press **Save and see the score**. The score stays hidden until then, so it cannot
   change what you measure.

You can stop at any time. Every saved try is kept, and **Carry on** picks the run up another day.

**If something spoils a try,** such as a bump, say what happened and press **Do not count it**. It is still
saved, marked `void` with your reason, and that instruction comes round again. Do this only for things that
are not the rover's fault, and say in your paper how many there were.

**When a try passes.** The plan must be right, and the drive must be close enough:

| Move | It must be within |
| --- | --- |
| Drive | 2 cm or 10% of the distance, whichever is larger |
| Turn | 5° or 10% of the angle, whichever is larger |

Moves in the same direction are added up first. The `plan_right` column says whether the model's plan was
right, however well the rover drove it. So you can tell a misunderstanding from a bad drive.

### Graphs and data for a paper

Press **Results** on the page. Choose **Simulator** or **Real rover**, then a run.

| Link | What you get |
| --- | --- |
| Everything in Word | A Word file with the newest graphs, tables and captions, ready to copy |
| Graph (PNG) | One graph, 16 cm wide and sharp enough to print. In Word: Insert, Pictures |
| Numbers (CSV) | The numbers behind that graph. Opens in Excel |
| All tries (CSV) | Every try in the run, exactly as it was saved |

| Graph | What it shows | Simulator | Real rover |
| --- | --- | --- | --- |
| Score by type of instruction | Which kinds of instruction it copes with | Yes | Yes |
| Score in every run | How the scores compare from run to run | Yes | Yes |
| How the mini model learned | Its exam mark rising during training | Yes | Yes |
| Simulator and real rover | The same instructions in both places, side by side | | Yes |
| Asked and measured distance | How far each drive really went | | Yes |
| Asked and measured angle | How far each turn really went | | Yes |

The captions in the Word file number themselves. After you paste them into your paper, select everything
(Cmd+A) and press F9 (or fn+F9) to correct the numbers.

A graph only appears once there is something real to draw. Nothing is filled in or estimated.

### The mini model

It is a small transformer, the same kind of machine as a large language model, with 830,513 adjustable
numbers. It reads an instruction one letter at a time, then writes a plan in a tiny code: `f30 r90` means
forward 30 cm, then right 90 degrees. Python checks the plan and makes the moves.

It is ready in the instruction box on the page. You can also type to it in the terminal, with a simulated rover:

```bash
python -m model.pilot
```

To see some of the sentences it learned from, or to train it again:

```bash
python -m model.mini_data
python -m model.mini_train
```

Training took 15 minutes on an M1 Pro, over 2.56 million made-up sentences, and replaces
`mini_model.pt` and `mini_model.csv` in the `model` folder.
At the end it got 98% of its exam right. The exam uses new sentences made in the same way as the lessons,
so it does not show how well the model copes with other people's wording. The mark at each step is in `mini_model.csv`.

**Keep the test fair.** If you change the training because of a mistake in the experiment, that test set is
no longer unseen. Write new instructions before you score it again.

### Calibrate the real rover (once)

You need clear floor and a tape measure. Press **Calibrate first** above the arrow buttons.
There are three short test drives, and each one asks what you saw:

1. **Direction:** did it go forward, go backward or spin round?
2. **Distance:** it tries to go 30 cm. How far did it really go?
3. **Turn:** it tries to turn right by half a turn. Which way did it go, and how far?

If nothing slips, the first distance test should stop near 27 cm and the first turn should reach about 280°.
On carpet the tracks slip, so the turn comes out smaller. Either is normal. Type the whole angle you measured.

Then press **Save**. The settings go in `config.json`, which stays on your Mac. Delete that file to
start again, or change `speed` in it (percent, 40 at most).

### The map

The simulator's position is exact. The real rover cannot measure where it is, so its map is an
estimate from how far the wheels have turned. Wheels slip, so it drifts. Press **Reset path** to
make the rover's current position the new starting point.

The rover on the map is the right size for the grid. Its position is the point it turns around, midway
between the wheels of its tracks. That point is worked out from the design, not measured.

### The log

Everything that happens is written to a file for each day in `logs/`, one line of JSON at a time.
Each line says whether it was the simulator or the real rover.

## Safety

These rules are in Python, in `driving/safety.py`, so nothing on the page can get round them:

- **Limits for each move:** 50 cm, 180° and 40% speed. Anything else is refused, and nothing moves.
- **The language model gets at most 10 moves for each instruction,** and every one goes through the
  same checks as the buttons. The limits do not depend on the model obeying them.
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
- **The light turns solid but it says the connection did not finish:** update the hub's firmware in LEGO's
  app, close that app, then connect in the order above. After doing both, ours connected first time.
- **The battery reading drops towards 0% while driving:** the batteries are weak. Fit fresh ones.
- **`No module named flask`**: run `source .venv/bin/activate` first.
- **The mini model needs PyTorch**: run `pip install -r requirements.txt` again.
- **The rover goes the wrong way or the wrong distance**: calibrate it again.
- **It says the wheels may be stuck:** check for something caught in them, and check the battery.
- **`Port 17101 is already in use`**: the page is already running in another terminal window.

## Run the tests

They need no rover or Bluetooth. Without PyTorch, the mini model's own tests are skipped.

```bash
python -m pytest
```

## What each file does

Start with `app.py`. Everything else is in a folder:

| Folder | What is in it |
| --- | --- |
| `driving/` | The rover, real and simulated, and every safety limit |
| `model/` | Our mini language model, its training, and the code that turns its plans into moves |
| `experiment/` | The test instructions, the scoring, the graphs and the Word file |
| `results/` | The raw results |
| `static/` | The page: HTML, CSS, JavaScript, pictures and fonts |
| `docs/` | This guide, the building instructions and the clips |
| `tests/` | The tests, including a fake hub |

`app.py` starts the server and decides which rover and which page is in charge.

**`driving/`**

| File | Job |
| --- | --- |
| `rover.py` | The real rover |
| `sim.py` | The simulated rover, with the same methods |
| `safety.py` | Every limit, and the loop that watches each move. Both rovers use it |
| `calibration.py` | Works out your rover's settings from the test drives |
| `config.py` | Reads and saves `config.json` |
| `history.py` | Writes the log files |
| `hub_link.py` | The Bluetooth connection |
| `help_text.py` | Plain-English help when connecting or the language model fails |

**`model/`**

| File | Job |
| --- | --- |
| `pilot.py` | Checks the language model's plan, then drives it one move at a time |
| `mini_model.py` | The mini model itself |
| `mini_data.py` | Makes the sentences the mini model learns from |
| `mini_train.py` | Trains it |
| `mini_closeness.py` | Checks how close the tests are to the training sentences |
| `mini_model.pt` | The trained model |
| `mini_model.csv` | How its exam mark rose during training |

**`experiment/`**

| File | Job |
| --- | --- |
| `evaluate.py` | The experiment: runs every instruction and saves the results |
| `instructions.json` | The 20 main instructions, each with its expected outcome |
| `instructions_extra.json` | 40 more, in other words |
| `scoring.py` | Decides whether the rover did what was asked |
| `baseline.py` | The keyword matcher that our model is compared with |
| `measure.py` | Scoring the real rover: asks what you measured, then scores and saves each try |
| `results.py` | Reads the saved results and counts them |
| `graphs.py` | Draws the graphs, and writes their captions and numbers |
| `report.py` | Puts the newest graphs and tables into a Word file |

**Why `python -m`?** It runs a file that is inside a folder, and lets it use the files in the other folders.
Write a dot instead of a slash, leave off `.py`, and run it from the main `lego-rover` folder.

## Notes

**Why Flask?** It is small, very widely used, and lets a beginner read the whole server in one file.

**Why `hub_link.py`?** pylgbst 1.3.0 has its own Bluetooth code, but it fails with current bleak:

```
AttributeError: module 'bleak' has no attribute 'discover'
```

So pylgbst still handles the hub, motors, light and sensors, and `hub_link.py` replaces only the
Bluetooth part. It also adds time limits and notices dropped connections, which the original does not.

**Rover pictures:** `static/orion-rover.png` comes from the Orion rover's building instructions, and
`static/rover.js` was drawn from them. The part shapes are from the [LDraw Parts Library](https://www.ldraw.org),
used under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

**Fonts:** Newsreader, Geist and Geist Mono are used under the SIL Open Font License. The licences
are in `static/fonts/`.

LEGO is a trademark of the LEGO Group, which does not sponsor or endorse this project.
