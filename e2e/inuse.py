"""Is someone using this board? Asked before the daily run disrupts one, by the agents' tool's definition (issue 145).

One definition, not a second: fpgas.online-mcp's `src/fpgas_online_mcp/data/in_use.sh`, vendored byte for byte as
`e2e/data/in_use.sh` at SOURCE_COMMIT (scripts/inuse_drift.py fails the docs-drift job when the tool's copy moves),
read by that tool's own rules (its `inuse.parse_script_output`). The rule, as its skill page
`skills/fpgas-online/references/in-use.md` says: activity in the last 300 s (a tmux client active, an ssh terminal
in use, a change in ~/Uploads), any command running for another login, or a program running in a tmux window, means
in use. "Unknown" is never idle: a
check that could not be made, a line that says something could not be read, a failed ssh or no verdict line all count
as in use.

It is read with the login the suite already has, the visitor's: the board page's printed ssh command and the login
banner's password (e2e.sshclient). The page is read by a plain HTTP GET, with no browser, so no web terminal is
opened; the script runs as a non-interactive `ssh ... sh -s`, with no terminal, so it makes no tmux client, as the
tool runs it; and the script leaves its own connection out. So the check is no sign of use itself.

What it can read: other ssh connections, tmux clients and their idle time, programs running in tmux windows, ssh
terminals' idle time, the newest change in ~/Uploads, commands running for other logins. What it cannot: someone only
watching the page or the camera, which the tool's definition does not cover either.

What is reported: the verdict, and what decided it in the script's own words of kind and time ("tmux client, 40 s
ago"), never a visitor's address, terminal, command or file: the script's other lines carry those, and they are not
passed on (`why`).
"""

from __future__ import annotations

import html
import os
import re
import secrets
import string
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pexpect

from e2e.sshbanner import password_from_banner
from e2e.sshclient import (
    _HOST_KEY_QUESTION,
    _PRINTED_COMMAND,
    _SSH_PASSWORD_PROMPT,
    VISITOR_OPTIONS,
    banner_from,
    printed_command_argv,
)

SOURCE_REPO = "fpgas-online/fpgas.online-mcp"
SOURCE_COMMIT = "05392fff8ef4acc2153a66c4b6a49e7d1b95dee3"
SOURCE_PATH = "src/fpgas_online_mcp/data/in_use.sh"
SCRIPT_FILE = Path(__file__).with_name("data") / "in_use.sh"
# The one place the script sets its window: the tool's default, 300 s (its config.DEFAULT_LAST_ACTIVITY_S).
WINDOW = "win=300;"
SCRIPT_TIMEOUT_S = 60.0

IDLE, IN_USE, UNKNOWN = "idle", "in use", "unknown"

