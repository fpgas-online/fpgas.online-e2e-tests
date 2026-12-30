"""The web terminal the board page embeds, driven the way a person drives it.

The page embeds huashengdun/webssh in an iframe whose URL already carries the
credentials, so nothing here needs a password.

WebSSH bundles xterm.js 4.x with the default canvas renderer, so the terminal
text is NOT in the DOM and the xterm buffer API is locked inside a closure.
Output is therefore read three independent ways, and an assertion must hold in
all three:

  1. the WebSSH WebSocket frames -- exact, cheap, but transport rather than
     screen, so on its own only a claim about what is displayed;
  2. the clipboard, after selecting the terminal and copying, which is the
     gesture a person uses to grab terminal output;
  3. OCR of a screenshot, which is literally what is on the screen.

Whether the shell's line is free to type on, and which tmux window is this
login's, is read from the terminal's text instead (e2e.screen): the bytes the
WebSocket carried, played into a terminal emulator at the page's size, give
the rows and the cursor exactly. OCR misread tmux's status bar there ("bash™"
for "bash*"), which typed nothing and left windows behind on the boards.

Input is always real keystrokes.
"""

from __future__ import annotations

import difflib
import io
import re
import time
from typing import NamedTuple

from PIL import Image

from e2e import cursor, ocr
from e2e.quote import iframe_said, masked, quoted
from e2e.screen import ScreenMirror, TextScreen

# A shell prompt as it really appears: "06:25:33 pi@pi2:~/Demos/counter_test $ ".
# Deliberately NOT anchored to the end of the buffer. The board pages attach to
# a shared tmux session which redraws constantly, so the last thing in the
# buffer is almost always a redraw or a status line, never the prompt.
# The \r matters: lines arrive CRLF-terminated, so the trailing class has to
# absorb the carriage return before $ can match at the line end.
DEFAULT_PROMPT = r"[\w.-]+@[\w.-]+:[^\r\n]*?[$#][ \t\r]*$"
_WSSH_WS = "/wssh/ws"


def decode_wssh_frames(frames: list[bytes | str]) -> str:
    """Concatenate the terminal output WebSSH sends.

    The two directions are not symmetric. Client->server is JSON --
    `sock.send(JSON.stringify({'data': data}))` in WebSSH's main.js. But
    server->client is BINARY frames of raw terminal bytes, which its client
    hands straight to xterm via `read_file_as_text(msg.data, term_write,
    decoder)`. There is no JSON to unwrap on the way in.

    Decoding is lenient because a frame boundary can fall in the middle of a
    multi-byte character; losing one glyph beats raising mid-test.
    """
    return "".join(f.decode("utf-8", "replace") if isinstance(f, bytes) else f for f in frames)


class TerminalBusy(RuntimeError):
    """A visitor is using the shared terminal: their text is on the prompt line.

    Nothing was typed. The message is the reason a test is skipped with, so it
    says so in the words a person reads in the summary. `typed` is the text on
    the prompt row (ShellLine.typed), when the raiser read it.
    """

    def __init__(self, message: str, typed: str = ""):
        super().__init__(message)
        self.typed = typed


class TerminalLost(RuntimeError):
    """The shell's line is not free and it is not a visitor's: dead, broken or unrecognised.

    A failure, never a skip. The message quotes the screen.
    """


class TerminalNoSocket(TerminalLost):
    """The terminal is on the page, but no webssh socket (_WSSH_WS) was ever seen: a failure, and loud (#70).

    attach() counts a page's logins by its sockets on that path. With none seen, every count of 0 would read as
    "never connected" and every command's output would be missing; that must never be trusted in silence.
    """


class TerminalNotOwn(TerminalLost):
    """The login joined a tmux window it did not make (joined_window): nothing is typed into it. A failure (#74)."""


_PROMPT_LINE = re.compile(r"[\w.-]+@[\w.-]+:[^\r\n]*?[$#](?:[ \t]+(?P<typed>\S.*?))?[ \t]*$")

# Text under the prompt that is a closed session, an error or a system message.
# A visitor's running command can print any of it, so on a line with typed text
# it takes the verdict away from "busy": a skip would hide a broken board.
_BROKEN = re.compile(
    r"connection (?:to .+ )?(?:closed|lost|reset|refused|timed out)|stale file handle|input/output error"
    r"|broadcast message|^\[\s*\d+\.\d+\]|read-only file system|going down|kernel panic|segmentation fault"
    r"|no space left|authentication failed|permission denied|disconnected|\bfailed\b|\berror\b|\bkilled\b",
    re.IGNORECASE,
)


class ShellLine(NamedTuple):
    """What the screen says about the shell's current line.

    state:
      free     the cursor on a prompt row with nothing typed, nothing under it
      busy     text on the prompt line itself (a half-typed or running command),
               with at most unremarkable output under it: a visitor
      broken   text under the prompt that is a closed session, an error or a
               system message
      unknown  text under an empty prompt that is not recognised
      none     no prompt line is visible at all
    Only `busy` is a visitor. Everything else that is not `free` is a fault
    to fail on, quoting the screen: a skip hides a broken board.

    typed: for `busy`, the text on the prompt row itself, after the prompt, when
    that row is the cursor's own (a visitor typing); else empty.
    """

    state: str
    text: str
    typed: str = ""


# tmux's status bar as it really is, read as text (see e2e.screen), not OCR.
# setup-pi's tmux.conf keeps tmux's default status-left, "[#S] " cut to
# status-left-length, 10 columns; then the window list, "<index>:<name><flags>"
# ("*" the current window, "-" the last); then status-right, host and clock.
# A login's session is "default-<n>", so its status-left is cut inside the
# name and the window list follows at once: "[default-10:h- 1:bash*  ...
# pi-sw2-p46 06:53AM" is "[default-1" + "0:h- 1:bash*". (OCR read exactly that
# as "[detault-10:h- 1:bash*" in run 50051855975: the missing "] " was never a
# misread.) A short name ends in "] " inside the 10 columns: "[3] 0:bash*".
#
# The list is not always one space between windows: a window with no flag
# leaves two ("0:h  1:sleep#"). When the windows do not fit, tmux crops the
# list around the current window and marks it: "<" (which can stand against
# the cut tail of a window, "<p# 21:sleep#"), ">" ("10:sle>"), and the last
# window can run into status-right ("29:sleep*desktop 06:57AM"). Those are
# tmux next-3.8's bars with setup-pi's tmux.conf, read through the mirror.
# So the list is read as the "<index>:<name><flags>" words after status-left,
# up to the first word that is not one: status-right, setup-pi's host and
# clock. The clock looks like a window ("10:50PM"), so it is dropped first.
# A word against the "<" is cut, so it is not a window.
_STATUS_LEFT_COLUMNS = 10
_WINDOW_WORD = re.compile(r"(\d+):(\S+)")
_CLOCK = re.compile(r"\s\d{1,2}:\d{2}[AaPp][Mm]\s*$")  # status-right's "%I:%M%p"
_CURRENT_FLAGS = re.compile(r"\*[-#!~MZ]*$")  # "*" among the flags that end the word


