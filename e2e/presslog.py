"""When the run pressed, and what the in-use check read just before: for the daily run's report (issue 146).

`note` prints a press with its time and, when E2E_PRESS_LOG names a file (e2e.daily_full sets it for each run), adds
it there as a line. `record` does the same for the in-use check made just before a press (e2e.presscheck), whose line
carries its own time and starts with CHECK, so that the report tells the two apart.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

ENV = "E2E_PRESS_LOG"
CHECK = "checked: "


def _write(line: str) -> None:
    print(f"[press] {line}", flush=True)
    if path := os.environ.get(ENV):
        with open(path, "a") as f:
            f.write(line + "\n")


def note(what: str) -> str:
    line = f"{what} at {datetime.now(UTC):%Y-%m-%d %H:%M:%S} UTC"
    _write(line)
    return line


def record(what: str) -> str:
    """An in-use check before a press: `what` already says when it was checked."""
    line = CHECK + what
    _write(line)
    return line
