"""Following the page's "use your own ssh client" instructions, literally.

The board page prints `ssh -p 23722 pi@welland.fpgas.online` in a
click-to-copy block. A person pastes that into a terminal, answers the
first-connection host-key question, reads the password out of the login
banner, types it, and gets a shell. This module does exactly that with the
real OpenSSH client in a pseudo-terminal, and reads what it prints the way a
person reads it. Nothing here reconstructs the connection from the prose
around the command: if the printed command is wrong, this fails.
"""

from __future__ import annotations

import dataclasses
import os
import re
import shlex
import time
from pathlib import Path

import pexpect

from e2e import ocr
from e2e.quote import quoted
from e2e.screen import ScreenMirror, TextScreen
from e2e.sshbanner import password_from_banner
from e2e.terminal import (
    DEFAULT_PROMPT,
    TMUX_STARTED,
    Leaving,
    TerminalBusy,
    TerminalLost,
    TerminalNotOwn,
    WebTerminal,
    WindowLeftBehind,
    current_window,
    joined_window,
    own_window_said,
    read_text_screen,
    strip_prompt_and_echo,
    text_status_row,
    window_closed,
    window_evidence,
)

# The pty the login runs in, (rows, columns): the screen is rebuilt at this size.
PTY_SIZE = (40, 120)
# The terminal type the login's ssh sends, as a visitor's ordinary terminal does (#122). Without one (the runner
# sets no TERM) setup-pi cannot draw tmux on the terminal and gives the login a plain bash, so the test never met
# the shared session the page describes. With it, the login gets its own window in that session, which a visitor
# may share: it types only there, known by setup-pi's join hint, and closes it when it leaves.
VISITOR_TERM = "xterm-256color"
# A terminal type the Pi has no description of (#122, proposal 4): kitty's own. The Pi root's terminfo is
# ncurses-base, ncurses-bin and ncurses-term 6.4-4; its file list has usr/share/terminfo/k/kitty but no xterm-kitty
# under usr/share/terminfo, usr/lib/terminfo or etc/terminfo, and no home holds a .terminfo (the nfsroot-manifest
# artifact of fpgas.online-infra's CI build of main badea2d, run 52072975259, 27 Dec 2026). setup-pi's .zprofile
# names kitty among the terminals the Pi does not know.
UNKNOWN_TERM = "xterm-kitty"
# What setup-pi prints then, before it gives the login a plain bash instead of tmux: fpgas.online-setup-pi
# onpi/tmux/zprofile, `echo "This machine does not know the terminal '$TERM', so you are not in the shared tmux
# session." >&2`, then `exec bash -l`.
UNKNOWN_TERMINAL_SAID = "This machine does not know the terminal '{term}', so you are not in the shared tmux session."
# What the login logs of what the Pi printed after the password, before tmux took the screen (#122): setup-pi's
# own lines, so a reader sees why the login got tmux or a plain shell. Bounded; a line that names an address is left
# out ("Last login: ... from", setup-pi's SSH_CONNECTION=, any IPv4 or IPv6 address): the runner's or the Pi's.
FIRST_LINES = 10
FIRST_LINE_CHARS = 160
_ADDRESS = re.compile(
    # IPv6: five or more groups, or "::"; a clock such as 03:29:00 (three groups) is not an address.
    r"Last login:|SSH_CONNECTION=|\b\d{1,3}(?:\.\d{1,3}){3}\b"
    r"|\b(?:[0-9a-fA-F]{1,4}:){4,7}[0-9a-fA-F]{1,4}\b|[0-9a-fA-F]*::[0-9a-fA-F]+"
)
# Which setup-pi the board runs, read in the same login (#122): the package that holds the login's tmux setup.
SETUP_PI_VERSION = "dpkg-query -W -f='${Version}\\n' fpgas-online-setup-pi"

_HOST_KEY_QUESTION = r"\(yes/no(?:/\[fingerprint\])?\)\?"
_PASSWORD_PROMPT = r"[Pp]assword:"
# What the ssh client itself prints when it wants the password: "pi@host's password:", or
# "(pi@host) Password:" when the server asks by keyboard-interactive. Waiting for the bare
# word would stop at a banner line such as "password: <the password>", before the real prompt, and the
# banner would be cut short there.
_SSH_PASSWORD_PROMPT = r"(?:\S+@[\w.-]+'s|\(\S+@[\w.-]+\))\s+" + _PASSWORD_PROMPT
# What the page's block must look like for this to be the page's command and
# not ours: the ssh client, a port, and user@host. Anything else is refused.
_PRINTED_COMMAND = re.compile(r"^ssh(?:\s+-[46])?\s+-p\s*\d+\s+[\w.][\w.-]*@[\w.-]+$")