_VERDICT = re.compile(r"^verdict: (idle|in use|unknown.*)$")
_ACTIVE = re.compile(r"^active: (.*)$")
# Every `active:` line the script prints: its own words, a kind and a number, nothing of a visitor's.
_ACTIVE_KINDS = (
    re.compile(r"^tmux client, \d+ s ago$"),
    re.compile(r"^ssh terminal, \d+ s ago$"),
    re.compile(r"^~/Uploads change, \d+ s ago$"),
    re.compile(r"^(?:\d+|some) command\(s\) running for another login$"),
    re.compile(r"^a program running in a tmux window$"),
)
# Every line that makes the script's verdict unknown: the tool's _UNKNOWN_MARKERS, the same patterns, so that a line
# the tool counts as unknown is never missed here (a stricter pattern would let it read idle).
_UNKNOWN_MARKERS = (
    re.compile(r"^missing tool on host: "),
    re.compile(r"^tmux: unexpected: "),
    re.compile(r"^could not check: "),
    re.compile(r"^\s+pts/\S+ \S+ idle >= \? s$"),
    re.compile(r"^\s+could not find your own login"),
)
# What is said of such a line, matched only after the line was found by the markers above. Text of the line is passed
# on only where the script writes it as a fixed word: the tool it lists, the name of the check before its "(". Any
# other line the markers found is said by the fallback.
_UNKNOWN_SAID: tuple[tuple[re.Pattern[str], Callable[[re.Match[str]], str]], ...] = (
    (re.compile(r"^missing tool on host: ([\w-]+)$"), lambda m: f"the host lacks the tool {m[1]}"),
    (re.compile(r"^tmux: unexpected: "), lambda m: "tmux answered something unexpected"),
    (re.compile(r"^could not check: ([\w~/ ]+?) ?(?:\(|$)"), lambda m: f"could not check {m[1]}"),
    (re.compile(r"^\s+pts/\S+ \S+ idle >= \? s$"), lambda m: "an ssh terminal whose idle time could not be read"),
    (re.compile(r"^\s+could not find your own login"), lambda m: "the check could not find its own login"),
)
_UNKNOWN_FALLBACK = "a line that made the check unknown"
# The tool's rule for a caller's own ~/Uploads changes (its parse_script_output and _own_uploads_rule, fpgas.online-mcp
# issues 58 and 61, e2e-tests issue 154): a caller states one window per change of its own (from the change's start to
# its end, on its own clock; at most 4, oldest first, together at most 120 s), each turned into ages when the script
# read its clock: lo = (time the script was sent) - end, hi = (time its answer came) - start. A change is the caller's
# own only when the output has exactly one list of ~/Uploads changes, ages only, its smallest age the newest change's,
# and EVERY listed age within [lo - 5, hi + 5] of one of the windows; else the ~/Uploads change is activity, with the
# tool's why. With nothing stated, every change counts. The same patterns, numbers, comparisons and words as the
# tool's: TOOL_LINES holds them, and scripts/inuse_drift.py fails when the tool's inuse.py at the pin or on its default
# branch lacks one, so the rule keeps one definition.
_UPLOADS_ACTIVE = re.compile(r"^~/Uploads change, (\d+) s ago$")
_UPLOADS_LIST = re.compile(r"^changes in ~/Uploads under \d+ s \(s ago\): (-?\d+(?: -?\d+)*)$")
UPLOADS_SLACK_S = 5
MAX_OWN_WINDOW_S = 120
MAX_OWN_WINDOWS = 4
# The nonce a caller types on its own terminal's pane (`tmux set-option -p @fo_self <nonce>`) so that the script leaves
# that terminal out (fpgas.online-mcp issue 52, PR 54): the script's one line `self=''` becomes `self='<nonce>'`, only
# for a nonce of this form, which the script checks again itself (it cannot make a quote safe).
SELF_LINE = "\nself=''\n"
NONCE = re.compile(r"[A-Za-z0-9]{16,64}")
NONCE_LENGTH = 32
# The tool's own source lines (src/fpgas_online_mcp/inuse.py) that the rules here copy, whole lines as the tool has
# them: its unknown markers (TOOL_MARKERS, also its whole tuple, in order), the active and verdict patterns, the
# verdict's branches, its upload rule and its nonce form. scripts/inuse_drift.py reads them there. What it cannot see:
# the order of the branches, or a listed line kept but no longer reached; the tool's parser is read when it moves.
TOOL_PATH = "src/fpgas_online_mcp/inuse.py"
TOOL_MARKERS = (
    '    re.compile(r"^missing tool on host: "),',
    '    re.compile(r"^tmux: unexpected: "),',
    '    re.compile(r"^could not check: "),',
    '    re.compile(r"^\\s+pts/\\S+ \\S+ idle >= \\? s$"),',
    '    re.compile(r"^\\s+could not find your own login"),',
)
TOOL_LINES = (
    *TOOL_MARKERS,
    '_ACTIVE = re.compile(r"^active: (.*)$")',
    '_VERDICT = re.compile(r"^verdict: (idle|in use|unknown.*)$")',
    '    if script_verdict.startswith("unknown"):',
    "    if active:",
    "    if unknown:",
    '_UPLOADS_ACTIVE = re.compile(r"^~/Uploads change, (\\d+) s ago$")',
    '_UPLOADS_LIST = re.compile(r"^changes in ~/Uploads under \\d+ s \\(s ago\\): (-?\\d+(?: -?\\d+)*)$")',
    "UPLOADS_SLACK_S = 5",
    "MAX_OWN_WINDOW_S = 120",
    "MAX_OWN_WINDOWS = 4",
    "        return tuple((lo + (sent - self.at), hi + (received - self.at)) for lo, hi in self.windows)",
    "    for (older_lo, _), (_, newer_hi) in zip(out, out[1:], strict=False):",
    "        if newer_hi > older_lo:",
    "    cover = sum(hi - lo for lo, hi in out) + 2 * UPLOADS_SLACK_S * (len(out) - 1)",
    "    if len(out) > 1 and cover > MAX_OWN_WINDOW_S:",
    "    if len(windows) == 1:",
    "        return _window_text(windows[0])",
    '    return "; ".join(f"{i}: {_window_text(w)}" for i, w in enumerate(windows, 1))',
    '            raise ValueError("own_upload: the window\'s ages must be finite numbers")',
    "    if not 0 <= lo_s <= hi_s:",
    "    if hi_s - lo_s > MAX_OWN_WINDOW_S:",
    "    if hi_s > claim_age_s + UPLOADS_SLACK_S:",
    '    return f"{max(0, int(lo))}-{int(hi + 0.999)} s ago (±{UPLOADS_SLACK_S} s)"',
    "    found = [m for ln in lines if (m := _UPLOADS_LIST.match(ln.strip()))]",
    "    if len(found) != 1:",
    '        return False, "the list of ~/Uploads changes could not be read, so none is taken as yours"',
    "    ages = [int(a) for a in found[0][1].split()]",
    "    if min(ages) != newest:",
    '        return False, "the list of ~/Uploads changes disagrees with the newest change, so none is taken as yours"',
    "    inside = {a: _which_window(a, windows) for a in ages}",
    "    outside = [a for a in ages if inside[a] is None]",
    "    if len(windows) > 1 and outside:",
    '        return False, f"~/Uploads change(s) {\', \'.join(map(str, outside))} s ago are outside your upload windows"',  # noqa: E501 - the tool's line, whole
    "    if len(windows) > 1:",
    '        each = ", ".join(f"{a} s ago: window {inside[a]}" for a in ages)',
    '        return True, f"left out as yours: ~/Uploads change(s) {each}, each inside one of your upload windows"',
    "    for i, window in enumerate(windows, 1):",
    "        lo, hi = window[0] - UPLOADS_SLACK_S, window[1] + UPLOADS_SLACK_S",
    "        if lo <= age <= hi:",
    "            return i",
    "    if own is not None and len(own) > 1:",
    '        notes.append(f"your upload windows at the check: {windows_text(own)}")',
    "    elif own is not None:",
    '        notes.append(f"your upload window at the check: {_window_text(own[0])}")',
    '        return False, f"~/Uploads change(s) {\', \'.join(map(str, outside))} s ago are outside your upload window"',  # noqa: E501 - the tool's line, whole
    '    return True, f"left out as yours: ~/Uploads change(s) {\', \'.join(map(str, ages))} s ago, inside your upload window"',  # noqa: E501 - the tool's line, whole
    "        up = _UPLOADS_ACTIVE.match(m[1])",
    "        if up and own is not None:",
    "            mine, why = _own_uploads_rule(lines, int(up[1]), own)",
    '    if script_verdict == "idle" or left_out:',
    'SCRIPT_SELF = "\\nself=\'\'\\n"  # the one place a caller\'s nonce goes (issue 52), between the quotes',
    'SELF_TOKEN = re.compile(r"[A-Za-z0-9]{16,64}")  # the script checks the same form itself',
)
# The script's information lines, which decide nothing, in the tool or here; each is shown beside the verdict.
# The help-window panes it left out of ssh terminals (fpgas.online-mcp issue 36, PR 53): only the count of panes is
# passed on, never a tty.
_LEFT_OUT = re.compile(r"^left out of ssh terminals, the help window \(setup-pi\):((?: pts/\S+ \S+)+)$")
_LEFT_OUT_PANE = re.compile(r" pts/\S+ \S+")  # one pane: its terminal and its who host, as the script pairs them
_LEFT_OUT_START = "left out of ssh terminals"
# With a nonce (issue 52, PR 54): `left out as yours: ...` names our own client, terminal and pane, so it is said in
# fixed words, never a tty; `yours: nothing left out (<why>)` is passed on word for word, as every <why> the script
# prints is a fixed phrase or a count, so a refusal caused by the run's own leftover is told only in the script's words.
_YOURS_LEFT_OUT = re.compile(r"^left out as yours: tmux client /dev/pts/\d+ \(session [A-Za-z0-9_-]+\), "
                             r"ssh terminal pts/\d+, its pane pts/\d+$")