def _status_windows(row: str) -> list[tuple[str, str]] | None:
    """The windows of a status bar row, (index, name and flags), or None when the row is not tmux's bar."""
    if not row.startswith("["):
        return None
    close = row.find("] ")
    rest = row[close + 2 :] if 0 < close < _STATUS_LEFT_COLUMNS else row[_STATUS_LEFT_COLUMNS:]
    if not re.match(r"\d+:\S|<", rest):
        return None
    words = _CLOCK.sub("", rest).split()
    if words and words[0].startswith("<"):
        words = words[1:]
    windows = []
    for word in words:
        match = _WINDOW_WORD.fullmatch(word)
        if match is None:
            break
        windows.append((match.group(1), match.group(2)))
    return windows or None


def text_status_row(screen: TextScreen) -> str | None:
    """tmux's status line, the bar or a message in its place: the row TextScreen.status_row names (the lowest
    row holding anything, painted as tmux paints it), with the cursor above it. None when there is none: no tmux."""
    row = screen.status_row if screen.status_row is not None else (len(screen.rows) - 1 if screen.status_line else None)
    if row is None or not screen.rows or row >= len(screen.rows) or screen.cursor[1] >= row:
        return None
    return screen.rows[row]


# The first words of the line setup-pi's login shows in the status bar's place for 15 s
# (onpi/tmux/zprofile, SHARED_SESSION_HINT). Its login runs, as one tmux command sequence,
# `new-session -t default ; new-window ; set-option -wF @login ... ; display-message HINT`. tmux runs
# no later command of a sequence once one fails (tmux(1), 3.3a and 3.5a), and display-message draws on
# the client that ran it: so the hint painted on this connection's status row means new-window made this
# login a window of its own, and that window is current (#74).
JOIN_HINT = "Shared session: everybody on this board sees this window"
# Signs that tmux started on a connection: the alternate screen it takes on a terminal like xterm, and the
# terminal version query tmux 3.3 and later sends at once. Its status row, bar or message, painted at any
# time is a third (tmux_seen). A connection with none of them has no tmux: its shell is the login itself.
TMUX_STARTED = ("\x1b[?1049h", "\x1b[>q")


def tmux_seen(text: str, screen: TextScreen) -> bool:
    """Has tmux started on this connection? Any sign of it counts: when unsure, the window is not the login's."""
    return any(sign in text for sign in TMUX_STARTED) or text_status_row(screen) is not None


NOT_OWN = (
    "the login joined a window that is not its own: the site's tmux does not give each login a window "
    "(tmux started, and setup-pi's join hint never came), so nothing was typed"
)


_CURSOR_MOVE = re.compile(r"\x1b7|\x1b\[\d*(?:;\d*)?H")


def hint_on_status_row(screen: TextScreen) -> bool:
    """Is setup-pi's join hint painted on tmux's status row (not merely text in a window)?"""
    row = text_status_row(screen)
    return row is not None and JOIN_HINT in row


def own_window(hint: bool, tmux: bool) -> str | None:
    """Why the login's current window is not its own, or None when it is; only positive evidence counts (#74).

    Its own: setup-pi's join hint was painted on this connection's status row, or tmux never started on it
    (no tmux: the shell is the login). Anything else under tmux, a bar, a message, a bar of another shape,
    no bar at all, is a window the login may have joined, where the shell may be another person's.
    """
    return None if hint or not tmux else NOT_OWN


def joined_window(text: str, rows: int, cols: int) -> str | None:
    """own_window for a whole recorded connection (`text`, all it received, on a rows x cols terminal)."""
    return own_window(*window_evidence(text, rows, cols))


def own_window_said(hint: bool) -> str:
    """The log's words for an own window (own_window said None): never anything of the status row but the hint."""
    if hint:
        return "its own window: setup-pi's join hint came on tmux's status row"
    return "its own shell: tmux never started on this connection"


def window_evidence(text: str, rows: int, cols: int) -> tuple[bool, bool]:
    """(hint, tmux) for a whole recorded connection: the join hint on its status row, and any sign of tmux.

    The screen is rebuilt piece by piece, so a hint that was on the status row for its 15 s counts after it
    has gone.
    """
    from e2e.screen import ScreenMirror

    mirror, hint, tmux = ScreenMirror(cols, rows), False, False
    # Looked at just before each cursor move: tmux paints the status row in one piece, then moves the cursor.
    cuts = [m.start() for m in _CURSOR_MOVE.finditer(text)] + [len(text)]
    for start, end in zip([0, *cuts[:-1]], cuts, strict=True):
        mirror.received(text[start:end])
        screen = mirror.text()
        hint = hint or hint_on_status_row(screen)
        tmux = tmux or tmux_seen(text, screen)
    return hint, tmux


def current_window(status_row: str) -> str | None:
    """The index of the window the status bar marks current ("1" in "0:h- 1:bash*").

    The window whose flags hold "*"; else, when the last window runs into
    status-right ("29:sleep*desktop"), the one window with a "*" in it. None
    for a status line that is a message, not the bar, and when it is not
    certain which window is current (a window named with a "*").
    """
    windows = _status_windows(status_row) or []
    for found in (
        [index for index, word in windows if _CURRENT_FLAGS.search(word)],
        [index for index, word in windows if "*" in word],
    ):
        if found:
            return found[0] if len(found) == 1 else None
    return None


def lists_window(status_row: str, index: str) -> bool:
    """Does the status bar still list window `index`? In a cropped list, only the windows in view."""
    return any(shown == index for shown, _word in _status_windows(status_row) or [])


# Every login's session is a member of one session group, "default" (fpgas.online-setup-pi 88eae1d
# onpi/tmux/zprofile:151, `exec tmux new-session -t default \; new-window`), and the members of a group share their
# windows: so the bar of any login lists the window of every login, earlier ones included, while that window exists.
# The group's first window is the help window, "h" (zprofile:99, `new-session -d -s default -n h`).
_HELP_WINDOW = re.compile(r"h[-*#!~MZ]*")


