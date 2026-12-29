"""The in-use check immediately before each press, with the run's own web terminal and upload left out (issue 146).

The daily run asks whether a board is in use before it starts on it (e2e.daily_full); a visitor can come in the
minutes between that and a press. So each press asks again, by the same definition (e2e.inuse, the agents' tool's),
just before it: the Reset's click, the Acorn load's first step and its detach, and the plain upload. Idle: the press
goes on. In use or unknown: it is not made, and InUseBeforePress says why.

What the run itself does on the board is left out only by what the tool defines, never by a rule of e2e's own:
- its web terminal, by the tool's nonce: a fresh one is typed on the run's own pane (`tmux set-option -p @fo_self`),
  and the script leaves that client, terminal and pane out only when everything about them agrees (`self=''`);
- its own changes to ~/Uploads (its upload, and the delete of that file afterwards), by the tool's own-window rule
  (fpgas.online-mcp issue 58, e2e-tests issue 154): the run notes each change's start and end on its own clock
  (`note_own_change`: the upload from just before its POST to the site's answer; the delete from just before the `rm`
  is typed to its prompt back), and states them to the check as one window, from the first start to the last end.
  The tool then takes the board's ~/Uploads changes as the run's only when every change the script lists is inside
  that window (5 s either side); any other change, older or younger, by anyone, reads in use. With no change of the
  run's, nothing is stated, and every change counts. A visitor's change made inside the run's own window, at most
  120 s by the tool's rule, is not told from the run's; each check's line gives that window, as the tool says it.

Each check is a line of the press log (e2e.presslog), just before its press's own line, so the day's summary says
what each check read, in the script's own words where it gave them.
"""

from __future__ import annotations

import time

from e2e import inuse, presslog
from e2e.picker import named

# The words the daily run's summary reads a skip for a visitor by (e2e.daily_full.BUSY is the same text).
BUSY = "in use by a visitor"

_RUN_STARTED = time.monotonic()  # a window stated as the run's own may not start before the run did
_own: dict[str, tuple[float, float]] = {}  # hostname -> (start, end) on time.monotonic() of the run's own changes


class InUseBeforePress(Exception):  # noqa: N818 - named for what it says, as TerminalBusy is
    """The board read in use, or unknown, immediately before a press: the press was not made.

    Not an AssertionError and not a TerminalBusy, so nothing that handles those on the way out can swallow it; the
    disruptive tests turn it into a skip (tests/busy.py), as for a visitor on the terminal.
    """

    def __init__(self, press: str, verdict: inuse.Verdict):
        self.press, self.verdict = press, verdict
        super().__init__(f"{BUSY} before {press}: {verdict.said()}")


def note_own_change(hostname: str, start: float, end: float) -> None:
    """The run changed this board's ~/Uploads itself between `start` and `end` (time.monotonic()): its upload, from
    just before the POST to the site's answer, or its delete. Kept as one window, from the first start to the last."""
    first, last = _own.get(hostname, (start, end))
    _own[hostname] = (min(first, start), max(last, end))


def own(hostname: str) -> inuse.OwnChanges | None:
    """The run's own changes to this board's ~/Uploads, to state to a check now, or None if it made none. ValueError
    for a window the tool would refuse (inuse.own_changes)."""
    if hostname not in _own:
        return None
    start, end = _own[hostname]
    return inuse.own_changes(start, end, _RUN_STARTED, time.monotonic())


NOTHING_STATED = "~/Uploads: no change of the run's to state, so every change counts"


def check_before_press(session, press: str) -> inuse.Verdict:
    """Ask, just now, whether this board is in use, leaving the run's own terminal and upload out; return the verdict
    if idle, else raise InUseBeforePress. `session.inuse_check(nonce, own)` is the check (the conftest attaches it);
    `own` is the run's own ~/Uploads window (`own`), or None; `press` names the press, as "the Reset".

    Raises AssertionError (a failure of the run's own, not a visitor), before anything is typed, if the run's own
    window is one the tool would refuse, and, before the check, if the nonce could not be set on its own pane.
    """
    try:
        stated = own(session.board.hostname)
    except ValueError as exc:  # the run's own window is one the tool would refuse: its fault, not a visitor
        raise AssertionError(f"the in-use check before {press} could not state the run's own ~/Uploads changes: {exc}; "
                             "so nothing was pressed") from exc
    nonce = inuse.new_nonce()
    session.terminal.run(f"tmux set-option -p @fo_self {nonce}")
    status, detail = session.terminal.exit_status()
    if status != 0:
        raise AssertionError(
            f"the in-use check before {press} could not mark the run's own terminal: `tmux set-option` gave exit "
            f"status {status} ({detail}), so nothing was pressed"
        )
    verdict = session.inuse_check(nonce, stated)
    said = verdict.said() + ("" if stated is not None else f" [{NOTHING_STATED}]")
    presslog.record(f"{named(session.board)}: before {press}: in use? {said}")
    if not verdict.idle:
        raise InUseBeforePress(press, verdict)
    return verdict
