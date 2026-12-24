"""What a board page says about the board's state, its status socket and a Reset's power cut (e2e-tests issue 91).

Readers only: each takes text or records the browser gave and returns what it found, so that the unit tests can run
them on real records. The journeys (e2e.journeys) do the waiting and record the evidence.

Every wording matched here is pinned to the place it comes from, at the commits live at welland on 24 Dec 2026:
fpgas.online-site 4b19559 and fpgas.online-poe 9d0f05b. A site or poe that words a line differently matches none of
these, and the check that reads it fails with the line as the page gave it and the place it was pinned to, so the
change is seen and this file is brought up to date, never guessed around.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

SITE = "fpgas.online-site 4b19559"
POE = "fpgas.online-poe 9d0f05b"

# -- the state line (#boot-check) ---------------------------------------------------------------------------------

STATE_LINE = "#boot-check"

_T = r"(\d\d:\d\d:\d\d)"  # every clock time on the page: toISOString().slice(11, 19), or poe's clock(), "HH:MM:SS"

# The server's line, which the page has as it loads (pibfpgas/src/pibfpgas/templates/fpga.html:144-146), read as
# innerText and with its runs of white space made one space: "Passed its boot check 3 h ago, and has been running
# since. It is checked each time its Raspberry Pi starts. What was tested: pcie-link, ... wiring. The full results".
PASSED = re.compile(
    r"Passed its boot check (?P<when>.+?), and has been running since\. It is checked each time its Raspberry Pi "
    r"starts\.(?: What was tested: (?P<tests>.+?)\.)? The full results"
)
PASSED_FROM = f"{SITE} pibfpgas/src/pibfpgas/templates/fpga.html:144-146"

# The page's own lines, which replace the server's while it follows the board (pistat/src/pistat/static/dcws.js).
# show_state (dcws.js:274-276): what the board is doing and since when, its last step if one came, and the ending.
_STEP = r"(?:; last step: (?P<step>[^;]+?), heard at " + _T.replace("(", "(?P<heard>", 1) + r" UTC)?"
_ENDING = r"\. This line says when it is ready again\."
# cut_words (dcws.js:300-307): the gateway's own times for the cut, and for the on, or when it is due, or that the
# switch did not confirm it.
POWER_CUT = re.compile(
    r"Restarting: its power was cut at (?P<cut>\d\d:\d\d:\d\d) UTC"
    r"(?: and switched on again at (?P<on>\d\d:\d\d:\d\d) UTC"
    r"|; the switch did not confirm switching it back on at (?P<failed>\d\d:\d\d:\d\d) UTC, and the site tries again"
    r"|, and comes back on by itself at (?P<due>\d\d:\d\d:\d\d) UTC)?" + _STEP + _ENDING
)
POWER_CUT_FROM = f"{SITE} pistat/src/pistat/static/dcws.js:274-276 (show_state) and 300-307 (cut_words)"
# restarting() with 'Restarting: its Raspberry Pi was first heard from again' (dcws.js:288, 456).
FIRST_HEARD = re.compile(
    r"Restarting: its Raspberry Pi was first heard from again at (?P<at>\d\d:\d\d:\d\d) UTC" + _STEP + _ENDING
)
FIRST_HEARD_FROM = f"{SITE} pistat/src/pistat/static/dcws.js:288 and 456"
# follow_board's offline (dcws.js:430-431).
OFFLINE = re.compile(
    r"Offline: its Raspberry Pi (?:was last heard from at (?P<heard_at>\d\d:\d\d:\d\d) UTC"
    r"|stopped answering; noticed at (?P<noticed>\d\d:\d\d:\d\d) UTC)" + _STEP + _ENDING
)
OFFLINE_FROM = f"{SITE} pistat/src/pistat/static/dcws.js:430-431"
# server_state's say() (dcws.js:359-363) and again() (dcws.js:372-373).
NOT_SAID = re.compile(
    r"(?P<what>The board is not offered just now|Could not read the board's state) \(\d\d:\d\d:\d\d UTC\): load this "
    r"page again(?: to see why)?\."
)
NOT_SAID_FROM = f"{SITE} pistat/src/pistat/static/dcws.js:359-363"
CHECK_FINISHED = re.compile(
    r"Its boot check finished at (?P<at>\d\d:\d\d:\d\d) UTC; this line shows the board's state within two minutes\."
)
CHECK_FINISHED_FROM = f"{SITE} pistat/src/pistat/static/dcws.js:372-373"

_KINDS = (
    ("passed", PASSED, PASSED_FROM),
    ("power-cut", POWER_CUT, POWER_CUT_FROM),
    ("first-heard", FIRST_HEARD, FIRST_HEARD_FROM),
    ("offline", OFFLINE, OFFLINE_FROM),
    ("not-said", NOT_SAID, NOT_SAID_FROM),
    ("check-finished", CHECK_FINISHED, CHECK_FINISHED_FROM),
)
EVERY_WORDING = "; ".join(sorted({source for _, _, source in _KINDS}))


@dataclass(frozen=True)
class StateLine:
    """One reading of the state line. `kind` is one of _KINDS' names, or "unknown" when no wording matched."""

    text: str
    kind: str
    source: str  # where the matched wording comes from; for "unknown", every place a wording was taken from
    times: dict[str, str] = field(default_factory=dict)  # the named times the wording carries, "HH:MM:SS"

    @property
    def ready(self) -> bool:
        """The line an offered board whose boot check passed has: the server's own."""
        return self.kind == "passed"