# The page addresses a visitor who has no key on the board. The machine running
# this may well have one -- the fleet's own maintainers do -- and OpenSSH would
# use it silently, logging in with no password prompt and proving nothing about
# the instructions. So: no keys, no agent, the password the banner gives.
VISITOR_OPTIONS = ["-o", "PubkeyAuthentication=no", "-o", "IdentityAgent=none"]


class SshFailed(RuntimeError):
    """The login did not reach a shell. The message quotes what ssh printed."""


class SshUnreachable(SshFailed):
    """The ssh port could not be reached at all: refused, timed out, no route, or silence with nothing received.

    Not name-resolution failures, not a refused password, and nothing that
    happened after the server sent any output: those mean the port was reached.
    """


class SshNoBannerPassword(SshFailed):
    """The port answered and asked for a password, but the banner it showed holds no password.

    Only that: the server was reached and reached its password prompt. Not a
    refused password, not a closed connection, not a missing shell prompt.
    """


# ssh's own wording when the TCP connection to the port fails.
_UNREACHABLE = re.compile(
    r"connect to host \S+ port \d+: "
    r"(?:Connection refused|Connection timed out|Operation timed out|No route to host|Network is unreachable)"
)


@dataclasses.dataclass(frozen=True)
class SshLogin:
    command: str
    banner: str
    password: str
    outputs: dict[str, str]
    transcript: str
    left: Leaving = Leaving(False, "not left yet")  # what leaving the shell did (see leave_shell)
    first_lines: tuple[str, ...] = ()  # what the Pi printed after the password, before tmux (see first_lines)


def screen_of(transcript: str) -> TextScreen:
    """What the login's terminal shows: the whole transcript played into a terminal of the pty's size."""
    mirror = ScreenMirror(cols=PTY_SIZE[1], rows=PTY_SIZE[0])
    mirror.received(transcript)
    return mirror.text()


def said_unknown_terminal(transcript: str, term: str) -> bool:
    """Whether the login printed setup-pi's line for a terminal the Pi does not know, naming `term`."""
    words = " ".join(ocr.strip_ansi(transcript).replace("\r", " ").split())
    return UNKNOWN_TERMINAL_SAID.format(term=term) in words


def first_lines(text: str) -> tuple[str, ...]:
    """What the Pi printed after the password and before tmux took the screen, as lines (#122).

    `text` is what the login received after the password. It is cut at the first sign that tmux started
    (TMUX_STARTED), stripped of escapes and blank lines, and bounded (FIRST_LINES of FIRST_LINE_CHARS).
    A line that names an address is left out (_ADDRESS): "Last login:" and setup-pi's SSH_CONNECTION= name the
    runner's, and the Pi's own may follow.
    """
    cut = min((at for at in (text.find(sign) for sign in TMUX_STARTED) if at >= 0), default=len(text))
    plain = re.sub(r"\x1b[78]|[\x00-\x08\x0b-\x1f\x7f]", "", ocr.strip_ansi(text[:cut]).replace("\r", "\n"))
    lines = [line.strip() for line in plain.splitlines()]
    kept = [line for line in lines if line and not _ADDRESS.search(line)]
    return tuple(line[:FIRST_LINE_CHARS] for line in kept[:FIRST_LINES])


