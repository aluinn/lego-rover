"""The made-up sentences for our own model. The most important test: no test instruction leaks in."""

import re

import pytest

from model.mini_data import BANNED, LONGEST_SENTENCE, answer, examples, wording
from driving.safety import MAX_CM, MAX_DEGREES, MAX_MOVES
from experiment.scoring import EXTRA_FILE, INSTRUCTIONS_FILE, load_instructions

MANY = examples(seed=7, count=20000)


def test_no_test_instruction_is_ever_used_for_training():
    for file in (INSTRUCTIONS_FILE, EXTRA_FILE):
        for each in load_instructions(file):
            assert wording(each["say"]) in BANNED
    assert not any(wording(sentence) in BANNED for sentence, _ in MANY)


@pytest.mark.parametrize("sentence", [
    "go forward 30 cm", "Go forward 45 cm!", "please go forward 12 metres", "go forward thirty five centimetres",
    "can you go forward 7.5cm now",
])
def test_changing_the_number_the_unit_or_the_manners_is_not_enough(sentence):
    assert wording(sentence) in BANNED


def test_other_wordings_are_allowed():
    assert wording("move ahead 30 cm") not in BANNED


@pytest.mark.parametrize("moves, code", [
    ([("f", 30), ("r", 90)], "f30 r90"),
    ([("f", 80)], "f50 f30"),
    ([("l", 270)], "l180 l90"),
    ([("b", 12.7)], "b12.7"),
    ([("f", 500)], " ".join(["f50"] * 10)),
    ([("f", 501)], "!limit"),
    ([("f", 10), ("b", None)], "?far"),
    ([(None, 60)], "?way"),
])
def test_answers(moves, code):
    assert answer(moves) == code


def test_every_answer_is_one_the_rover_can_carry_out():
    for sentence, code in MANY:
        assert 0 < len(sentence) <= LONGEST_SENTENCE and sentence == sentence.lower()
        if code[0] in "?!":
            assert code in ("?far", "?way", "?what", "!do", "!limit", "!sensor")
            continue
        moves = code.split()
        assert len(moves) <= MAX_MOVES
        for move in moves:
            assert re.fullmatch(r"[fblr]\d+(\.\d)?", move)
            assert 1 <= float(move[1:]) <= (MAX_CM if move[0] in "fb" else MAX_DEGREES)


def test_the_same_seed_gives_the_same_sentences():
    assert examples(3, 50) == examples(3, 50) != examples(4, 50)
