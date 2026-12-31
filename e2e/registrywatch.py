"""A board's row in the site's registry, read in rounds while a Reset runs (e2e-tests issue 91).

A Reset's board is restarting, not gone: from the cut until its next boot's check ends the registry calls it
"checking", and when the check passes "operational" again. "attention" is what a Pi gets that stopped checking in
without a cut the gateway knows of, and "missing" one silent for six hours (fpgas.online-site 4b19559
fleet/src/fleet/services.py:541-562, condition(); the registry's words for them, management/src/management/views/
fpgas.py:555 and 570). So a row that reads either during a Reset is the site taking the restart for an outage.

Each round also reads the public board list, /fpgas/, which is what a visitor is offered: the site builds it with a
reader of its own (fpgas.online-site 20eb2b0 pibfpgas/src/pibfpgas/views.py:18, pis.py:243-253: offered_checks), not the
registry's, and leaves out every board it does not offer. A round is the registry's read, the list's read, then a pause
of PERIOD, so reads come PERIOD plus the time of two reads apart. A sampler cannot show that an offer shorter than the
time between two reads never happened: the site's own unit tests guard that race (site issue 331); these reads check
that the list and the registry agree on a real Reset (e2e-tests issue 108).

The reads go through urllib in a thread of their own, as the visitor-side proofs of 24 Dec 2026 read the row
(scratch data/visitor/2026-12-24/reset-309): Playwright's pages belong to the test's thread and are busy waiting on
the camera and the terminal.
"""

from __future__ import annotations

import datetime
import json
import threading
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from e2e.site import parse_boards

REGISTRY = "/fleet/registry.json"
BOARD_LIST = "/fpgas/"
LISTED_FROM = "fpgas.online-site 20eb2b0 pibfpgas/src/pibfpgas/views.py:18 and pis.py:243-253"
RESTARTING = ("operational", "checking")
CONDITIONS_FROM = "fpgas.online-site 4b19559 management/src/management/views/fpgas.py:555 and 570"
PERIOD = 1.0
TIMEOUT = 10
# The registry stops offering a board only when the gateway's power-cycle record reaches the site (site 6426bbe
# fleet/src/fleet/services.py, _cut_since_beat): both recorded Resets (fixtures/pagestate) were still offered at a read
# about 1 to 2 s after the off line's second, and offered False at the next. So the window is not opened at the cut:
# it opens at the first read that says offered False, which must begin within FLIP of the off line's second. Measured
# from the registry's own flip, clock skew between the runner and the gateway does not matter there.
FLIP = datetime.timedelta(seconds=10)


@dataclass(frozen=True)
class Sample:
    t: float  # seconds after the watch started
    condition: str | None = None
    offered: bool | None = None
    check: str | None = None
    error: str = ""
    at: datetime.datetime | None = None  # UTC, when the read began
    check_at: datetime.datetime | None = None  # when the registry's check result was set, as it gives it

    def when(self) -> str:
        return _when(self.t, self.at)

    def said(self) -> str:
        if self.error:
            return f"{self.when()}: unreadable ({self.error})"
        return f"{self.when()}: {self.condition}, offered {self.offered}, check {self.check}"


def _when(t: float, at: datetime.datetime | None) -> str:
    if at is None:
        return f"{t:.0f} s"
    return f"{at:%H:%M:%S}.{at.microsecond // 100000} UTC (+{t:.0f} s)"


@dataclass(frozen=True)
class Listing:
    """One read of the public board list: whether it listed the board, so offered it to visitors."""

    t: float  # seconds after the watch started
    listed: bool | None = None
    error: str = ""
    at: datetime.datetime | None = None  # UTC, when the read began
    done: datetime.datetime | None = None  # UTC, when it ended

    def said(self) -> str:
        if self.error:
            return f"{_when(self.t, self.at)}: unreadable ({self.error})"
        return f"{_when(self.t, self.at)}: {'listed' if self.listed else 'not listed'}"


