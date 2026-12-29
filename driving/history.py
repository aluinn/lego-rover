"""
history.py: writes down everything that happens, one line at a time.

Each day gets its own file, such as logs/2026-12-24.jsonl. Every line is a small
piece of JSON with the time and whether it was the simulator or the real rover,
so the two can never be mixed up later.
"""

import json
import logging
import threading
from datetime import datetime
from pathlib import Path

log = logging.getLogger("rover.history")

LOG_FOLDER = Path(__file__).parent.parent / "logs"  # in the main folder


class History:
    def __init__(self, folder=LOG_FOLDER):
        self.folder = folder
        self._lock = threading.Lock()

    def write(self, mode, kind, text, **details):
        now = datetime.now().astimezone()
        line = json.dumps({
            "time": now.isoformat(timespec="milliseconds"),
            "mode": mode,
            "kind": kind,
            "text": text,
            **details,
        }, ensure_ascii=False)
        try:
            with self._lock:
                self.folder.mkdir(exist_ok=True)
                with open(self.folder / f"{now:%Y-%m-%d}.jsonl", "a", encoding="utf-8") as file:
                    file.write(line + "\n")
        except OSError as error:
            # A full disk must never get in the way of driving or stopping.
            log.warning("Could not write to the log: %r", error)