def only_the_help_window(status_row: str) -> bool:
    """Does the bar list the help window and nothing else, in a list that is not cropped?

    Then no window of any login is open, an earlier login's included (issue 94: after a Reset, the windows of the
    logins before it went with the old boot). A cropped list ("<", ">"), a window run into status-right or a row that
    is not the bar is never this.
    """
    windows = _status_windows(status_row)
    if windows is None or "<" in status_row or ">" in status_row:
        return False
    # A window with no name shows as "2:", which ends the list _status_windows reads: so no other "N:" may stand in
    # the row after status-left, clock aside.
    close = status_row.find("] ")
    rest = status_row[close + 2 :] if 0 < close < _STATUS_LEFT_COLUMNS else status_row[_STATUS_LEFT_COLUMNS:]
    if len(re.findall(r"(?<!\S)\d+:", _CLOCK.sub("", rest))) != 1:
        return False
    return len(windows) == 1 and windows[0][0] == "0" and _HELP_WINDOW.fullmatch(windows[0][1]) is not None


def window_closed(status_row: str, window: str) -> bool:
    """Does the bar show that this login's window `window` is gone?

    The row is the bar (it marks a current window: not setup-pi's hint in its
    place) and does not list `window`. A list too long is cropped, but tmux
    keeps the current window in view; so a window out of view is not the
    session's current one, and only this login's client is on its session,
    whose current window moves off ours only when ours closes. A new login
    given the same index at once reads as not closed: a false alarm, never a
    false all-clear.
    """
    return current_window(status_row) is not None and not lists_window(status_row, window)


def read_text_screen(screen: TextScreen) -> ShellLine:
    """Classify the shell's line from the terminal's exact text and cursor; see ShellLine.

    The text is exact, so nothing is forgiven: free means the cursor is on a
    prompt row, after the prompt, with nothing typed on that row and nothing
    under it but blank rows and tmux's status bar. Text before or after the
    cursor on the prompt row is a visitor's (busy). A prompt above the cursor
    with the command still on screen is a command running (busy); with no
    command, what is under it is unknown. A broken-looking row under the
    prompt is broken.
    """
    cx, cy = screen.cursor
    rows = list(screen.rows)
    if text_status_row(screen) is not None:
        rows = rows[: screen.status_row if screen.status_row is not None else -1]
    if cy >= len(rows):
        return ShellLine("none", "")
    under = [row.strip() for row in rows[cy + 1 :] if row.strip()]
    # The prompt row: the cursor's own, or the nearest above it (a long command wraps, a running one prints).
    for y in range(cy, -1, -1):
        match = _PROMPT_LINE.search(rows[y])
        if match is None:
            continue
        between = [row.strip() for row in rows[y + 1 : cy + 1] if row.strip()]
        typed = (match.group("typed") or "").strip()
        text = " ".join([typed, *between, *under]).strip()
        if any(_BROKEN.search(row) for row in [*between, *under]):
            return ShellLine("broken", text)
        if typed:
            # `typed` only when the prompt row is the cursor's own: a prompt-shaped line in a running command's
            # output above the cursor is no sign of what a visitor typed (#56).
            return ShellLine("busy", text, typed if y == cy else "")
        if y != cy or between or under or cx < len(rows[cy].rstrip()):
            return ShellLine("unknown", text)
        return ShellLine("free", "")
    return ShellLine("none", "")


def at_a_prompt(text: str, prompt: str = DEFAULT_PROMPT) -> bool:
    """Has the shell printed a prompt anywhere in this output?

    Read as the lines a person sees (ocr.as_lines): the prompt is wrapped in
    colour codes, and tmux repaints its status bar by moving the cursor to
    the bar's row and back, with no line feed. Stripping escapes alone ran
    that repaint onto the prompt's line ("... $ [default-10:h- 1:bash* ..."),
    so the prompt no longer ended its line and a command that had finished
    waited out its timeout (#71).
    """
    return re.search(prompt, ocr.as_lines(text), re.MULTILINE) is not None


# How alike the end of a line and the command must be for an OCR reading of the echo (difflib's ratio).
_ECHO_LIKENESS = 0.85
# How many rows an echo may take: a command longer than the terminal is wide wraps onto the next rows.
_ECHO_ROWS = 3
# A prompt whose "$" OCR read as a letter or a digit: "pi@pi7:~ S". Only in a prompt's shape, user@host:path.
_MISREAD_PROMPT_END = re.compile(r"[\w.-]+@[\w.-]+:\S*\s*[S§5]$")


def _typed_after(head: str) -> bool:
    """Is this what comes before a typed command: nothing, or a prompt (its "$" or "#", or OCR's misread of "$")?"""
    head = head.rstrip()
    return head == "" or head[-1] in "$#" or _MISREAD_PROMPT_END.search(head) is not None


def _echoes(line: str, command: str) -> bool:
    """Is this line the echo of the typed command? Exactly, or as OCR renders it.

    An echo is where the command was typed: the command ends the line, and before it there is a prompt (ending in
    "$" or "#") or nothing (the WebSocket stream begins with the keystrokes). An answer that repeats the command's
    words is not an echo: `ls -l /dev/gpiochip0` answers with a line that ends in `/dev/gpiochip0`, but after the
    listing, not after a prompt (#54). The old test, matching runs covering 75 % of the command anywhere in the line,
    took such answers for the echo and cut them away.
    """
    wanted = ocr.normalise(command)
    seen = ocr.normalise(line)
    if not wanted:
        return False

    if seen.endswith(wanted) and _typed_after(seen[: -len(wanted)]):
        return True
    # OCR drops or bends a character or two, so the end of the line may be a little shorter or longer than the
    # command: try each split near its length. Never for a command too short for likeness to mean anything.
    if len(wanted) < 4:
        return False
    for size in range(max(1, len(wanted) - 2), len(wanted) + 3):
        if size > len(seen):
            break
        tail, head = seen[-size:], seen[:-size]
        if _typed_after(head) and difflib.SequenceMatcher(None, tail, wanted).ratio() >= _ECHO_LIKENESS:
            return True
    return False


def _is_status_bar(line: str) -> bool:
    """Is this line tmux's bar? tmux repaints it into the WebSocket stream wherever it likes; it is never output."""
    return _status_windows(line.strip()) is not None


def _tmuxs_own_row(line: str) -> bool:
    """A line tmux paints, never output: its bar, or setup-pi's join hint in the bar's place (#59). The hint comes
    in the first 15 s of a login, before tmux has painted a bar on this connection, so it is known by its text."""
    return _is_status_bar(line) or JOIN_HINT in line


