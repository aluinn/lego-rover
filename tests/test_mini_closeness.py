"""Measuring how close the tests are to the training sentences."""

import pytest

from model.mini_closeness import find_close


@pytest.mark.parametrize("taught, is_close", [
    ("go forwards 45 cm", True),              # one word changed
    ("please go forward quickly 9 metres", True),   # one added, and politeness does not count
    ("forward 12", False),                    # two words gone: "go" and the unit
    ("go 20 cm", True),                       # one left out
    ("roll backwards 30 cm", False),          # two changed
    ("cm 30 forward go", False),              # the same words in another order
])
def test_one_word_away(taught, is_close):
    assert find_close(["go forward 30 cm"], [taught]) == ({"go forward 30 cm": taught} if is_close else {})