def leave_shell(child, transcript: str, timeout: float = 10.0, bar_wait: float = 20.0) -> Leaving:
    """End this login's shell so that its window in the shared tmux session closes, and check that it did.

    The same guarded command as the web terminal's (WebTerminal.LEAVE_COMMAND),
    and the same check (WebTerminal.leave): the window tmux's bar marks
    current is gone from the bar, or the connection ended. Sent only when the
    shell's line reads free. Never raises; Leaving.closed says whether the
    window is certainly gone.
    """
    try:
        joined = joined_window(transcript, *PTY_SIZE)
        if joined is not None:
            # No window of this login's to close, and the shell is not ours to end (#74).
            return Leaving(True, f"has no window of its own to close: {joined}")
        bar = text_status_row(screen_of(transcript))
        deadline = time.monotonic() + bar_wait
        while bar is not None and current_window(bar) is None and time.monotonic() < deadline:
            # setup-pi's hint stands in the bar's place for 15 s after a login joins.
            transcript += _read_until(child, lambda _text: False, 1.0)
            bar = text_status_row(screen_of(transcript))
        window = current_window(bar) if bar is not None else None
        if bar is not None and window is None:
            return Leaving(False, f"sent nothing: tmux's status line shows no current window ({quoted(bar.strip())})")
        which = f"window {window}" if window is not None else "its shell (no tmux)"
        screen = screen_of(transcript)
        line = read_text_screen(screen)
        if line.state != "free":
            return Leaving(
                False, f"sent nothing, so {which} stays: the shell's line is {line.state} ({quoted(screen.describe())})"
            )
        mark = len(transcript)
        child.sendline(WebTerminal.LEAVE_COMMAND)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                transcript += child.read_nonblocking(size=4096, timeout=0.5)
            except pexpect.TIMEOUT:
                pass
            except pexpect.EOF:
                return Leaving(True, f"exited {which}; the connection closed")
            if re.search(rf"^{WebTerminal.LEAVE_KEPT}\s*$", ocr.strip_ansi(transcript[mark:]), re.MULTILINE):
                return Leaving(False, f"kept {which}: the guard found it is not this login's own")
            if window is not None:
                now = text_status_row(screen_of(transcript))
                if now is not None and window_closed(now, window):
                    return Leaving(True, f"closed {which}; tmux's bar now reads {quoted(now.strip())}")
        if not child.isalive():
            return Leaving(True, f"exited {which}; the connection closed")
        return Leaving(
            False,
            f"sent the guarded exit, but after {timeout:.0f} s {which} is still there; "
            f"the terminal shows {quoted(screen_of(transcript).describe())}",
        )
    except Exception as exc:  # noqa: BLE001 - reported to the caller, which fails on it
        return Leaving(False, f"could not leave the shell: {quoted(exc)}")


def printed_command_argv(command: str) -> list[str]:
    """The argv for the command exactly as the page prints it."""
    command = command.strip()
    if not _PRINTED_COMMAND.match(command):
        raise ValueError(f"not an ssh command a page would print: {quoted(command)}")
    return shlex.split(command)


def banner_from(printed: str) -> str:
    """The login banner, out of everything ssh printed before asking for a password.

    That output also holds the host-key question and our "yes", the client's
    "Permanently added" note, and the password prompt itself. None of those
    is the banner, which is what the *server* said.
    """
    text = re.sub(
        r"The authenticity of host.*?" + _HOST_KEY_QUESTION + r"\s*(?:yes)?", "", printed, flags=re.DOTALL
    )
    text = re.sub(r"Warning: Permanently added[^\n]*\n?", "", text)
    text = re.sub(_SSH_PASSWORD_PROMPT + r".*$", "", text, flags=re.DOTALL)
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def refuse_if_line_busy(screen: TextScreen) -> None:
    """Send nothing unless the shell's line is free: TerminalBusy for a visitor, TerminalLost for a fault.

    The ssh login may attach to a tmux session others share, so `sendline`
    could append to someone's half-typed command and press Enter on it. The
    login's screen, rebuilt as text (screen_of), shows the line exactly. No
    visible prompt line is left to the caller, which has already looked for a
    prompt.
    """
    line = read_text_screen(screen)
    if line.state == "busy":
        raise TerminalBusy(WebTerminal.busy_reason(line.text, screen.describe()))
    if line.state in ("broken", "unknown"):
        raise TerminalLost(
            f"nothing was sent: the shell's line is {line.state} ({quoted(line.text)}); "
            f"the login shows {quoted(screen.describe())}"
        )


def _read_until(child, done, timeout: float, quiet: float = 1.0) -> str:
    """Read from the pty until `done(text)` holds and the output has settled; `text` is what was read, as sent.

    tmux repaints its status line constantly, so "no more output" never quite
    arrives; settling on the *predicate* holding across a quiet interval is
    what a person does when they see the prompt sit still.
    """
    deadline = time.monotonic() + timeout
    text = ""
    satisfied_since = None
    while time.monotonic() < deadline:
        try:
            text += child.read_nonblocking(size=4096, timeout=0.5)
        except pexpect.TIMEOUT:
            pass
        except pexpect.EOF:
            break
        if done(text):
            satisfied_since = satisfied_since or time.monotonic()
            if time.monotonic() - satisfied_since >= quiet:
                return text
        else:
            satisfied_since = None
    return text


def _after(child) -> str:
    return child.after if isinstance(child.after, str) else ""