def read_state_line(text: str) -> StateLine:
    """What the state line says. White space is made single spaces first, as innerText of the template's lines."""
    said = " ".join(text.split())
    for kind, pattern, source in _KINDS:
        match = pattern.fullmatch(said)
        if match:
            times = {k: v for k, v in match.groupdict().items() if v and re.fullmatch(_T, v)}
            return StateLine(said, kind, source, times)
    return StateLine(said, "unknown", EVERY_WORDING)


# -- the status log (#log<port>) ------------------------------------------------------------------------------------

# addTextAndScrollToBottom (dcws.js:95-99): every line the page adds is "HH:MM:SS UTC: <text>", by the page's clock.
LOG_LINE = re.compile(r"^(?P<at>\d\d:\d\d:\d\d) UTC: (?P<text>.*?)[ \t\r]*$", re.MULTILINE)
LOG_LINE_FROM = f"{SITE} pistat/src/pistat/static/dcws.js:95-99"
# dead() (dcws.js:550-551): a heartbeat that was not answered in time.
NO_ANSWER = "status log: no answer from the site since "
NO_ANSWER_FROM = f"{SITE} pistat/src/pistat/static/dcws.js:550-551"
# onclose (dcws.js:636-638): the socket closed by itself.
CLOSED = "socket closed, reconnecting in "
CLOSED_FROM = f"{SITE} pistat/src/pistat/static/dcws.js:636-638"


def log_lines(text: str) -> list[tuple[str, str]]:
    """(the page's clock, the line's text) of each line the page added; lines of another shape are left out."""
    return [(m["at"], m["text"]) for m in LOG_LINE.finditer(text)]


def lost_lines(text: str) -> list[str]:
    """The status log's lines that say its socket was lost: unanswered heartbeats and closes."""
    return [f"{at} UTC: {said}" for at, said in log_lines(text) if said.startswith((NO_ANSWER, CLOSED))]


# -- a Reset's power lines, from the gateway ------------------------------------------------------------------------

# poe snmp_switch/views.py:407 (_off, timed): the switch's answer to the off, and when the on is due.
POWER_OFF = re.compile(r"snmp: set power off at (?P<at>\d\d:\d\d:\d\d) UTC; on due at (?P<due>\d\d:\d\d:\d\d) UTC")
POWER_OFF_FROM = f"{POE} src/snmp_switch/views.py:407"
# poe snmp_switch/views.py:438 (_on, timed, by "the Reset") and owed.py:321 (the switch poller's on, when the Reset's
# own did not come). Both say the power is on again; only these two finish a Reset.
POWER_ON = re.compile(
    r"snmp: set power on at (?P<at>\d\d:\d\d:\d\d) UTC, by (?P<by>the Reset"
    r"|the switch poller: the power cycle's own on did not come)"
)
POWER_ON_FROM = f"{POE} src/snmp_switch/views.py:438 and src/snmp_switch/owed.py:321"
# poe snmp_switch/views.py:441-442: the switch did not confirm the on.
POWER_ON_FAILED = re.compile(
    r"snmp: the switch did not confirm switching the power back on at (?P<at>\d\d:\d\d:\d\d) UTC; the switch poller "
    r"tries again"
)
POWER_ON_FAILED_FROM = f"{POE} src/snmp_switch/views.py:441-442"