def _bar_width(text: str) -> int | None:
    """The terminal's width, from tmux's bar in the stream (it spans the whole width), or None when there is none."""
    widths = [len(line.rstrip("\r")) for line in ocr.as_lines(text).split("\n") if _is_status_bar(line)]
    return max(widths) if widths else None


def _wraps_to(rows: list[str], command: str) -> bool:
    """Do these rows hold the command typed after a prompt and wrapped: every row after the first exactly the rest?"""
    # Compared without whitespace: a row that wraps at a blank may be read without its trailing blanks.
    def squash(text: str) -> str:
        return re.sub(r"\s+", "", ocr.strip_ansi(text))

    wanted, rest, first = squash(command), squash("".join(rows[1:])), squash(rows[0])
    if not rest or not all(row.strip() for row in rows[1:]) or rest == wanted or not wanted.endswith(rest):
        return False
    begun = wanted[: -len(rest)]
    return first.endswith(begun) and _typed_after(first[: -len(begun)])


def strip_prompt_and_echo(text: str, command: str, prompt: str = DEFAULT_PROMPT) -> str:
    """What the command printed: after its echo, before the prompt that followed.

    Cut at the *last* line that echoes the command, not the first: the screen
    readings are the whole viewport, and it holds the prompts and echoes of
    every earlier command too. Left in, they let a needle pass on the screen
    side without the command having printed anything -- the hostname sits in
    every prompt, "up" sits in the echo of `uptime -p` -- and the three-way
    agreement collapses to the WebSocket alone.

    Rows that tmux places with the cursor are lines of their own (ocr.as_lines): stripped of escapes alone they
    glue to the row before, and a prompt or tmux's bar glued to the answer is read as part of it (#54). tmux's bar
    is dropped wherever it was repainted, and prompts and blank rows from the end.

    An echo that wraps is joined over at most _ECHO_ROWS rows, and only when the rows after the first are exactly
    the rest of the command: a likeness over a join would take `echo $?` and its answer `0` for an echo.
    """
    body = ocr.as_lines(text, _bar_width(text), apart=_tmuxs_own_row)
    lines = [line.rstrip("\r") for line in body.split("\n")]
    if command.strip():
        # A command longer than the terminal is wide wraps: its echo ends on a later row than the prompt it follows.
        echoed = [i for i, line in enumerate(lines) if _echoes(line, command)]
        echoed += [
            i + extra
            for i in range(len(lines))
            for extra in range(1, _ECHO_ROWS)
            if i + extra < len(lines) and _wraps_to(lines[i : i + extra + 1], command)
        ]
        if echoed:
            lines = lines[max(echoed) + 1 :]
    lines = [line for line in lines if not _tmuxs_own_row(line)]
    while lines and (not lines[-1].strip() or re.search(prompt, lines[-1], re.MULTILINE)):
        lines = lines[:-1]
    return "\n".join(lines).strip()


def without_last_row(text: str) -> str:
    """A screen reading without its last row that holds text (tmux's status line, when the screen has one)."""
    rows = text.rstrip().split("\n")
    return "\n".join(rows[:-1]).rstrip()


class TerminalOutput:
    """One command's output as read three ways."""

    def __init__(self, websocket: str, clipboard: str, ocr_text: str, raw: str = ""):
        self.websocket = websocket
        self.clipboard = clipboard
        self.ocr_text = ocr_text
        # Everything the WebSocket carried from the keystrokes on, escapes, echo and prompt included: nothing cut. A
        # check that must not miss a line (e2e.acorn's detach gate) reads this too, because the cutting above can drop
        # a line that a cursor movement glued to the prompt or to the echo. "" when not known.
        self.raw = raw

    @property
    def text(self) -> str:
        """The canonical reading. Exact, but only trustworthy once `shows` agrees."""
        return self.websocket

    def lines(self) -> list[str]:
        """The output as lines, for a check that wants a whole line and not a substring."""
        return [line.strip() for line in self.websocket.splitlines() if line.strip()]

    def shows(self, needle: str) -> tuple[bool, str]:
        """True when `needle` is visible in all three readings of the command's output.

        Every reading has already been cut down to what the command printed
        (see strip_prompt_and_echo), so a needle that merely sits in the
        prompt or the echo does not count. The websocket and clipboard must
        contain it after normalisation; OCR is allowed a misread character,
        so it passes if it contains the needle or if the whole OCR reading of
        the output resembles the websocket reading of it.
        """
        if not needle.strip():
            raise ValueError("needle must not be empty")
        wanted = ocr.normalise(needle)
        in_ws = wanted in ocr.normalise(self.websocket)
        in_clip = wanted in ocr.normalise(self.clipboard)
        in_ocr = wanted in ocr.normalise(self.ocr_text) or ocr.looks_like(self.ocr_text, self.websocket)
        missing = [
            name
            for name, present in (("websocket", in_ws), ("clipboard", in_clip), ("screen (ocr)", in_ocr))
            if not present
        ]
        detail = (
            f"{quoted(needle)} seen in all three readings"
            if not missing
            else f"{quoted(needle)} missing from: {', '.join(missing)}\n"
            f"  websocket: {quoted(self.websocket)}\n"
            f"  clipboard: {quoted(self.clipboard)}\n"
            f"  screen:    {quoted(self.ocr_text)}"
        )
        return (not missing), detail


# How a command's exit status is asked for and read (issue 98). A bare `echo $?` answers with one character, and
# TerminalOutput.shows allows OCR a misread only through ocr.looks_like, a likeness that a one-character answer
# cannot have: run 51589942593 read `0` in the websocket and the clipboard and `Q` on the screen, and stopped an
# Acorn load. So the answer is a word that says the outcome, long enough for OCR's likeness, and every reading must
# still show it. The status is kept in a variable first, as `$?` changes with the next command; the echo is split by
# quotes, as acorn.ABSENT's and LEAVE_COMMAND's are, so the command's own echo never carries either word.
EXIT_OK = "exit-status-ok"
EXIT_FAILED = "exit-status-failed-"  # and the status number
STATUS_COMMAND = (
    "e2e_status=$?; case $e2e_status in 0) echo exit-''status-ok;; *) echo exit-''status-failed-$e2e_status;; esac"
)
# A failure's number never starts with 0, so the parser alone never reads a failure word as 0.
_STATUS_LINE = re.compile(r"^[ \t]*(exit-status-(?:ok|failed-([1-9]\d*)))[ \t]*$", re.MULTILINE)


