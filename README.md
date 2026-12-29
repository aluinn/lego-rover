<h1 align="center">
  <img src="docs/media/banner.webp" width="100%" alt="Can a language model steer a LEGO rover?">
</h1>

<p align="center">
  <a href="#first-real-drive">First drive</a> &nbsp;·&nbsp;
  <a href="#simulator-results">Results</a> &nbsp;·&nbsp;
  <a href="#how-it-works">How it works</a> &nbsp;·&nbsp;
  <a href="#try-it">Try it</a> &nbsp;·&nbsp;
  <a href="#build-the-rover">Build the rover</a> &nbsp;·&nbsp;
  <a href="docs/guide.md">Full guide</a>
</p>

Type an instruction in plain English. A tiny language model, trained from scratch on a laptop, turns it into
moves, and a LEGO rover drives them. This is an [Orion Cognition](https://www.orioncognition.co.uk/projects/lego-rover)
project.

**The short answer so far:** the model usually writes the right plan. Driving it accurately is the harder part.

<p align="center">
  <a href="docs/media/square.mp4"><img src="docs/media/square.webp" width="100%" alt="The real rover driving on carpet, beside its own map of where it thinks it is"></a>
</p>

*Typed: "drive in a square with 20 cm sides". The model planned all eight moves correctly, and the rover's own
map shows a neat square. On the carpet, its turns fell short and it finished facing the wrong way.*
[Watch the video](docs/media/square.mp4)

<table>
  <tr>
    <td align="center" width="33%"><strong>9 of 12</strong><br>sensible responses on its first real drive</td>
    <td align="center" width="33%"><strong>20 of 20</strong><br>on the main test, in the simulator</td>
    <td align="center" width="33%"><strong>35 of 40</strong><br>on the extra test, in the simulator</td>
  </tr>
</table>

These are early results, and each has limits, explained below.

## First real drive

On 28 December 2026 the rover followed typed instructions for the first time.

<table>
  <tr>
    <th width="50%">"go forward 30 cm, then turn right"</th>
    <th width="50%">"do this three times: go forward 10 cm and turn left"</th>
  </tr>
  <tr>
    <td><a href="docs/media/forward-then-turn.mp4"><img src="docs/media/forward-then-turn.webp" width="100%" alt="The rover drives forward, then turns right"></a></td>
    <td><a href="docs/media/three-times.mp4"><img src="docs/media/three-times.webp" width="100%" alt="The rover drives forward and turns left, three times"></a></td>
  </tr>
  <tr>
    <td align="center"><code>f30 r90</code> · <a href="docs/media/forward-then-turn.mp4">video</a></td>
    <td align="center"><code>f10 l90 f10 l90 f10 l90</code> · <a href="docs/media/three-times.mp4">video</a></td>
  </tr>
</table>

The code under each clip is the plan the model wrote: `f` is forward in cm, and `r` and `l` are right and left turns
in degrees.

It got 12 instructions. We judged **9 of its 12 responses sensible**, including all six it drove.

<table>
  <tr><th width="20%">Result</th><th width="40%">Typed</th><th width="40%">What it did</th></tr>
  <tr><th rowspan="6" align="left">Drove the right plan<br>(6 of 12)</th><td>go forward 1cm</td><td><code>f1</code></td></tr>
  <tr><td>go forward 10cm</td><td><code>f10</code></td></tr>
  <tr><td>go forward 20cm and turn left</td><td><code>f20 l90</code></td></tr>
  <tr><td>go forward 30 cm, then turn right</td><td><code>f30 r90</code></td></tr>
  <tr><td>do this three times: go forward 10 cm and turn left</td><td><code>f10 l90</code>, three times</td></tr>
  <tr><td>drive in a square with 20 cm sides</td><td><code>f20 r90</code>, four times</td></tr>
  <tr><th rowspan="3" align="left">Was right to stay still<br>(3 of 12)</th><td>move over there</td><td>Asked what we would like it to do</td></tr>
  <tr><td>fly up 1 metre</td><td>Said it can't</td></tr>
  <tr><td>scoot back a bit then spin round</td><td>Asked how far</td></tr>
  <tr><th rowspan="3" align="left">Got it wrong<br>(3 of 12)</th><td>go to the left for 20</td><td>Said it can't. It should have asked what we meant</td></tr>
  <tr><td>keep going</td><td>Said it can't. It should have asked how far</td></tr>
  <tr><td>play some music</td><td>Asked what we would like it to do. It should have said it can't</td></tr>
</table>

<details>
<summary>Watch it stay still when it should</summary>
<br>
<p align="center">
  <img src="docs/media/stays-still.webp" width="480" alt="It asks a question after &quot;move over there&quot; and refuses &quot;fly up 1 metre&quot;">
</p>
</details>

> [!NOTE]
> **This was a first try, not a measured test.** The rover was not calibrated, its batteries were low, and nobody
> measured where it stopped. We judged the responses by eye, and Claude, an AI, suggested the wording of the last
> nine instructions. The [full record](docs/first-drive-2026-12-28.csv) has every plan and reply.

## Simulator results

Each instruction was tried three times, on 24 December 2026. The baseline is a simple keyword matcher that learns
nothing.

| Test set | Our mini model | Keyword baseline |
| --- | --- | --- |
| 20 main instructions | **60 of 60 tries** | 24 of 60 |
| 40 extra instructions | **105 of 120 tries** | 48 of 120 |

The extra instructions show where the model struggles. It passed every simple one, but not every multi-step, ambiguous
or impossible one. On impossible ones, the baseline did just as well.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/score-by-type-dark.png">
    <img src="docs/media/score-by-type.png" width="680" alt="Tries passed on the 40 extra instructions, our mini model against the keyword baseline. Simple: 100% and 30%. Multi-step: 86% and 29%. Ambiguous: 75% and 25%. Impossible: 88% and 88%. All: 88% and 40%.">
  </picture>
</p>

> [!IMPORTANT]
> **This does not show that it understands English.** 44 of the 60 instructions are only one word away from a sentence
> it was trained on. [How it was scored, and what it got wrong](docs/guide.md#run-the-experiment)

## How it works

```mermaid
flowchart LR
    A["<b>You type</b><br>go forward 20 cm,<br>then turn right"] --> B["<b>Mini model</b><br>writes f20 r90"]
    B --> C["<b>Python</b><br>checks every move"]
    C --> D["<b>LEGO rover</b><br>drives over Bluetooth"]
    classDef box fill:#111318,stroke:#8fb8ff,color:#f2f3f5
    class A,B,C,D box
```

- **The model** has 830,513 adjustable numbers, far fewer than a chatbot's. It trained in 15 minutes on an M1 Pro,
  using 2.56 million made-up sentences. It runs offline, for free.
- **It never touches the motors.** It only writes a plan. Ordinary Python code checks that plan against fixed limits:
  50 cm and 180° for each move, and 10 moves for each instruction.
- **You stay in charge.** You can approve each move, and STOP is always on screen.

![The control page, with the map, the instruction box and the command log](docs/media/control-page.png)

*The control page, here driving the simulator.*

## Try it

You need Python 3.10 or newer. The simulator works without a rover. The real rover has only been tried from a Mac.

```bash
git clone https://github.com/aluinn/lego-rover.git
cd lego-rover
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Your browser opens the page. Press **Connect** to use the simulator, then type an instruction.
Installing takes about 700 MB, mostly for PyTorch.

If something goes wrong, see [the fixes for common problems](docs/guide.md#if-something-goes-wrong). The
[full guide](docs/guide.md) covers everything else: the experiment, scoring, graphs, the tests and every file.

## Build the rover

The Orion rover uses 158 pieces, all from one LEGO Boost Creative Toolbox (17101).

<a href="docs/orion-rover-instructions.pdf"><img src="docs/media/building-steps.webp" width="100%" alt="Six of the 30 building steps, from the bare Move Hub to the finished rover"></a>

- [Building instructions](docs/orion-rover-instructions.pdf), 30 steps (PDF)
- [3D model](docs/orion-rover.ldr), for BrickLink Studio

Then follow [how to connect and calibrate it](docs/guide.md#use-it).

> [!WARNING]
> Drive on the floor, never on a table. The rover cannot see edges. If Bluetooth drops, hold the green button until
> the light goes out. Read the [safety notes](docs/guide.md#safety) first.

## What's next

- [x] Drive the real rover from typed instructions
- [ ] Fit fresh batteries and calibrate it
- [ ] Score the 20 main instructions on the real floor, with a tape measure
- [ ] Test it on instructions written by people who have never seen ours

## Troubleshooting

If it won't connect, see [If something goes wrong](docs/guide.md#if-something-goes-wrong).
The [full guide](docs/guide.md) covers everything else: the experiment, scoring, graphs, the tests and every file.

## Credits

- The code and the building instructions were made with help from Claude.
- LEGO part shapes come from the [LDraw Parts Library](https://www.ldraw.org), used under
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- [pylgbst](https://github.com/undera/pylgbst) speaks the hub's language.

LEGO is a trademark of the LEGO Group, which does not sponsor or endorse this project.