# How long a Reset holds the power off, by the gateway's own times: SNMP_SWITCH_ON_AFTER_OFF, poe's default of 10 s
# (src/snmp_switch/policy.py:53), which welland does not change (fpgas.online-infra ansible/roles/site/defaults/
# main.yml:44 states the 10 s in a comment and sets nothing). The off is timed from the switch's answer to it and the
# Reset's thread sends the on only at that time plus 10 s; both lines' times are the same clock cut to the second
# (clock()), so a Reset's own on reads 10 s or more. The band's floor is 9 s, one below that: an on that comes early
# (the old immediate on read 0 s) fails. Above 10 s, the on waits for the port's lock and takes up to ON_ATTEMPTS (3)
# tries ON_RETRY_SECONDS (1 s) apart (poe src/snmp_switch/views.py:43-44): 20 s is ten seconds for that.
# The switch poller's on is not inside the band, by design: the poller acts only FINISH_AFTER (15 s) past the due time
# (poe src/snmp_switch/owed.py:44, checked at 276 and 282), so its on reads 25 s or more. Its line ends the Reset (the
# log check passes, and says it was the poller's), and the off-time check fails: the Reset's own on did not come, and
# the board was off for more than twice what a visitor is told ("comes back on by itself in a few seconds").
OFF_SECONDS = (9, 20)


@dataclass(frozen=True)
class PowerCycle:
    off_at: str  # the gateway's clock, as its lines give it
    due_at: str
    on_at: str
    by: str  # "the Reset", or the switch poller's words
    off_line: str
    on_line: str

    @property
    def off_seconds(self) -> int:
        """How long the power was off by the gateway's own two times, across midnight too."""
        return (_seconds(self.on_at) - _seconds(self.off_at)) % 86400


def _seconds(clock: str) -> int:
    h, m, s = (int(part) for part in clock.split(":"))
    return h * 3600 + m * 60 + s


def power_cycle(added: str) -> tuple[PowerCycle | None, str]:
    """The Reset's off and on, from the status log lines a Reset added: (the cycle, "") or (None, why not).

    The first off line is the Reset's; the on that finishes it is the first on line after it. A line that says the
    switch did not confirm the on is the answer when it comes first, and no cycle.
    """
    lines = log_lines(added)
    off = next(((i, POWER_OFF.fullmatch(t), t) for i, (_, t) in enumerate(lines) if POWER_OFF.fullmatch(t)), None)
    if off is None:
        return None, (f"no line of the shape {POWER_OFF.pattern!r} ({POWER_OFF_FROM}) in what the Reset added: "
                      f"{[t for _, t in lines if t.startswith('snmp:')]}")
    i, off_match, off_line = off
    for _, said in lines[i + 1 :]:
        failed = POWER_ON_FAILED.fullmatch(said)
        if failed:
            return None, f"the gateway said {said!r} ({POWER_ON_FAILED_FROM}): the on was not confirmed"
        on = POWER_ON.fullmatch(said)
        if on:
            return PowerCycle(off_match["at"], off_match["due"], on["at"], on["by"], off_line, said), ""
    after = [t for _, t in lines[i + 1 :] if t.startswith("snmp:")]
    return None, (f"after {off_line!r} no line of the shape {POWER_ON.pattern!r} ({POWER_ON_FROM}); the gateway's "
                  f"lines after it: {after}")


def off_time_verdict(cycle: PowerCycle) -> tuple[bool, str]:
    """Whether the power stayed off OFF_SECONDS long by the gateway's own times."""
    low, high = OFF_SECONDS
    took = cycle.off_seconds
    return low <= took <= high, (f"off at {cycle.off_at} UTC, on at {cycle.on_at} UTC by {cycle.by}: {took} s off, "
                                 f"against {low} to {high} s (SNMP_SWITCH_ON_AFTER_OFF 10 s; e2e/pagestate.py "
                                 "OFF_SECONDS says why the band is that wide)")


def disagreements(cycle: PowerCycle, readings: list[StateLine]) -> tuple[list[str], int]:
    """Where the state lines read during the Reset disagree with the gateway's lines, and how many lines carried
    the gateway's times (cut_words' lines with a due, an on or a failure).

    A "power-cut" line without any of those is restarting()'s, by the page's own clock (dcws.js:288), and is not
    compared: it says only that the page saw its Reset answered. A line with the on must exist: "" is never agreement.
    """
    wrong, compared, on_seen = [], 0, False
    for reading in readings:
        if reading.kind != "power-cut":
            continue
        times = reading.times
        if not ({"due", "on", "failed"} & times.keys()):
            continue
        compared += 1
        want = {"cut": cycle.off_at, "due": cycle.due_at, "on": cycle.on_at}
        for key in ("cut", "due", "on"):
            if key in times and times[key] != want[key]:
                wrong.append(f"{reading.text!r}: {key} {times[key]}, the gateway's line says {want[key]}")
        if "failed" in times:
            wrong.append(f"{reading.text!r}: says the switch did not confirm the on; the gateway's line: "
                         f"{cycle.on_line!r}")
        on_seen = on_seen or "on" in times
    if not on_seen:
        wrong.append(f"no state line said the power was switched on again (at {cycle.on_at} UTC by the gateway's "
                     f"line); read: {[r.text for r in readings]}")
    return wrong, compared