def read_exit_status(out: TerminalOutput) -> tuple[int | None, str]:
    """The status STATUS_COMMAND printed: 0 for EXIT_OK, N for EXIT_FAILED + N, or None, with what was seen.

    The websocket reading must hold exactly one such line, a whole line, and that same line must show in every
    reading (TerminalOutput.shows: exact in the websocket and the clipboard, OCR allowed its likeness). A bare
    number, two answers, or an answer missing from any reading is None.
    """
    found = _STATUS_LINE.findall(out.text)
    if len(found) != 1:
        return None, f"expected one {EXIT_OK!r} or {EXIT_FAILED}N line, found {len(found)} in {quoted(out.text)}"
    token, number = found[0]
    shown, detail = out.shows(token)
    if not shown:
        return None, detail
    return (0 if token == EXIT_OK else int(number)), detail


class Leaving(NamedTuple):
    """What leaving a terminal did: closed, whether this login's window is certainly gone, and what was seen.

    closed is also true when the login never had a window of its own (it joined one, #74): nothing of the
    test's is left, and nothing was typed into the window that is someone else's.

    visitor: set only when nothing was typed for one reason alone, a visitor's
    text on the prompt row (read as refuse_if_busy reads it: ShellLine "busy",
    and not a command this terminal typed itself), in a tmux window (a current
    window read off the bar), on the page's only login.
    That window is setup-pi's to close (its tmux-tidy, when the login's client
    has gone and only an idle shell is left), so the caller reports it instead
    of failing (#56). Empty for every other window left behind: an unreadable,
    unknown or broken line, no bar, a closed connection, an earlier login.
    """

    closed: bool
    said: str
    visitor: str = ""


class WindowLeftBehind(AssertionError):
    """A test's login is over and its window is still in the board's shared tmux session.

    A failure: a window nobody uses stays on a board visitors use, until the
    board restarts. The message says which window, and why it was not closed.
    """


