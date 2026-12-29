"""
mini_train.py: trains our own mini model on this Mac.

    python -m model.mini_train                  train it, then save it in mini_model.pt
    python -m model.mini_train --steps 200      a very short try, to see that it works

At every step it reads a few hundred new sentences, guesses each answer letter by
letter, and is nudged towards the right ones. Now and then it sits an exam of
sentences it has never seen, and the best version so far is saved.

The exam comes from mini_data.py, like the lessons do. It is not the experiment:
the test instructions are never looked at here.
"""

import argparse
import csv
import random
import time
from datetime import date

import numpy as np
import torch
import torch.nn.functional as F

from model.mini_data import example, examples
from model.mini_model import ANSWER, END, LONGEST, MODEL_FILE, SIZE, MiniModel, save, to_numbers

STEPS = 10000
BATCH = 256              # sentences in each step
LEARNING_RATE = 1e-3     # how hard each nudge is, at its strongest
EXAM_SEED, EXAM_SIZE = 1, 4000
EXAM_EVERY = 1000
IGNORE = -100            # marks letters that are not part of the answer


def to_tensors(some):
    """Turn sentences and answers into two tables of numbers: what it reads, and what comes next."""
    rows = [(to_numbers(sentence + ANSWER), to_numbers(answer + END)) for sentence, answer in some]
    longest = max(len(question) + len(answer) for question, answer in rows)
    longest = min(LONGEST, -(-longest // 32) * 32)  # only a few different sizes, which is faster
    reads = np.zeros((len(rows), longest), dtype=np.int64)
    nexts = np.full((len(rows), longest), IGNORE, dtype=np.int64)
    for row, (question, answer) in enumerate(rows):
        both = question + answer
        reads[row, :len(both) - 1] = both[:-1]
        nexts[row, len(question) - 1:len(both) - 1] = answer  # only the answer is marked
    return torch.from_numpy(reads), torch.from_numpy(nexts)


def lessons(seed, exam):
    """An endless supply of new sentences, in batches of a similar length."""
    r = random.Random(seed)
    forbidden = {sentence for sentence, _ in exam}
    while True:
        some = []
        while len(some) < 32 * BATCH:
            one = example(r)
            if one[0] not in forbidden:
                some.append(one)
        some.sort(key=lambda one: len(one[0]) + len(one[1]))
        batches = [some[i:i + BATCH] for i in range(0, len(some), BATCH)]
        r.shuffle(batches)
        yield from batches


@torch.no_grad()
def sit_exam(model, exam, device):
    """The share of exam answers that are right in every letter."""
    model.eval()
    right = 0
    for i in range(0, len(exam), 500):
        reads, nexts = (table.to(device) for table in to_tensors(exam[i:i + 500]))
        guesses = model(reads).argmax(-1)
        right += int(((guesses == nexts) | (nexts == IGNORE)).all(dim=1).sum())
    model.train()
    return right / len(exam)


def train(steps=STEPS, size=SIZE, seed=0, path=MODEL_FILE, exam_every=EXAM_EVERY, exam_size=EXAM_SIZE, say=print):
    torch.manual_seed(seed)
    device = "mps" if torch.backends.mps.is_available() else "cpu"  # mps is the Mac's graphics chip
    exam = sorted(examples(EXAM_SEED, exam_size), key=lambda one: len(one[0]) + len(one[1]))
    model = MiniModel(**size).to(device)
    say(f"{model.parameters_count():,} adjustable numbers, training on {device} for {steps:,} steps")

    nudger = torch.optim.AdamW(model.parameters(), lr=LEARNING_RATE, weight_decay=0.01)
    pace = torch.optim.lr_scheduler.OneCycleLR(nudger, max_lr=LEARNING_RATE, total_steps=steps, pct_start=0.05)
    supply, best, began = lessons(seed + 1000, exam), -1.0, time.monotonic()
    record = [["step", "sentences", "exam_percent", "wrongness", "minutes"]]

    for step in range(1, steps + 1):
        reads, nexts = (table.to(device) for table in to_tensors(next(supply)))
        wrongness = F.cross_entropy(model(reads).flatten(0, 1), nexts.flatten(), ignore_index=IGNORE)
        nudger.zero_grad(set_to_none=True)
        wrongness.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        nudger.step()
        pace.step()

        if step % exam_every == 0 or step == steps:
            mark = sit_exam(model, exam, device)
            minutes = (time.monotonic() - began) / 60
            say(f"step {step:6,}   wrongness {wrongness.item():.4f}   exam {mark:6.1%}   {minutes:.1f} minutes", flush=True)
            record.append([step, step * BATCH, round(100 * mark, 1), round(wrongness.item(), 4), round(minutes, 1)])
            if mark > best:
                best = mark
                save(model, {
                    "name": f"mini-{model.parameters_count() / 1e6:.1f}m", "trained": date.today().isoformat(),
                    "parameters": model.parameters_count(), "steps": step, "sentences": step * BATCH,
                    "exam": round(mark, 4), "minutes": round(minutes, 1), "seed": seed,
                }, path)
    # How the exam mark rose, for the learning graph. It is saved next to the model.
    with open(path.with_suffix(".csv"), "w", newline="", encoding="utf-8") as file:
        csv.writer(file).writerows(record)
    return best


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Train our own mini model.")
    parser.add_argument("--steps", type=int, default=STEPS, help=f"how long to train (default {STEPS})")
    options = parser.parse_args()
    if options.steps < 1:
        parser.error("--steps must be at least 1")
    best = train(options.steps)
    print(f"\nBest exam mark: {best:.1%}. Saved in {MODEL_FILE.name}.")
