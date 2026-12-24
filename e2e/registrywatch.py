"""A board's row in the site's registry, read once a second while a Reset runs (e2e-tests issue 91).

A Reset's board is restarting, not gone: from the cut until its next boot's check ends the registry calls it
"checking", and when the check passes "operational" again. "attention" is what a Pi gets that stopped checking in
without a cut the gateway knows of, and "missing" one silent for six hours (fpgas.online-site 4b19559
fleet/src/fleet/services.py:541-562, condition(); the registry's words for them, management/src/management/views/
fpgas.py:555 and 570). So a row that reads either during a Reset is the site taking the restart for an outage.

The reads go through urllib in a thread of their own, as the visitor-side proofs of 24 Dec 2026 read the row
(scratch data/visitor/2026-12-24/reset-309): Playwright's pages belong to the test's thread and are busy waiting on
the camera and the terminal.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from dataclasses import dataclass

REGISTRY = "/fleet/registry.json"
RESTARTING = ("operational", "checking")
CONDITIONS_FROM = "fpgas.online-site 4b19559 management/src/management/views/fpgas.py:555 and 570"
PERIOD = 1.0
TIMEOUT = 10


@dataclass(frozen=True)
class Sample:
    t: float  # seconds after the watch started
    condition: str | None = None
    offered: bool | None = None
    check: str | None = None
    error: str = ""

    def said(self) -> str:
        if self.error:
            return f"{self.t:.0f} s: unreadable ({self.error})"
        return f"{self.t:.0f} s: {self.condition}, offered {self.offered}, check {self.check}"


def find_serial(text: str, hostname: str) -> tuple[str, str]:
    """(the serial of the one machine the registry lists at `hostname` and not missing, "") or ("", why not)."""
    try:
        machines = json.loads(text)["machines"]
    except (ValueError, KeyError, TypeError) as exc:
        return "", f"not the registry document ({exc!r})"
    here = [m for m in machines if isinstance(m, dict) and m.get("hostname") == hostname
            and m.get("condition") != "missing" and isinstance(m.get("serial"), str) and m["serial"]]
    if len(here) != 1:
        return "", f"{len(here)} machines that are not missing are listed at {hostname}"
    return here[0]["serial"], ""


def read_row(text: str, serial: str, t: float) -> Sample:
    """The machine `serial`'s row, as one sample."""
    try:
        machines = json.loads(text)["machines"]
    except (ValueError, KeyError, TypeError) as exc:
        return Sample(t, error=f"not the registry document ({exc!r})")
    rows = [m for m in machines if isinstance(m, dict) and m.get("serial") == serial]
    if len(rows) != 1:
        return Sample(t, error=f"{len(rows)} rows for serial {serial}")
    row = rows[0]
    check = row.get("check") if isinstance(row.get("check"), dict) else {}
    return Sample(t, row.get("condition"), row.get("offered"), check.get("result"))


def verdict(samples: list[Sample]) -> tuple[bool, str]:
    """Every sample read, and each one "operational" or "checking". The changes are listed, not every sample."""
    if not samples:
        return False, "the registry was never read"
    shown, last = [], None
    for s in samples:
        key = (s.condition, s.offered, s.check, s.error)
        if key != last:
            shown.append(s.said())
            last = key
    bad = [s for s in samples if s.error or s.condition not in RESTARTING]
    first = f"; first: {bad[0].said()}" if bad else ""
    head = (f"{len(samples)} reads, {len(bad)} not {' or '.join(RESTARTING)} ({CONDITIONS_FROM}){first}; "
            "the row changed: ")
    return not bad, head + "; ".join(shown)


class RegistryWatch:
    """Reads the row of the machine at `hostname` every PERIOD seconds from start() to stop()."""

    def __init__(self, base_url: str, hostname: str, fetch=None):
        self.url = base_url.rstrip("/") + REGISTRY
        self.hostname = hostname
        self.fetch = fetch or _fetch
        self.serial = ""
        self.samples: list[Sample] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Finds the machine's serial now (ValueError if it cannot be found), then reads in the background."""
        serial, why = find_serial(self.fetch(self.url), self.hostname)
        if not serial:
            raise ValueError(f"the registry at {self.url} gives no one machine at {self.hostname}: {why}")
        self.serial = serial
        self._thread = threading.Thread(target=self._run, name="registry-watch", daemon=True)
        self._thread.start()

    def stop(self) -> list[Sample]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=TIMEOUT + PERIOD + 5)
        return list(self.samples)

    def _run(self) -> None:
        began = time.monotonic()
        while not self._stop.is_set():
            t = time.monotonic() - began
            try:
                sample = read_row(self.fetch(self.url), self.serial, t)
            except Exception as exc:  # noqa: BLE001 - an unreadable registry is a sample, and it fails the verdict
                sample = Sample(t, error=f"{type(exc).__name__}: {exc}"[:200])
            self.samples.append(sample)
            self._stop.wait(PERIOD)


def _fetch(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "fpgas-online-e2e-tests registry watch"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310 - https, the site under test
        return response.read().decode("utf-8")
