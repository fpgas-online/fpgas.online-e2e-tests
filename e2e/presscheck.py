"""The in-use check immediately before each press, with the run's own web terminal and upload left out (issue 146).

The daily run asks whether a board is in use before it starts on it (e2e.daily_full); a visitor can come in the
minutes between that and a press. So each press asks again, by the same definition (e2e.inuse, the agents' tool's),
just before it: the Reset's click, the Acorn load's first step and its detach, and the plain upload. Idle: the press
goes on. In use or unknown: it is not made, and InUseBeforePress says why.

What the run itself does on the board is left out only by what the tool defines, never by a rule of e2e's own:
- its web terminal, by the tool's nonce: a fresh one is typed on the run's own pane (`tmux set-option -p @fo_self`),
  and the script leaves that client, terminal and pane out only when everything about them agrees (`self=''`);
- its upload, by the tool's `uploads_ignore_s`: the time is noted immediately before the run uploads its file
  (`note_upload`), and a later check ignores an ~/Uploads change younger than the time since then. Nothing older is
  ignored, and a check before any upload of the run's ignores nothing. A visitor's upload in the seconds between the
  run's upload and the press is not told from the run's: each check's line says how many seconds were ignored.

Each check is a line of the press log (e2e.presslog), just before its press's own line, so the day's summary says
what each check read, in the script's own words where it gave them.
"""

from __future__ import annotations

import time

from e2e import inuse, presslog
from e2e.picker import named

# The words the daily run's summary reads a skip for a visitor by (e2e.daily_full.BUSY is the same text).
BUSY = "in use by a visitor"

_upload_started: dict[str, float] = {}  # hostname -> time.monotonic() just before the run's own upload to it


class InUseBeforePress(Exception):  # noqa: N818 - named for what it says, as TerminalBusy is
    """The board read in use, or unknown, immediately before a press: the press was not made.

    Not an AssertionError and not a TerminalBusy, so nothing that handles those on the way out can swallow it; the
    disruptive tests turn it into a skip (tests/busy.py), as for a visitor on the terminal.
    """

    def __init__(self, press: str, verdict: inuse.Verdict):
        self.press, self.verdict = press, verdict
        super().__init__(f"{BUSY} before {press}: {verdict.said()}")


def note_upload(hostname: str) -> None:
    """Call immediately before the run uploads its own file to this board."""
    _upload_started[hostname] = time.monotonic()


def uploads_ignore_s(hostname: str) -> float | None:
    """The tool's `uploads_ignore_s` for a check of this board now: the seconds since the run began its own upload to
    it, or None (nothing ignored) if it has not uploaded."""
    started = _upload_started.get(hostname)
    return None if started is None else time.monotonic() - started


def ignoring(ignore: float | None) -> str:
    """What a check's line says of the upload window it passed: its length is the gap in which a visitor's upload is
    not told from the run's."""
    if ignore is None:
        return "~/Uploads: nothing ignored, the run had not uploaded"
    return f"~/Uploads: a change younger than {ignore:.1f} s ignored, the time since the run began its upload"


def check_before_press(session, press: str) -> inuse.Verdict:
    """Ask, just now, whether this board is in use, leaving the run's own terminal and upload out; return the verdict
    if idle, else raise InUseBeforePress. `session.inuse_check(nonce, uploads_ignore_s)` is the check (the conftest
    attaches it); `press` names the press, as "the Reset".

    Raises AssertionError (a failure of the run's own, not a visitor) if the nonce could not be set on its own pane.
    """
    nonce = inuse.new_nonce()
    session.terminal.run(f"tmux set-option -p @fo_self {nonce}")
    status, detail = session.terminal.exit_status()
    if status != 0:
        raise AssertionError(
            f"the in-use check before {press} could not mark the run's own terminal: `tmux set-option` gave exit "
            f"status {status} ({detail}), so nothing was pressed"
        )
    ignore = uploads_ignore_s(session.board.hostname)
    verdict = session.inuse_check(nonce, ignore)
    presslog.record(f"{named(session.board)}: before {press}: in use? {verdict.said()} [{ignoring(ignore)}]")
    if not verdict.idle:
        raise InUseBeforePress(press, verdict)
    return verdict
