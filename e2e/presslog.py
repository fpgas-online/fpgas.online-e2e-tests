"""When the run pressed: the time of each disruptive press, for the daily run's report (issue 146).

Until the in-use check runs right before each press (issue 146), the daily run's report gives the time of its check
and the time of each press, so that a visitor's complaint can be matched against them. `note` prints the press and,
when E2E_PRESS_LOG names a file (e2e.daily_full sets it for each run), adds it there as a line.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

ENV = "E2E_PRESS_LOG"


def note(what: str) -> str:
    line = f"{what} at {datetime.now(UTC):%Y-%m-%d %H:%M:%S} UTC"
    print(f"[press] {line}", flush=True)
    if path := os.environ.get(ENV):
        with open(path, "a") as f:
            f.write(line + "\n")
    return line