_YOURS_NOTHING = re.compile(r"^yours: nothing left out \(([^()]*(?:\([^()]*\)[^()]*)*)\)$")
LEFT_OUT_AS_OURS = "left out as ours: the run's web terminal"
_UNREAD_LEFT_OUT = "a left-out line this check does not read"


def _unknown_said(line: str) -> str:
    return next((say(m) for pattern, say in _UNKNOWN_SAID if (m := pattern.match(line))), _UNKNOWN_FALLBACK)


@dataclass(frozen=True)
class Verdict:
    state: str  # IDLE, IN_USE or UNKNOWN
    why: tuple[str, ...]  # what decided it, with nothing of a visitor's in it
    at: str  # when the check ended, UTC, to the second
    notes: tuple[str, ...] = ()  # information that decided nothing, said in this check's own words

    @property
    def idle(self) -> bool:
        return self.state == IDLE

    def said(self) -> str:
        shown = "unknown, so treated as in use" if self.state == UNKNOWN else self.state
        said = f"{shown} (checked {self.at})" + (f": {'; '.join(self.why)}" if self.why else "")
        return said + "".join(f" [{note}]" for note in self.notes)


def now_utc() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def new_nonce() -> str:
    """A fresh nonce for one check, of the form the script accepts."""
    return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(NONCE_LENGTH))