# -- the status socket's heartbeat (site issue 308) ------------------------------------------------------------------

# The page's frames (dcws.js:536): {"heartbeat": n}, HEARTBEAT_MS (25 s, dcws.js:515) after the socket opened or the
# last answer; the site answers with the same n to this page only (pistat/src/pistat/consumers.py:40-43; the page
# reads it at dcws.js:645), and the page takes a socket silent for ANSWER_MS (10 s, dcws.js:516) as dead. The socket's
# address: '/ws/pistat/' + the board's name (dcws.js:605-609).
HEARTBEAT_MS = 25_000
ANSWER_MS = 10_000
HEARTBEAT_FROM = f"{SITE} pistat/src/pistat/static/dcws.js:515-538 and 645, pistat/src/pistat/consumers.py:40-43"
SOCKET_PATH = "/ws/pistat/"


@dataclass(frozen=True)
class Frame:
    at: float  # seconds, by any one clock
    what: str  # "open", "close", "sent", "answered"
    payload: str = ""


def heartbeat_number(payload: str) -> int | None:
    """n of a {"heartbeat": n} frame, or None for any other frame."""
    try:
        data = json.loads(payload)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict) or set(data) != {"heartbeat"} or type(data["heartbeat"]) is not int:
        return None
    return data["heartbeat"]


def heartbeat_verdict(frames: list[Frame], now: float) -> tuple[bool, str]:
    """Did the status socket stay up and answer: one socket, never closed, at least one heartbeat answered with its
    own number, and every heartbeat sent ANSWER_MS or more before `now` answered within ANSWER_MS?"""
    opened = [f for f in frames if f.what == "open"]
    closed = [f for f in frames if f.what == "close"]
    sent = [(f.at, heartbeat_number(f.payload)) for f in frames if f.what == "sent"]
    sent = [(at, n) for at, n in sent if n is not None]
    answered = [(f.at, heartbeat_number(f.payload)) for f in frames if f.what == "answered"]
    answered = [(at, n) for at, n in answered if n is not None]
    problems = []
    if len(opened) != 1:
        problems.append(f"{len(opened)} status sockets opened, not one")
    if closed:
        problems.append(f"the status socket closed {len(closed)} time(s)")
    pairs = []
    for at, n in sent:
        answer = next((a for a, m in answered if m == n and a >= at), None)
        if answer is None:
            if now - at >= ANSWER_MS / 1000:
                problems.append(f"heartbeat {n} sent and not answered within {ANSWER_MS / 1000:.0f} s")
        elif answer - at > ANSWER_MS / 1000:
            problems.append(f"heartbeat {n} answered after {answer - at:.2f} s, more than {ANSWER_MS / 1000:.0f} s")
        else:
            pairs.append((n, answer - at))
    if not pairs:
        problems.append("no heartbeat was answered")
    said = ", ".join(f"heartbeat {n} answered in {took:.2f} s" for n, took in pairs) or "no heartbeat answered"
    return not problems, ("; ".join(problems) + "; " if problems else "") + said + f" ({HEARTBEAT_FROM})"


class SocketFrames:
    """The status socket's opens and closes, and its heartbeat frames both ways, of one page from its first load.

    attach() before the page is loaded: the socket opens as the page loads, and a socket opened before the listener
    was attached is never reported. Only heartbeat frames are kept: the others carry the board's log lines.
    """

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.frames: list[Frame] = []

    def attach(self, page) -> None:
        page.on("websocket", self._socket)

    def _socket(self, ws) -> None:
        if SOCKET_PATH not in ws.url:
            return  # the terminal's and the camera's sockets
        self.frames.append(Frame(self.clock(), "open"))
        ws.on("close", lambda _ws: self.frames.append(Frame(self.clock(), "close")))
        ws.on("framesent", lambda payload: self._frame("sent", payload))
        ws.on("framereceived", lambda payload: self._frame("answered", payload))

    def _frame(self, what: str, payload) -> None:
        if isinstance(payload, str) and heartbeat_number(payload) is not None:
            self.frames.append(Frame(self.clock(), what, payload))

    def opened_at(self) -> float | None:
        return next((f.at for f in self.frames if f.what == "open"), None)
