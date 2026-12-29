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
import tempfile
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
SOURCE_COMMIT = "28b460a8ae700e8ce9c19a07908d22a1c95fbb54"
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
# An information line of the script (fpgas.online-mcp issue 36, PR 53; the other two come only with a nonce, which
# this check never gives): the ssh terminals it left out because tmux
# lists them as setup-pi's help window. It decides nothing, in the tool or here; it is shown beside the verdict so a
# run's summary says whether the pane was left out on that Pi. Only the count of panes is passed on: never a tty.
_LEFT_OUT = re.compile(r"^left out of ssh terminals, the help window \(setup-pi\):((?: pts/\S+ \S+)+)$")
_LEFT_OUT_PANE = re.compile(r" pts/\S+ \S+")  # one pane: its terminal and its who host, as the script pairs them
_LEFT_OUT_START = "left out of ssh terminals"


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


def remote_script(text: str | None = None) -> str:
    """The heredoc body of the vendored file, as the tool sends it (its `remote_script`), with the tool's window."""
    text = SCRIPT_FILE.read_text() if text is None else text
    start = text.index("<<'EOF'\n") + len("<<'EOF'\n")
    body = text[start : text.rindex("\nEOF") + 1]
    if body.count(WINDOW) != 1:
        raise RuntimeError(f"{SCRIPT_FILE}: the script must set {WINDOW!r} exactly once")
    return body


def _active_kind(line: str) -> str:
    return line if any(p.match(line) for p in _ACTIVE_KINDS) else "an activity line this check does not know"


def parse(text: str) -> tuple[str, tuple[str, ...]]:
    """(state, why) from the script's output, by the tool's rules: in use if any `active:` line; else unknown if the
    script said so or a line made it unknown; else idle only when the script said idle."""
    lines = [line.rstrip("\r") for line in text.splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    verdict = _VERDICT.match(lines[-1].strip()) if lines else None
    if verdict is None:
        return UNKNOWN, ("the in-use script printed no verdict line",)
    active = [_active_kind(m[1]) for line in lines if (m := _ACTIVE.match(line.strip()))]
    unknown = [_unknown_said(line) for line in lines if any(p.match(line) for p in _UNKNOWN_MARKERS)]
    if verdict[1].startswith("unknown"):
        return UNKNOWN, tuple(unknown) or ("the in-use script could not check everything",)
    if active:
        return IN_USE, tuple(active)
    if unknown:
        return UNKNOWN, tuple(unknown)
    if verdict[1] == IDLE:
        return IDLE, ()
    return UNKNOWN, ("the in-use script gave an unreadable verdict",)


def notes(text: str) -> tuple[str, ...]:
    """What the script said that decided nothing, in fixed words: the help-window panes it left out of ssh terminals."""
    found = []
    for line in (line.rstrip("\r") for line in text.splitlines()):
        if not line.startswith(_LEFT_OUT_START):
            continue
        if m := _LEFT_OUT.match(line):
            n = len(_LEFT_OUT_PANE.findall(m[1]))
            found.append(f"left out of ssh terminals: setup-pi's help window, {n} pane{'s' if n != 1 else ''}")
        else:
            found.append("a left-out line this check does not read")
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
) -> Verdict:
    """The in-use verdict of the board at `hostname`: read its page, run the script over its ssh, judge the output.

    Anything that goes wrong is a verdict of unknown, said by kind: never idle.
    """
    try:
        command = page_command(fetch(f"{site_url}/fpgas/{hostname}.html"))
    except Exception as exc:  # noqa: BLE001 - whatever stops the check is the reason it is unknown
        return Verdict(UNKNOWN, (f"the board page's ssh command could not be read ({type(exc).__name__})",), clock())
    run = run_script if run is None else run
    try:
        output = run(command, remote_script())
    except Exception as exc:  # noqa: BLE001
        return Verdict(UNKNOWN, (f"the in-use script could not be run over ssh ({type(exc).__name__})",), clock())
    state, why = parse(output)
    return Verdict(state, why, clock(), notes(output))