def remote_script(text: str | None = None, nonce: str | None = None) -> str:
    """The heredoc body of the vendored file, as the tool sends it (its `remote_script`), with the tool's window; with
    `nonce`, its one `self=''` line set to it, as the tool's `self_token` does. ValueError for a nonce of any other
    form: it goes into shell text. RuntimeError unless the window and the `self=''` line are each there exactly once."""
    text = SCRIPT_FILE.read_text() if text is None else text
    start = text.index("<<'EOF'\n") + len("<<'EOF'\n")
    body = text[start : text.rindex("\nEOF") + 1]
    if body.count(WINDOW) != 1:
        raise RuntimeError(f"{SCRIPT_FILE}: the script must set {WINDOW!r} exactly once")
    if body.splitlines().count(SELF_LINE.strip()) != 1:  # whole lines: two adjacent ones share a newline
        raise RuntimeError(f"{SCRIPT_FILE}: the script must hold the line {SELF_LINE.strip()!r} exactly once")
    if nonce is not None:
        if not isinstance(nonce, str) or not NONCE.fullmatch(nonce):
            raise ValueError("the nonce must be 16 to 64 ASCII letters and digits")
        padded = "\n" + body  # so that a `self=''` on the body's first line is found too, as the tool finds it
        if padded.count(SELF_LINE) != 1:
            raise RuntimeError(f"{SCRIPT_FILE}: the line {SELF_LINE.strip()!r} could not be found to set the nonce")
        body = padded.replace(SELF_LINE, f"\nself='{nonce}'\n")[1:]
    return body


Window = tuple[float, float]


@dataclass(frozen=True)
class OwnChanges:
    """The run's own changes to a board's ~/Uploads, one window per change, oldest first, on this process's
    time.monotonic(): each (start, end) from just before the change began (an upload's POST, a delete's `rm`) to once
    it was done (the site's answer, the prompt back). Made by `own_changes`, which refuses what the tool refuses."""

    windows: tuple[Window, ...]

    def at_script(self, sent: float, received: float) -> tuple[Window, ...]:
        """The windows as ages when the script read its clock, somewhere between `sent` and `received`: the tool's
        OwnUploads.at_script, with the ages taken on this clock. Oldest first, as the tool takes them."""
        return tuple((sent - end, received - start) for start, end in self.windows)