def read_listing(html: str, hostname: str, t: float, at: datetime.datetime | None = None,
                 done: datetime.datetime | None = None) -> Listing:
    """Whether the /fpgas/ page `html` has a card for `hostname`, as one read; a page whose cards cannot be read, or
    that has two cards for it, is unreadable."""
    try:
        cards = [b for b in parse_boards(html) if b.hostname == hostname]
    except ValueError as exc:
        return Listing(t, error=f"the board list's cards cannot be read ({exc})"[:200], at=at, done=done)
    if len(cards) > 1:
        return Listing(t, error=f"{len(cards)} cards for {hostname}", at=at, done=done)
    return Listing(t, bool(cards), at=at, done=done)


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


def read_row(text: str, serial: str, t: float, at: datetime.datetime | None = None) -> Sample:
    """The machine `serial`'s row, as one sample; `at` is when the read began (UTC)."""
    try:
        machines = json.loads(text)["machines"]
    except (ValueError, KeyError, TypeError) as exc:
        return Sample(t, error=f"not the registry document ({exc!r})", at=at)
    rows = [m for m in machines if isinstance(m, dict) and m.get("serial") == serial]
    if len(rows) != 1:
        return Sample(t, error=f"{len(rows)} rows for serial {serial}", at=at)
    row = rows[0]
    check = row.get("check") if isinstance(row.get("check"), dict) else {}
    try:
        check_at = datetime.datetime.fromisoformat(check["at"]) if isinstance(check.get("at"), str) else None
    except ValueError:
        check_at = None
    if check_at is not None and check_at.tzinfo is None:
        check_at = None  # a time with no zone cannot be put against the cut: no check time
    return Sample(t, row.get("condition"), row.get("offered"), check.get("result"), at=at, check_at=check_at)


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


def cut_time(off_at: str, near: datetime.datetime) -> datetime.datetime:
    """The gateway's off time ("HH:MM:SS", UTC, as its line gives it) on the day that puts it nearest `near`."""
    h, m, sec = (int(part) for part in off_at.split(":"))
    days = (near.date() + datetime.timedelta(days=d) for d in (-1, 0, 1))
    candidates = [datetime.datetime(d.year, d.month, d.day, h, m, sec, tzinfo=datetime.UTC) for d in days]
    return min(candidates, key=lambda c: abs(c - near))


def offered_verdict(samples: list[Sample], cut: datetime.datetime) -> tuple[bool, str]:
    """From the registry's first "offered False" after the cut until the new boot's check has passed, no read offers
    the board (e2e-tests issue 108; site issue 331's second case). That first read must begin within FLIP of the off
    line's second. The first read after it that offers the board again must be operational with check "pass", after a
    read that said "verifying", and with a check time after the cut: that pass is the new boot's, not the old one
    carried over. An unreadable read in the window fails: it cannot show the board was not offered. A watch that ends
    before the board is offered again passes, and says so. An offer shorter than the time between two reads is not
    seen."""
    head = f"the gateway cut the power at {cut:%H:%M:%S} UTC"
    if not samples or any(s.at is None for s in samples):
        return False, f"{head}: a read has no time, so the window cannot be placed"
    after = [s for s in samples if s.at >= cut]
    flip = next((s for s in after if s.offered is False and not s.error), None)
    by = cut + datetime.timedelta(seconds=1) + FLIP
    if flip is None and samples[-1].at < by:
        return False, (f"{head}: the watch ended at {samples[-1].when()}, before the registry had to stop offering the "
                       f"board ({by:%H:%M:%S} UTC), so whether it did is not known")
    if flip is None or flip.at > by:
        seen = f"the first was {flip.said()}" if flip else f"none of {len(after)} reads after the cut"
        return False, (f"{head}: the registry did not stop offering the board by {by:%H:%M:%S} UTC "
                       f"({FLIP.seconds} s after the off line's second); {seen}")
    head = (f"{head}; the registry stopped offering it at {flip.said()}, "
            f"{(flip.at - cut).total_seconds():.1f} s after the off line's second began")
    window = samples[samples.index(flip):]
    verifying = None
    for s in window:
        if s.error:
            return False, f"{head}: {s.said()}, so whether the board was offered then is not known"
        if s.check == "verifying" and verifying is None:
            verifying = s
        if s.offered is False:
            continue
        new_pass = s.check_at is not None and s.check_at >= cut
        if s.offered is True and s.condition == "operational" and s.check == "pass" and verifying and new_pass:
            return True, (f"{head}: {window.index(s)} reads offered False until {verifying.said()}, then "
                          f"{s.said()}, its check set at {s.check_at:%H:%M:%S} UTC, after the cut")
        why = ("before any read said verifying" if verifying is None
               else "with no check time after the cut" if not new_pass else "and not as operational with check pass")
        return False, f"{head}: {s.said()}, {why}: offered while the board was off or not yet checked"
    return True, (f"{head}: all {len(window)} offered False; the board was not offered again before the watch ended "
                  f"({window[-1].said()})")