def log_in_with_the_printed_command(
    command: str,
    commands: list[str],
    known_hosts: Path,
    timeout: float = 30.0,
    prompt: str = DEFAULT_PROMPT,
    term: str = VISITOR_TERM,
) -> SshLogin:
    """Run the page's ssh command, log in with the banner's password, run `commands`.

    Three things are added to the printed command, all to make this machine
    look like a visitor's: VISITOR_OPTIONS (no keys), `known_hosts` as a
    file for this run, so every run meets the host for the first time and
    has to answer the "continue connecting?" question, as a new user does,
    and VISITOR_TERM, the terminal type an ordinary terminal sends (#122), unless `term` names another.
    """
    argv = printed_command_argv(command)
    argv[1:1] = VISITOR_OPTIONS + ["-o", f"UserKnownHostsFile={known_hosts}"]
    known_hosts.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "TERM": term}
    child = pexpect.spawn(argv[0], argv[1:], encoding="utf-8", timeout=timeout, dimensions=PTY_SIZE, env=env)
    transcript = ""
    try:
        # A person first sees either the host-key question or the banner and
        # then the password prompt.
        which = child.expect([_HOST_KEY_QUESTION, _SSH_PASSWORD_PROMPT, pexpect.EOF, pexpect.TIMEOUT])
        transcript += child.before + _after(child)
        if which == 0:
            child.sendline("yes")
            which = child.expect([_SSH_PASSWORD_PROMPT, pexpect.EOF, pexpect.TIMEOUT]) + 1
            transcript += child.before + _after(child)
        printed = ocr.normalise(transcript)
        if which == 3:
            if not printed:
                raise SshUnreachable(f"{quoted(command)} printed nothing at all within {timeout}s")
            raise SshFailed(f"{quoted(command)} printed nothing more within {timeout}s; so far: {quoted(printed)}")
        if which == 2:
            if _UNREACHABLE.search(printed):
                raise SshUnreachable(f"{quoted(command)} could not reach the port; it printed {quoted(printed)}")
            raise SshFailed(f"{quoted(command)} exited before asking for a password; it printed {quoted(printed)}")

        banner = banner_from(transcript)
        password = password_from_banner(banner)
        if password is None:
            raise SshNoBannerPassword(f"the login banner does not contain a password; it read {quoted(banner)}")
        child.sendline(password)

        # Until a prompt line is on the screen, free or not: the screen, not the
        # byte stream, because tmux paints its bar around and after the prompt.
        so_far = transcript
        text = _read_until(child, lambda t: read_text_screen(screen_of(so_far + t)).state != "none", timeout)
        transcript += text
        printed_first = first_lines(text)
        print(f"[e2e] the Pi printed first: {quoted(' | '.join(printed_first))}")
        # Before anything is sent to the shell: a window this login did not make is someone else's (#74).
        # The hint comes with the login's first frames, and the read above settled for a second after them.
        joined = joined_window(transcript, *PTY_SIZE)
        if joined is not None:
            raise TerminalNotOwn(f"over ssh, {joined}")
        print(f"[e2e] the ssh login is in {own_window_said(window_evidence(transcript, *PTY_SIZE)[0])}")
        # A prompt line with someone's text after it is a visitor, told apart from "no shell" first.
        refuse_if_line_busy(screen_of(transcript))
        if read_text_screen(screen_of(transcript)).state != "free":
            raise SshFailed(
                "no shell prompt after typing the banner's password; "
                f"the login shows {quoted(screen_of(transcript).describe())}"
            )

        outputs: dict[str, str] = {}
        for cmd in commands:
            child.sendline(cmd)
            so_far = transcript
            text = _read_until(
                child,
                lambda t, c=cmd: c in ocr.strip_ansi(t) and read_text_screen(screen_of(so_far + t)).state == "free",
                timeout,
            )
            transcript += text
            # The raw text: strip_prompt_and_echo finds the echo itself and keeps the rows tmux places with the
            # cursor apart, so a repainted bar is not glued to the answer (#54). Stripping escapes first glued it.
            outputs[cmd] = strip_prompt_and_echo(text, cmd, prompt)
        # Our own commands are back at a prompt, so the line is ours and free.
        left = leave_shell(child, transcript)
        print(f"[e2e] the ssh login {left.said}")
        login = SshLogin(
            command=command, banner=banner, password=password, outputs=outputs, transcript=transcript, left=left,
            first_lines=printed_first,
        )
    finally:
        # Then hang up. A bare `exit` could end a shell others use (a single
        # shared tmux window); leave_shell's guarded one ends only this
        # login's own, so its window does not stay behind.
        child.close(force=True)
    if not login.left.closed:
        raise WindowLeftBehind(f"the ssh login left its window behind on the board: {login.left.said}")
    return login