def own_changes(windows, run_started: float, now: float) -> OwnChanges:
    """OwnChanges after the tool's bounds (its own_uploads, fpgas.online-mcp issue 61): 1 to MAX_OWN_WINDOWS windows;
    each of finite numbers, ending after it starts and not in the future, at most MAX_OWN_WINDOW_S long and starting
    after the run began; oldest first and not overlapping; and together covering at most MAX_OWN_WINDOW_S, with
    2 * UPLOADS_SLACK_S counted for each window after the first. The last two are the tool's own lines, on the ages
    the windows have at `now`. ValueError otherwise."""
    if not 1 <= len(windows) <= MAX_OWN_WINDOWS:
        raise ValueError(f"the run states 1 to {MAX_OWN_WINDOWS} ~/Uploads windows, one per change, not {len(windows)}")
    for start, end in windows:
        for v in (start, end):
            if isinstance(v, bool) or not isinstance(v, int | float) or v != v or v in (float("inf"), float("-inf")):
                raise ValueError("the run's own ~/Uploads window must be finite numbers")
        if not start <= end <= now:
            raise ValueError("the run's own ~/Uploads window must end after it starts, and not in the future")
        if end - start > MAX_OWN_WINDOW_S:
            raise ValueError(f"the run's own ~/Uploads window is {end - start:.1f} s long, longer than the tool's "
                             f"{MAX_OWN_WINDOW_S} s")
        if start < run_started:
            raise ValueError("the run's own ~/Uploads window starts before the run began")
    out = tuple((now - end, now - start) for start, end in windows)  # (lo, hi): ages at `now`, as the tool has them
    for (older_lo, _), (_, newer_hi) in zip(out, out[1:], strict=False):
        if newer_hi > older_lo:
            raise ValueError("the run's own ~/Uploads windows must be oldest first and must not overlap")
    cover = sum(hi - lo for lo, hi in out) + 2 * UPLOADS_SLACK_S * (len(out) - 1)
    if len(out) > 1 and cover > MAX_OWN_WINDOW_S:
        raise ValueError(f"the run's own ~/Uploads windows together cover {cover:.1f} s, counting "
                         f"{2 * UPLOADS_SLACK_S} s for each window after the first: more than the tool's "
                         f"{MAX_OWN_WINDOW_S} s")
    return OwnChanges(tuple((float(start), float(end)) for start, end in windows))


def _window_text(window: tuple[float, float]) -> str:
    lo, hi = window
    return f"{max(0, int(lo))}-{int(hi + 0.999)} s ago (±{UPLOADS_SLACK_S} s)"


def windows_text(windows: tuple[Window, ...]) -> str:
    """The tool's: one window as _window_text gives it; several numbered from the oldest."""
    if len(windows) == 1:
        return _window_text(windows[0])
    return "; ".join(f"{i}: {_window_text(w)}" for i, w in enumerate(windows, 1))


def _own_uploads_rule(lines: list[str], newest: int, windows: tuple[Window, ...]) -> tuple[bool, str]:
    """The tool's: whether every ~/Uploads change the script lists is inside one of the windows, and what to say."""
    found = [m for ln in lines if (m := _UPLOADS_LIST.match(ln.strip()))]
    if len(found) != 1:
        return False, "the list of ~/Uploads changes could not be read, so none is taken as yours"
    ages = [int(a) for a in found[0][1].split()]
    if min(ages) != newest:
        return False, "the list of ~/Uploads changes disagrees with the newest change, so none is taken as yours"
    inside = {a: _which_window(a, windows) for a in ages}
    outside = [a for a in ages if inside[a] is None]
    if len(windows) > 1 and outside:
        return False, f"~/Uploads change(s) {', '.join(map(str, outside))} s ago are outside your upload windows"
    if len(windows) > 1:
        each = ", ".join(f"{a} s ago: window {inside[a]}" for a in ages)
        return True, f"left out as yours: ~/Uploads change(s) {each}, each inside one of your upload windows"
    if outside:
        return False, f"~/Uploads change(s) {', '.join(map(str, outside))} s ago are outside your upload window"
    return True, f"left out as yours: ~/Uploads change(s) {', '.join(map(str, ages))} s ago, inside your upload window"