def listed_verdict(listings: list[Listing], samples: list[Sample], cut: datetime.datetime) -> tuple[bool, str]:
    """From the board list's first read after the cut that leaves the board out until the registry offers it again, no
    read of the list offers it (e2e-tests issue 108; site issue 331). That first read must begin within FLIP of the off
    line's second, as the registry's must. A read that lists the board again passes when the registry's re-offer (its
    first read that offers it after its own first "offered False" after the cut) began before the list's read ended, or
    is the next registry read after it: no registry read begun between the two says offered False. The board's new check
    may pass between the registry's read and the list's of one round (review of PR 116), so a listing one round ahead of
    the registry is no fault; a listing at the new boot's first beat (site issue 331) is followed by registry reads that
    still say offered False, so it fails. Both times are this runner's own, so the gateway's clock does not matter.
    Registry reads after its re-offer are not judged here, as offered_verdict does not judge them. An unreadable read in
    the window fails, of the list or of the registry between a listing and the re-offer, as does a registry read there
    that does not say whether it offers the board. Every change of the list is printed, with the longest gap between
    two registry reads, which a list read widens, whatever the verdict. An offer shorter than the time between two reads
    is not seen."""
    head = f"the gateway cut the power at {cut:%H:%M:%S} UTC"
    gaps = [(b.at - a.at).total_seconds() for a, b in zip(samples, samples[1:]) if a.at and b.at]
    gap = f"; the longest gap between two registry reads: {max(gaps):.1f} s" if gaps else ""
    if not listings or any(x.at is None or x.done is None for x in listings):
        return False, f"{head}: a read of the board list has no time, so the window cannot be placed{gap}"
    shown, last = [], None
    for x in listings:
        key = (x.listed, x.error)
        if key != last:
            shown.append(x.said())
            last = key
    changes = f"; the list changed ({LISTED_FROM}), in {len(listings)} reads: " + "; ".join(shown)
    changes += gap
    after = [x for x in listings if x.at >= cut]
    flip = next((x for x in after if x.listed is False and not x.error), None)
    by = cut + datetime.timedelta(seconds=1) + FLIP
    if flip is None and listings[-1].at < by:
        return False, (f"{head}: the watch ended at {listings[-1].said()}, before the list had to leave the board out "
                       f"({by:%H:%M:%S} UTC), so whether it did is not known{changes}")
    if flip is None or flip.at > by:
        seen = f"the first was {flip.said()}" if flip else f"none of {len(after)} reads after the cut"
        return False, (f"{head}: the board list did not leave the board out by {by:%H:%M:%S} UTC "
                       f"({FLIP.seconds} s after the off line's second); {seen}{changes}")
    head = (f"{head}; the board list left it out from {flip.said()}, "
            f"{(flip.at - cut).total_seconds():.1f} s after the off line's second began")
    timed = [s for s in samples if s.at is not None and not s.error]
    # The registry's own flip, as offered_verdict places it: its reads just after the cut may still offer the board.
    stopped = next((s for s in timed if s.at >= cut and s.offered is False), None)
    reoffer = None if stopped is None else next((s for s in timed if s.at > stopped.at and s.offered is True), None)
    window = listings[listings.index(flip):]
    for x in window:
        if x.error:
            return False, f"{head}: {x.said()}, so whether the board was listed then is not known{changes}"
        if not x.listed:
            continue
        unknown = None if reoffer is None else next(
            (s for s in samples if s.at is not None and x.done < s.at < reoffer.at
             and (s.error or not isinstance(s.offered, bool))), None)
        if unknown is not None:
            return False, (f"{head}: {x.said()}, then the registry read {unknown.said()}, before its re-offer, so "
                           f"whether the list was ahead of it then is not known{changes}")
        between = None if reoffer is None else next(
            (s for s in timed if x.done < s.at < reoffer.at and s.offered is False), None)
        if reoffer is not None and between is None:
            return True, (f"{head}: {window.index(x)} reads left it out, then {x.said()}, "
                          f"with the registry offering it again at {reoffer.said()}{changes}")
        why = (f"while the registry, read after this read ended, said {between.said()}" if between is not None
               else "and the registry did not offer it again while the watch ran")
        return False, f"{head}: {x.said()}, {why}: offered while the board was off or not yet checked{changes}"
    return True, (f"{head}: all {len(window)} reads left it out; it was not listed again before the watch ended"
                  f"{changes}")


