"""Settings shared by all the tests."""

import sys
import time
from pathlib import Path

# Let the tests import rover.py and the rest from the folder above.
sys.path.insert(0, str(Path(__file__).parent.parent))


def wait_until(check, seconds=3):
    """Wait for something that happens on another thread."""
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.01)
    return False