class WebTerminal:
    """The wssh iframe on a board page."""

    # The terminal's newest WebSocket; None until the page has opened one.
    _socket = None
    # The screen of the newest connection, rebuilt from its bytes (e2e.screen); None until one opens.
    _mirror: ScreenMirror | None = None
    # How many connections the page has opened: every one is a login, with its own tmux window.
    _logins = 0
    _typed: tuple[str, ...] = ()  # every command this terminal typed, for telling a visitor's line from its own
    # The newest connection: when it opened, whether setup-pi's join hint was painted on its status row,
    # and whether tmux started on it (own_window, #74). None until the page opens a connection.
    _seen: dict | None = None
    # tmux and the hint come in a connection's first frames; wait this long after it opened before judging.
    JOIN_HINT_WAIT = 3.0
    # Once the terminal is on the page, its socket should already be open; wait this long for it before
    # calling its path moved (#70).
    SOCKET_WAIT = 10.0

    def __init__(self, page, frame_selector: str = "#wssh_if", prompt: str = DEFAULT_PROMPT):
        self.page = page
        self.frame_selector = frame_selector
        self.prompt = prompt
        self._frames: list[bytes | str] = []

    # -- lifecycle --

    def attach(self) -> None:
        """Start recording the terminal's WebSocket, and mirroring its screen. Call before navigating.

        Every connection is a new login with a new screen, so each gets a
        mirror of its own; the newest one is the terminal's.
        """

        def on_websocket(ws):
            if _WSSH_WS not in ws.url:
                return
            mirror = ScreenMirror()
            self._socket, self._mirror = ws, mirror
            self._logins += 1
            seen = self._seen = {"opened": time.monotonic(), "hint": False, "tmux": False, "tail": "", "hint_at": None}

            def received(payload):
                self._frames.append(payload)
                mirror.received(payload)
                if not (seen["hint"] and seen["tmux"]):
                    screen = mirror.text()
                    text = seen["tail"] + decode_wssh_frames([payload])
                    if not seen["hint"] and hint_on_status_row(screen):
                        seen["hint"], seen["hint_at"] = True, time.monotonic() - seen["opened"]
                    seen["tmux"] = seen["tmux"] or tmux_seen(text, screen)
                    seen["tail"] = text[-16:]  # a sign cut between two frames

            ws.on("framereceived", received)
            ws.on("framesent", mirror.sent)

        self.page.on("websocket", on_websocket)

    def _connection_closed(self) -> bool:
        """Is the terminal's connection gone? Then the screen is a leftover picture, and nobody is typing in it.

        No socket seen (None) is not "closed": the page has not opened its
        connection yet, or reset()/reconnect() forgot the old one and the new
        one is still coming. Then the screen alone decides, as before.
        """
        return self._socket is not None and self._socket.is_closed()

    def reset(self) -> None:
        """Forget buffered output and a closed connection -- e.g. after navigating away and back.

        The old connection closes when the page goes away; remembering it
        would call a healthy terminal dead until its new connection is seen.
        A connection that is still open is the page's new one, opened before
        this call, and is kept.
        """
        self._frames.clear()
        if self._connection_closed():
            self._socket = self._mirror = None

    def wait_for_prompt(self, timeout: float = 60.0) -> None:
        """Block until the shell's line is free: a prompt with the cursor after it and nothing typed.

        Read from the terminal's text (text_screen), which holds what the
        page shows exactly, also a prompt printed before a reset() emptied
        the byte buffer: the mirror keeps the whole screen of the connection.

        Deliberately no keystrokes. Asking an idle shell to print a fresh
        prompt by pressing Enter works, but this is a shared tmux session: if
        another person has a half-typed command on the line, that Enter runs
        it. Looking costs nothing and risks nothing.
        """
        deadline = time.monotonic() + timeout
        while True:
            screen = self.text_screen()
            line = read_text_screen(screen)
            closed = self._connection_closed()
            if line.state == "free" and not closed:
                return
            if time.monotonic() >= deadline:
                break
            self.page.wait_for_timeout(250)
        if self._logins == 0 and self._terminal_on_page():
            self.require_socket()  # on screen with no socket ever seen: its path moved, not a slow board (#70)
        if line.state == "busy" and not closed:
            raise TerminalBusy(self.busy_reason(line.text, screen.describe()))
        why = (
            "the terminal's connection is closed"
            if closed
            else f"the shell's line is {line.state} ({quoted(line.text)})"
        )
        raise TimeoutError(
            f"no free shell prompt within {timeout}s; {why}; the terminal shows {quoted(self._shows(screen))}"
        )

    def text_screen(self) -> TextScreen:
        """What the terminal shows, as text and cursor, rebuilt from the newest connection's bytes."""
        return self._mirror.text() if self._mirror is not None else TextScreen([], (0, 0))

    def _shows(self, screen: TextScreen) -> str:
        """What a person sees, for a message: the terminal's text, or what the iframe says when there is none.

        On a board whose login fails there is no terminal at all, and WebSSH
        puts "Authentication failed." in the iframe instead, which is the
        whole diagnosis.
        """
        if any(screen.rows):
            return masked(screen.describe())
        try:
            said = self.page.frame_locator(self.frame_selector).locator("body").inner_text(timeout=2000)
        except Exception as exc:  # noqa: BLE001 - nothing to read is itself the answer
            return f"nothing: no terminal bytes, and no iframe text ({exc.__class__.__name__})"
        return f"nothing; the iframe reads {iframe_said(said)}"

    def wait_until_usable(self, timeout: float = 300.0, settle: float = 5.0) -> None:
        """Keep reconnecting until the terminal both comes back and stays up.

        Reaching a prompt is not enough after a reboot. sshd accepts early in
        boot, before the login wrapper can attach to the shared tmux session,
        so WebSSH connects, draws a prompt, and then the channel closes --
        leaving its login form and "chan closed" on screen. A person tries
        again rather than concluding the board is broken.

        A trivial command is the proof: it round-trips only if the channel is
        still open, and it leaves nothing behind in a session other people
        share.
        """
        deadline = time.monotonic() + timeout
        last = "never tried"
        while True:
            remaining = deadline - time.monotonic()
            try:
                self.reconnect(timeout=max(10.0, min(120.0, remaining)))
                self.run("true", timeout=20.0)
                return
            except TerminalNotOwn:
                raise  # every reconnect is a new login onto the same window that is not its own (#74)
            except Exception as exc:  # noqa: BLE001 - a session that died while booting
                last = f"{type(exc).__name__}: {exc}"
            if time.monotonic() >= deadline:
                raise TimeoutError(f"the terminal never became usable within {timeout}s ({last})")
            self.page.wait_for_timeout(int(settle * 1000))

    # -- interaction --

    def reconnect(self, timeout: float = 300.0, attempt: float = 30.0) -> None:
        """Click the page's own 'Reconnect the terminal' button until the terminal comes back.

        One click is not enough after a power cycle. The Pi takes minutes to
        boot, and WebSSH falls back to its blank login form -- "Hostname Port
        Username Password ... Connect" -- whenever auto-connect fails, and
        then sits there. That form means "not yet", not "broken": on a healthy
        board the same click reconnects immediately. A person waits a little
        and clicks "Reconnect the terminal" again, which is what this does, until the
        terminal is really back or the deadline passes.
        """
        deadline = time.monotonic() + timeout
        last = ""
        while True:
            self._frames.clear()
            # Forget the old connection, its screen and what it showed of its window (#74) before the
            # click, which closes it and may open the new one before click() returns.
            self._socket = self._mirror = self._seen = None
            self.page.click("#wssh-connect")
            remaining = deadline - time.monotonic()
            try:
                self.wait_for_terminal(timeout=max(1.0, min(attempt, remaining)))
                break
            except TimeoutError as exc:
                last = str(exc)
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"the terminal never came back within {timeout}s of clicking 'Reconnect the terminal' ({last})"
                    ) from exc
                self.page.wait_for_timeout(5000)
        self.wait_for_prompt(timeout=max(10.0, deadline - time.monotonic()))

    def wait_for_terminal(self, timeout: float = 60.0) -> None:
        """Wait for the terminal surface itself to be on the page.

        Clicking "Reconnect the terminal" tears the iframe down and builds it again, so for
        a while there is no xterm to read: a person waits for the black
        rectangle to come back before typing into it. Without this the next
        command raced the rebuild and died inside the clipboard read, where
        the failure looked like a broken terminal rather than an early one.
        """
        try:
            self.page.frame_locator(self.frame_selector).locator(".xterm-screen").wait_for(
                state="visible", timeout=timeout * 1000
            )
        except Exception as exc:
            # Quote what the iframe is showing. WebSSH puts "Authentication
            # failed." on screen when it cannot log in, which is the whole
            # diagnosis and is otherwise thrown away.
            said = self.page.frame_locator(self.frame_selector).locator("body").inner_text(timeout=5000)
            raise TimeoutError(f"no terminal within {timeout}s; the iframe reads {iframe_said(said)}") from exc
        self.require_socket()

    def require_socket(self) -> None:
        """With the terminal on the page, raise TerminalNoSocket unless a socket on _WSSH_WS was seen (#70).

        Call once the terminal is visible. It waits up to SOCKET_WAIT for the first one.
        """
        deadline = time.monotonic() + self.SOCKET_WAIT
        while self._logins == 0:
            if time.monotonic() >= deadline:
                raise TerminalNoSocket(
                    f"the terminal is on screen but no {_WSSH_WS} socket was seen in {self.SOCKET_WAIT:.0f} s; "
                    f"has its path moved? No login can be counted and no output read, so nothing is trusted"
                )
            self.page.wait_for_timeout(250)

    def _terminal_on_page(self) -> bool:
        """Is the terminal's surface on the page now? Looks once, briefly; False when it cannot tell."""
        try:
            return self.page.frame_locator(self.frame_selector).locator(".xterm-screen").is_visible()
        except Exception:  # noqa: BLE001 - a page that cannot be read shows no terminal
            return False

    def _focus(self):
        frame = self.page.frame_locator(self.frame_selector)
        frame.locator(".xterm-screen").click()
        return frame

    @staticmethod
    def busy_reason(typed: str, screen: str) -> str:
        """The skip reason: names the visitor's text and quotes the screen it was judged from.

        The screen is quoted so that a board skipped as busy on every
        scheduled run, which would silence the suite, can be seen for what it is.
        """
        return (
            f"a visitor is using the terminal: {quoted(typed)} is on the shell's line, so nothing was typed; "
            f"the screen reads {quoted(ocr.normalise(screen), tail=300)}"
        )

    def refuse_if_busy(self) -> None:
        """Type nothing unless the shell's line is free: raise TerminalBusy or TerminalLost.

        The terminal may be a tmux window others can see and type in. Typing
        appends to whatever is on the line and Enter runs the lot, so a
        visitor's half-typed `sudo apt install x` would be executed with our
        text glued onto it.

        Read from the terminal's text (read_text_screen), which is exact: the
        cursor's place and every character on its row. Only text on the
        prompt row (or a command still running under it) is a visitor:
        TerminalBusy. Everything else that is not a free line, no prompt, a
        closed session, an error or system message under the prompt, or text
        not recognised, is TerminalLost, a failure quoting the screen. (A
        visitor who starts typing in the few milliseconds between this look
        and the keystrokes cannot be detected.)

        A closed connection is TerminalLost whatever the screen shows: text
        left on a dead terminal looks just like a visitor's.
        """
        screen = self.text_screen()
        line = read_text_screen(screen)
        if self._connection_closed():
            raise TerminalLost(
                "nothing was typed: the terminal's connection is closed; "
                f"the terminal still shows {quoted(self._shows(screen))}"
            )
        if line.state == "busy":
            raise TerminalBusy(self.busy_reason(line.text, screen.describe()), typed=line.typed)
        if line.state != "free":
            raise TerminalLost(
                f"nothing was typed: the shell's line is {line.state} ({quoted(line.text)}); "
                f"the terminal shows {quoted(self._shows(screen))}"
            )

    def joined_window(self) -> str | None:
        """Why this login's current window is not its own (own_window), or None. Types nothing.

        Only positive evidence counts: with no connection there is nothing that is the login's own. Until
        JOIN_HINT_WAIT after the connection opened, a missing hint may still be coming, so it waits.
        """
        seen = self._seen
        if seen is None:
            return "the page opened no terminal connection, so nothing was typed"
        while not seen["hint"] and time.monotonic() - seen["opened"] < self.JOIN_HINT_WAIT:
            self.page.wait_for_timeout(250)
        return own_window(seen["hint"], seen["tmux"])

    def own_window_evidence(self) -> str:
        """What showed that the window is this login's own, for the log; call after joined_window() said None."""
        seen = self._seen or {}
        at = seen.get("hint_at")
        when = f" {at:.1f} s after the connection opened" if seen.get("hint") and at is not None else ""
        return own_window_said(bool(seen.get("hint"))) + when

    def ensure_own_window(self) -> None:
        """Raise TerminalNotOwn, typing nothing, unless the current window is this login's own (#74)."""
        reason = self.joined_window()
        if reason is not None:
            raise TerminalNotOwn(reason)

    def run(self, command: str, timeout: float = 30.0, settle: float = 1.5) -> TerminalOutput:
        """Type a command, wait for the prompt, and read the output three ways.

        Raises TerminalBusy or TerminalLost, typing nothing, unless the
        shell's line is free (see refuse_if_busy). Raises TimeoutError if the prompt does not come back: a command that
        is still running is not a command whose output can be read, and
        typing the next one into it would feed a hung process.
        """
        self.wait_for_terminal()
        self.ensure_own_window()  # never a key into a window this login did not make (#74)
        self._focus()  # a click inside the terminal: types nothing, and the cursor then draws as it does for a person
        self.refuse_if_busy()  # immediately before the keystrokes
        mark = len(self._frames)
        self._typed = (*self._typed, command)
        self.page.keyboard.type(command)
        self.page.keyboard.press("Enter")

        deadline = time.monotonic() + timeout
        last_len, quiet_since, returned = -1, None, False
        while time.monotonic() < deadline:
            raw = decode_wssh_frames(self._frames[mark:])
            if len(raw) != last_len:
                last_len, quiet_since = len(raw), None
            elif at_a_prompt(raw, self.prompt):
                quiet_since = quiet_since or time.monotonic()
                if time.monotonic() - quiet_since >= settle:
                    returned = True
                    break
            self.page.wait_for_timeout(250)

        raw = decode_wssh_frames(self._frames[mark:])
        if not returned:
            raise TimeoutError(
                f"`{command}` did not return to a prompt within {timeout}s; "
                f"it printed {quoted(ocr.normalise(raw), tail=400)}"
            )
        # The two screen readings are the whole viewport. Under tmux its last
        # row is the status line, under the prompt that ends the output, so the
        # prompt would not be cut and the bar would be read as output too (run
        # 50147217551: OCR's "pi-swi-p2" then no longer looked like "pi-sw1-p2").
        # The text says whether there is one, so it is dropped by its place.
        under_tmux = text_status_row(self.text_screen()) is not None
        clipboard, seen = self._copy_visible(), self._ocr_visible()
        if under_tmux:
            clipboard, seen = without_last_row(clipboard), without_last_row(seen)
        return TerminalOutput(
            websocket=strip_prompt_and_echo(raw, command, self.prompt),
            clipboard=strip_prompt_and_echo(clipboard, command, self.prompt),
            ocr_text=strip_prompt_and_echo(seen, command, self.prompt),
            raw=raw,
        )

    # Typed when a test is done with the terminal, so that this login's tmux
    # window closes instead of staying in the board's shared session for the
    # next visitor to find (fpgas.online-setup-pi gives every login a window of
    # its own, and window 0 is the help window). It ends only a shell that is
    # certainly this login's: one not in tmux at all, or one whose tmux window
    # is not window 0, has a single pane running this very shell, is the
    # current window of no other session, and has no other client looking at
    # it (logins that all attach to one session share its current window: the
    # session count alone would call a shared shell ours). Any other shell prints LEAVE_KEPT
    # and stays: a shell someone else may be using is never ended. The marker
    # is split by quotes so that the echo of the command does not contain it.
    LEAVE_COMMAND = (
        'if [ -z "$TMUX" ]; then exit; fi; '
        "case \"$(tmux display -p '#{window_index} #{window_active_sessions} #{window_active_clients} "
        "#{window_panes} #{pane_pid}')\" in "
        '"0 "*) ;; *" 1 1 1 $$") exit ;; esac; echo e2e-kept-' "''its-shell"
    )
    LEAVE_KEPT = "e2e-kept-its-shell"

    def leave(self, wait: float = 10.0, bar_wait: float = 20.0) -> Leaving:
        """End this login's shell so that its tmux window closes (see LEAVE_COMMAND), and check that it did.

        The window is the one tmux's bar marks current, read before typing;
        it is closed when the bar no longer lists it (tmux then shows the
        login another window of its session, normally the help window), or
        when the connection ends (no tmux: the shell was the login). Nothing
        is typed on a line that is not free, exactly like `run`. Never
        raises: it runs as a test ends; the caller fails the test on a window
        left behind (Leaving.closed False).
        """
        try:
            self.wait_for_terminal(timeout=15)
        except TerminalNoSocket as exc:
            # Not "never connected": the terminal is there, and its logins cannot be counted (#70).
            return Leaving(False, f"cannot tell whether it made a window: {exc}")
        except Exception as exc:  # noqa: BLE001 - a page that is gone cannot be typed into
            if self._logins == 0:
                # The page opens its WebSocket (attach() counts them) once webssh's ssh login has
                # succeeded. None at all: this page never had a terminal to log in through. In the
                # case seen (#65, a board that is down: "Unable to connect to ...:22") ssh never
                # connected, so no shell started and no window was opened to leave behind.
                return Leaving(
                    True,
                    f"never connected (the page opened no terminal connection), so it made no login "
                    f"and no window: {exc}",
                )
            return Leaving(False, f"there is no terminal to type into, so its window stays: {exc}")
        earlier = (
            f" (this page made {self._logins} logins; a window of an earlier one cannot be reached from here)"
            if self._logins > 1
            else ""
        )
        if self._connection_closed():
            return Leaving(False, f"its connection had already closed, so its window stays{earlier}")
        joined = self.joined_window()
        if joined is not None:
            # No window of this login's to close, and the shell is not ours to end: type nothing (#74). The
            # test has already failed for it (the board is not usable; run() refuses), not for a window left.
            return Leaving(True, f"has no window of its own to close: {joined}{earlier}")
        # setup-pi shows a hint in the bar's place for 15 s after a login joins: wait for the bar itself.
        deadline = time.monotonic() + bar_wait
        while True:
            bar = text_status_row(self.text_screen())
            if bar is None or current_window(bar) is not None or time.monotonic() >= deadline:
                break
            self.page.wait_for_timeout(250)
        window = current_window(bar) if bar is not None else None
        if bar is not None and window is None:
            return Leaving(False, f"typed nothing: tmux's status line shows no current window ({quoted(bar.strip())})")
        which = f"window {window}" if window is not None else "its shell (no tmux)"
        try:
            self._focus()
            self.refuse_if_busy()
        except TerminalBusy as exc:
            # A visitor only under tmux: without it nobody else can type into this login's shell, and no tidy runs.
            mine = earlier or window is None or self._typed_by_us(exc.typed)
            visitor = "" if mine else exc.typed.strip()
            return Leaving(False, f"typed nothing, so {which} stays: {exc}{earlier}", visitor)
        except TerminalLost as exc:
            return Leaving(False, f"typed nothing, so {which} stays: {exc}{earlier}")
        except Exception as exc:  # noqa: BLE001 - a page that is gone cannot be typed into
            return Leaving(False, f"could not look at the terminal, so {which} stays: {quoted(exc)}{earlier}")
        mark = len(self._frames)
        self.page.keyboard.type(self.LEAVE_COMMAND)
        self.page.keyboard.press("Enter")
        deadline = time.monotonic() + wait
        while True:
            out = ocr.strip_ansi(decode_wssh_frames(self._frames[mark:]))
            if re.search(rf"^{self.LEAVE_KEPT}\s*$", out, re.MULTILINE):
                return Leaving(
                    False,
                    f"kept {which}: the guard found it is not this login's own "
                    f"(window 0, current in another session, another client on it, or several panes){earlier}",
                )
            if self._connection_closed():
                return Leaving(not earlier, f"exited {which}; the connection closed{earlier}")
            if window is not None:
                now = text_status_row(self.text_screen())
                if now is not None and window_closed(now, window):
                    if earlier and only_the_help_window(now):
                        # The bar lists every login's window (only_the_help_window): none of an earlier one is open.
                        return Leaving(
                            True,
                            f"closed {which}; tmux's bar now reads {quoted(now.strip())} (this page made "
                            f"{self._logins} logins, and the bar lists the help window alone, so no earlier login's "
                            f"window is left)",
                        )
                    return Leaving(not earlier, f"closed {which}; tmux's bar now reads {quoted(now.strip())}{earlier}")
            if time.monotonic() >= deadline:
                break
            self.page.wait_for_timeout(250)
        return Leaving(
            False,
            f"typed the guarded exit, but after {wait:.0f} s {which} is still there; "
            f"the terminal shows {quoted(self.text_screen().describe())}{earlier}",
        )

    def _typed_by_us(self, typed: str) -> bool:
        """Whether the prompt row's text could be a command this terminal typed (our own still running, or
        wrapped): then it is not a sign of a visitor. Empty text is never a visitor's."""
        text = typed.strip()
        return not text or any(c.startswith(text) or text.startswith(c) for c in self._typed)

    def exit_status(self) -> tuple[int | None, str]:
        """Ask the shell what the last command returned, and read its answer in every reading (read_exit_status).

        None when no status could be read, with the detail saying what was seen instead.
        """
        return read_exit_status(self.run(STATUS_COMMAND))

    # -- the two screen-side readings --

    def _retrying(self, read, wait: float = 60.0):
        """Read the terminal surface, once more if it was mid-rebuild.

        WebSSH does not rebuild the iframe once and settle: after "Reconnect the terminal"
        the xterm appears, the prompt arrives, and the surface can still be
        torn down and built again underneath. A person waits for it to come
        back and looks again rather than declaring the terminal broken.
        `wait` bounds how long to wait for it to come back.
        """
        try:
            return read()
        except Exception:  # noqa: BLE001 - a rebuild in progress, not a dead terminal
            self.wait_for_terminal(timeout=wait)
            return read()


    def _copy_visible(self, timeout: float = 10.0) -> str:
        """Select the terminal viewport and copy, the way a person grabs output."""
        frame = self.page.frame_locator(self.frame_selector)
        box = self._retrying(lambda: frame.locator(".xterm-screen").bounding_box(timeout=timeout * 1000))
        if box is None:
            return ""
        self.page.mouse.move(box["x"] + 2, box["y"] + 2)
        self.page.mouse.down()
        self.page.mouse.move(box["x"] + box["width"] - 2, box["y"] + box["height"] - 2, steps=8)
        self.page.mouse.up()
        self.page.keyboard.press("Control+Insert")
        return self.page.evaluate("navigator.clipboard.readText()")

    def _ocr_visible(self, timeout: float = 5.0, retry_wait: float = 60.0) -> str:
        shot = self._retrying(
            lambda: self.page.frame_locator(self.frame_selector)
            .locator(".xterm-screen")
            .screenshot(timeout=timeout * 1000),
            wait=retry_wait,
        )
        # The cursor is blanked out first: tesseract reads xterm's block as "[]".
        picture, _cursors = cursor.blank_cursors(Image.open(io.BytesIO(shot)))
        return ocr.read_text(picture, psm=6)