class RegistryWatch:
    """Reads the row of the machine at `hostname`, then the board list, then pauses PERIOD, from start() to stop()."""

    def __init__(self, base_url: str, hostname: str, fetch=None):
        self.url = base_url.rstrip("/") + REGISTRY
        self.list_url = base_url.rstrip("/") + BOARD_LIST
        self.listings: list[Listing] = []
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
            self._thread.join(timeout=2 * TIMEOUT + PERIOD + 5)  # a round is two reads
        return list(self.samples)

    def wait_for(self, done: Callable[[Sample], bool], timeout: float, poll: float = PERIOD) -> Sample | None:
        """The newest sample once it satisfies `done`, or None if none has within `timeout` seconds. It fetches
        nothing: it reads what the watch's own rounds read (e2e-tests issue 168)."""
        deadline = time.monotonic() + timeout
        while True:
            last = self.samples[-1] if self.samples else None  # read once: the watch's thread may append meanwhile
            if last is not None and done(last):
                return last
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            time.sleep(min(poll, remaining))

    def _run(self) -> None:
        began = time.monotonic()
        while not self._stop.is_set():
            t = time.monotonic() - began
            at = datetime.datetime.now(datetime.UTC)
            try:
                sample = read_row(self.fetch(self.url), self.serial, t, at)
            except Exception as exc:  # noqa: BLE001 - an unreadable registry is a sample, and it fails the verdict
                sample = Sample(t, error=f"{type(exc).__name__}: {exc}"[:200], at=at)
            self.samples.append(sample)
            at = datetime.datetime.now(datetime.UTC)
            t = time.monotonic() - began
            try:
                html = self.fetch(self.list_url)
                listing = read_listing(html, self.hostname, t, at, datetime.datetime.now(datetime.UTC))
            except Exception as exc:  # noqa: BLE001 - an unreadable list is a read, and it fails in the window
                listing = Listing(t, error=f"{type(exc).__name__}: {exc}"[:200], at=at,
                                  done=datetime.datetime.now(datetime.UTC))
            self.listings.append(listing)
            self._stop.wait(PERIOD)


def _fetch(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "fpgas-online-e2e-tests registry watch"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310 - https, the site under test
        return response.read().decode("utf-8")