def _which_window(age: int, windows: tuple[Window, ...]) -> int | None:
    """The tool's: the number (from 1, the oldest) of the first window, widened by UPLOADS_SLACK_S, that holds `age`."""
    for i, window in enumerate(windows, 1):
        lo, hi = window[0] - UPLOADS_SLACK_S, window[1] + UPLOADS_SLACK_S
        if lo <= age <= hi:
            return i
    return None


def _read(text: str, own: tuple[Window, ...] | None) -> tuple[list[str], str | None, list[str], list[str], bool]:
    """(lines, verdict, active, notes, left_out) by the tool's loop over the `active:` lines: an ~/Uploads change is
    the caller's own only by _own_uploads_rule; else it is activity, with the rule's why beside it."""
    lines = [line.rstrip("\r") for line in text.splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    verdict = _VERDICT.match(lines[-1].strip()) if lines else None
    active, notes, left_out = [], [], False
    if own is not None and len(own) > 1:
        notes.append(f"your upload windows at the check: {windows_text(own)}")
    elif own is not None:
        notes.append(f"your upload window at the check: {_window_text(own[0])}")
    for line in lines:
        m = _ACTIVE.match(line.strip())
        if not m:
            continue
        up = _UPLOADS_ACTIVE.match(m[1])
        if up and own is not None:
            mine, why = _own_uploads_rule(lines, int(up[1]), own)
            if mine:
                left_out = True
                notes.append(why)
            else:
                active += [_active_kind(m[1]), why]
        else:
            active.append(_active_kind(m[1]))
    return lines, (verdict[1] if verdict else None), active, notes, left_out


def _active_kind(line: str) -> str:
    return line if any(p.match(line) for p in _ACTIVE_KINDS) else "an activity line this check does not know"


def parse(text: str, own: tuple[Window, ...] | None = None) -> tuple[str, tuple[str, ...]]:
    """(state, why) from the script's output, by the tool's rules: in use if any `active:` line (but an ~/Uploads
    change the run stated as its own, `own` = OwnChanges.at_script); else unknown if the script said so or a line made
    it unknown; else idle when the script said idle, or when the run's own change was left out, as in the tool."""
    lines, verdict, active, _, left_out = _read(text, own)
    if verdict is None:
        return UNKNOWN, ("the in-use script printed no verdict line",)
    unknown = [_unknown_said(line) for line in lines if any(p.match(line) for p in _UNKNOWN_MARKERS)]
    if verdict.startswith("unknown"):
        return UNKNOWN, tuple(unknown) or ("the in-use script could not check everything",)
    if active:
        return IN_USE, tuple(active)
    if unknown:
        return UNKNOWN, tuple(unknown)
    if verdict == IDLE or left_out:
        return IDLE, ()
    return UNKNOWN, ("the in-use script gave an unreadable verdict",)


def notes(text: str, own: tuple[Window, ...] | None = None) -> tuple[str, ...]:
    """What the script said that decided nothing, in fixed words: the help-window panes it left out of ssh terminals,
    whether it left the run's own terminal out (and if not, the script's why, word for word), and, as the tool says
    them, the run's stated window and its own ~/Uploads changes left out.
    None when the output has no verdict line, as in the tool: the verdict is then unknown, and only that is said."""
    if parse(text)[1] == ("the in-use script printed no verdict line",):
        return ()
    found = list(_read(text, own)[3])
    for line in (line.rstrip("\r") for line in text.splitlines()):
        if line.startswith("left out as yours"):
            found.append(LEFT_OUT_AS_OURS if _YOURS_LEFT_OUT.match(line) else _UNREAD_LEFT_OUT)
            continue
        if line.startswith("yours: nothing left out"):
            m = _YOURS_NOTHING.match(line)
            found.append(f"yours: nothing left out ({m[1]})" if m else _UNREAD_LEFT_OUT)
            continue
        if not line.startswith(_LEFT_OUT_START):
            continue
        if m := _LEFT_OUT.match(line):
            n = len(_LEFT_OUT_PANE.findall(m[1]))
            found.append(f"left out of ssh terminals: setup-pi's help window, {n} pane{'s' if n != 1 else ''}")
        else:
            found.append(_UNREAD_LEFT_OUT)
    return tuple(found)


def page_command(page_html: str) -> str:
    """The one ssh command the board page prints, out of its HTML; ValueError if there is not exactly one."""
    text = html.unescape(re.sub(r"<[^>]+>", "\n", page_html))
    found = {line.strip() for line in text.splitlines() if _PRINTED_COMMAND.match(line.strip())}
    if len(found) != 1:
        raise ValueError(f"the board page prints {len(found)} ssh commands, not one")
    return found.pop()


def run_script(command: str, script: str, timeout: float = SCRIPT_TIMEOUT_S) -> str:
    """Run `script` on the board through the page's ssh command, as `sh -s` with no terminal; what it printed.

    The visitor's way in (e2e.sshclient): no keys, a known_hosts file of this run's own, the banner's password.
    Nothing is typed into a shell: the script goes to `sh -s` on its standard input, which ends with the script.
    """
    argv = printed_command_argv(command)
    with tempfile.TemporaryDirectory(dir=os.environ.get("RUNNER_TEMP")) as tmp:
        argv[1:1] = VISITOR_OPTIONS + ["-T", "-o", f"UserKnownHostsFile={Path(tmp) / 'known_hosts'}"]
        child = pexpect.spawn(argv[0], [*argv[1:], "sh", "-s"], encoding="utf-8", timeout=timeout, echo=False)
        try:
            transcript = ""
            which = child.expect([_HOST_KEY_QUESTION, _SSH_PASSWORD_PROMPT, pexpect.EOF, pexpect.TIMEOUT])
            transcript += child.before + (child.after if isinstance(child.after, str) else "")
            if which == 0:
                child.sendline("yes")
                which = child.expect([_SSH_PASSWORD_PROMPT, pexpect.EOF, pexpect.TIMEOUT]) + 1
                transcript += child.before + (child.after if isinstance(child.after, str) else "")
            if which != 1:
                raise RuntimeError("ssh did not ask for a password")
            password = password_from_banner(banner_from(transcript))
            if password is None:
                raise RuntimeError("the login banner holds no password")
            child.sendline(password)
            for line in script.splitlines():
                child.sendline(line)
            child.sendeof()
            child.expect(pexpect.EOF)
            return child.before
        finally:
            child.close(force=True)


def check(
    site_url: str,
    hostname: str,
    fetch: Callable[[str], str],
    run: Callable[[str, str], str] | None = None,
    clock: Callable[[], str] = now_utc,
    nonce: str | None = None,
    own: OwnChanges | None = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> Verdict:
    """The in-use verdict of the board at `hostname`: read its page, run the script over its ssh, judge the output.
    `nonce`: the one the caller typed on its own terminal's pane, so the script leaves that terminal out.
    `own`: the run's own ~/Uploads changes, one window per change (the tool's own_upload); nothing else is left out.

    Anything that goes wrong is a verdict of unknown, said by kind: never idle.
    """
    script = remote_script(nonce=nonce)  # a nonce of the wrong form raises here: a bug of the caller, not a verdict
    try:
        command = page_command(fetch(f"{site_url}/fpgas/{hostname}.html"))
    except Exception as exc:  # noqa: BLE001 - whatever stops the check is the reason it is unknown
        return Verdict(UNKNOWN, (f"the board page's ssh command could not be read ({type(exc).__name__})",), clock())
    run = run_script if run is None else run
    try:
        sent = monotonic()
        output = run(command, script)
        received = monotonic()
    except Exception as exc:  # noqa: BLE001
        return Verdict(UNKNOWN, (f"the in-use script could not be run over ssh ({type(exc).__name__})",), clock())
    window = own.at_script(sent, received) if own is not None else None
    state, why = parse(output, window)
    return Verdict(state, why, clock(), notes(output, window))
