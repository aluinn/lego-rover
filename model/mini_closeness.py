"""
mini_closeness.py: how close are the test instructions to what the mini model was taught?

    python -m model.mini_closeness       (about 2 minutes)

No test wording was used for training, but some sentences came close. This makes the
training sentences again and finds the test instructions that are one word away from
one of them: one word changed, added or left out. Numbers, units and politeness do
not count, as in wording(). "turn left" is one word away from "turn right", so being
close does not always mean having the same answer. But a high score on close wordings
says little about how the model copes with new ones.
"""

import argparse
import random

from model.mini_data import example, wording
from experiment.scoring import EXTRA_FILE, INSTRUCTIONS_FILE, load_instructions

TAUGHT = 2_560_000      # how many sentences mini-0.8m was trained on
LESSON_SEED = 1000      # mini_train.py makes its lessons from seed + 1000


def one_word_missing(words):
    return {words[:i] + words[i + 1:] for i in range(len(words))}


def one_word_blanked(words):
    return {words[:i] + ("___",) + words[i + 1:] for i in range(len(words))}


def close(first, second):
    """Is there at most one word of difference?"""
    return (first == second or second in one_word_missing(first) or first in one_word_missing(second)
            or bool(one_word_blanked(first) & one_word_blanked(second)))


def find_close(tests, sentences):
    """Returns {test sentence: a training sentence one word away} for those that have one."""
    wanted = {say: tuple(wording(say).split()) for say in tests}
    # Every way of being close shares one of these keys, so most sentences can be skipped quickly.
    keys = {}
    for say, words in wanted.items():
        for key in {words} | one_word_missing(words) | one_word_blanked(words):
            keys.setdefault(key, set()).add(say)
    found, seen = {}, set()
    for sentence in sentences:
        words = tuple(wording(sentence).split())
        if words in seen:
            continue
        seen.add(words)
        for key in {words} | one_word_missing(words) | one_word_blanked(words):
            for say in keys.get(key, ()):
                if say not in found and close(wanted[say], words):
                    found[say] = sentence
    return found


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="How close is the training to the tests?")
    parser.add_argument("--sentences", type=int, default=TAUGHT, help=f"how many to check (default {TAUGHT:,})")
    count = parser.parse_args().sentences
    sets = {"Main": load_instructions(INSTRUCTIONS_FILE), "Extra": load_instructions(EXTRA_FILE)}
    r = random.Random(LESSON_SEED)
    found = find_close([each["say"] for some in sets.values() for each in some], (example(r)[0] for _ in range(count)))
    for name, some in sets.items():
        near = [each for each in some if each["say"] in found]
        print(f"\n{name}: {len(near)} of {len(some)} are one word away from one of {count:,} training sentences")
        for each in some:
            print(f"  {each['id']:3}. {each['say']}\n         {found.get(each['say'], '-')}")
