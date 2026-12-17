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


# xterm draws the cursor as a filled block, which tesseract reads as "[]" (or
# a stray bracket) sitting immediately after the prompt. Captured from ps1
# pi7 on 2026-09-13: "07:38:03 pi@pi7:~ $ []". Left in place it defeats any
# end-of-line anchor, so the suite reports a terminal it can plainly see as
# dead.
_CURSOR = re.compile(r"[\[\]|_]+[ \t]*$", re.MULTILINE)


def without_cursor(text: str) -> str:
    """Drop the rendered cursor from the end of each line of OCR'd screen text."""
    return _CURSOR.sub("", text)


_PROMPT_THEN_TEXT = re.compile(r"[\w.-]+@[\w.-]+:[^\r\n]*?[$#][ \t]+(?P<typed>\S[^\r\n]*)$")


def describe_busy_shell(screen: str) -> str:
    """Why there is no prompt, when the last prompt on screen has text after it.

    In a shared tmux session that is what another person's half-typed
    command looks like, or a command still running. Either way the terminal
    is not free, and a person who sees "$ sudo apt install pipx" sitting
    there knows exactly why. The error should say so instead of dumping
    escape codes.
    """
    lines = [line for line in without_cursor(ocr.strip_ansi(screen)).splitlines() if line.strip()]
    if not lines:
        return ""
    match = _PROMPT_THEN_TEXT.search(lines[-1].strip())
    if match is None:
        return ""
    return f"the last prompt has a command after it that has not returned: {match.group('typed')!r}; "


class TerminalBusy(RuntimeError):
    """A visitor is using the shared terminal: their text is on the prompt line.

    Nothing was typed. The message is the reason a test is skipped with, so it
    says so in the words a person reads in the summary.
    """


class TerminalLost(RuntimeError):
    """The shell's line is not free and it is not a visitor's: dead, broken or unrecognised.

    A failure, never a skip. The message quotes the screen.
    """


_PROMPT_LINE = re.compile(r"[\w.-]+@[\w.-]+:[^\r\n]*?[$#](?:[ \t]+(?P<typed>\S.*?))?[ \t]*$")
# The one form the cursor takes after a prompt as OCR reads it: xterm's filled
# block comes out as "[]" (captured from ps1 pi7 on 2026-09-13, "$ []"). It is
# the only thing allowed after the prompt on a line counted as free. A lone
# "|", "_", "[" or "l" is just as likely a visitor's first keystroke, and
# a command typed over theirs is worse than a skipped test.
CURSOR_TOKEN = "[]"
# How many times to look for a cursor that blinks before deciding there is none.
CURSOR_LOOKS = 4

# tmux's status line is the last row of the screen. What it looks like comes
# from fpgas.online-setup-pi (onpi/tmux/tmux.conf): "[<session number>] ", a
# window list with one window per login ("0:h- 1:bash*"), then status-right
# `#(hostname -s) #(date +"%I:%M%p")`: "pi-sw2-p46 10:50PM". A row is a status
# row only if it has that whole shape, session, at least one `<digit>:<name>`
# window, host, clock at the end; a bare clock at the end of a line proves
# nothing (a closed-connection or kernel message can end in one). OCR drops
# or mangles the brackets and flags, and reads digits as lookalikes (O for 0,
# l I | for 1, S for 5, B for 8, Z for 2), all tolerated here.
_DIGIT = r"[\dOoIl|SsBZz]"
_CLOCK = rf"{_DIGIT}{{1,2}}\s*[:.;]\s*{_DIGIT}{{2}}\s*(?:[APap][MmNn])?[\s|\]_]*"
# The session is matched by its place, not its spelling: a bracketed name at
# the start of the row, whatever OCR made of its letters. tmux names it after
# the session (a number, or "default-<number>" for a login's grouped session
# on tmux 3.x, as on every Pi since deploy 52 on 17 Dec 2026), and OCR has
# read "default" as "detault" (run 50051855975); the next misread will be
# another letter. What makes the row a status line is the whole shape after
# it: the window list, host and clock, on the last row. A row with a
# bracketed word and no window list is not one, and "[exited]" (what tmux
# prints when it ends) never is. A renamed session ("[main]") is: setup-pi
# tells people to rename a session to keep it. A window name
# has a letter in it ("h", "bash"): "0:30" is a time, not a window.
# Inside the name a "|" is OCR's l or 1. OCR also drops the opening bracket:
# a name with only its closing bracket is still a session. With no bracket at
# all the session must be a number with
# a real digit in it, because a word made only of lookalike letters ("Boss",
# "Isis") is not a number.
_SESSION = (
    r"(?:[\[(|](?!exited\b)[^\s\[\]()|][^\s\[\]()]{0,23}[\])|]?"
    r"|(?!exited\b)[^\s\[\]()|][^\s\[\]()]{0,23}[\])]"
    rf"|(?=[\dOoIl|SsBZz]{{0,3}}\d){_DIGIT}{{1,4}}[\])|]?)"
)
_WINDOW = r"[\dOoIl|]\s*:\s*(?=[\w.-]*[A-Za-z])[\w.-]+[*#!~MZ-]?"
_STATUS_ROW = re.compile(rf"^{_SESSION}\s*(?:{_WINDOW}\s*)+\s[\w.-]+\s+{_CLOCK}$")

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
      free     nothing after the last prompt, or exactly the cursor token
      busy     text on the prompt line itself (a half-typed or running command),
               with at most unremarkable output under it: a visitor
      broken   text under the prompt that is a closed session, an error or a
               system message
      unknown  text under an empty prompt that is not recognised
      none     no prompt line is visible at all
    Only `busy` is a visitor. Everything else that is not `free` is a fault
    to fail on, quoting the screen: a skip hides a broken board.
    """

    state: str
    text: str


def _is_status_row(line: str) -> bool:
    """The whole tmux shape, and never a line that reads as a fault: a broken line is not discarded
    whatever its shape."""
    return _BROKEN.search(line) is None and _PROMPT_LINE.search(line) is None and _STATUS_ROW.match(line) is not None


def read_shell_line(screen: str) -> ShellLine:
    """Classify the screen: is the shell's line free, a visitor's, or a fault? See ShellLine."""
    lines = [line.strip() for line in ocr.strip_ansi(screen).splitlines() if line.strip()]
    if lines and _is_status_row(lines[-1]):
        lines.pop()
    below: list[str] = []
    for line in reversed(lines):
        match = _PROMPT_LINE.search(line)
        if match is None:
            below.append(line)
            continue
        below.reverse()
        typed = match.group("typed") or ""
        if typed == CURSOR_TOKEN:
            typed = ""
        text = " ".join([typed, *below]).strip()
        if any(_BROKEN.search(under) for under in below):
            return ShellLine("broken", text)
        if typed:
            return ShellLine("busy", text)
        return ShellLine("unknown" if below else "free", text)
    return ShellLine("none", "")


def at_a_prompt(text: str, prompt: str = DEFAULT_PROMPT) -> bool:
    """Has the shell printed a prompt anywhere in this output?

    Strips ANSI first: the prompt is wrapped in colour codes and followed by
    more escapes, so matching the raw bytes finds nothing.
    """
    return re.search(prompt, ocr.strip_ansi(text), re.MULTILINE) is not None


def _echoes(line: str, command: str) -> bool:
    """Does this line carry the typed command? Exactly, or as OCR renders it."""
    wanted = ocr.normalise(command)
    seen = ocr.normalise(line)
    if wanted in seen:
        return True
    # OCR drops or bends a character or two. The runs it got right, taken
    # in order and ignoring single stray characters, have to cover most of
    # the command -- not a word that happens to recur, and never a command
    # too short for the question to mean anything.
    if len(wanted) < 4:
        return False
    blocks = difflib.SequenceMatcher(None, seen, wanted).get_matching_blocks()
    return sum(b.size for b in blocks if b.size >= 2) >= 0.75 * len(wanted)


def strip_prompt_and_echo(text: str, command: str, prompt: str = DEFAULT_PROMPT) -> str:
    """What the command printed: after its echo, before the prompt that followed.

    Cut at the *last* line that echoes the command, not the first: the screen
    readings are the whole viewport, and it holds the prompts and echoes of
    every earlier command too. Left in, they let a needle pass on the screen
    side without the command having printed anything -- the hostname sits in
    every prompt, "up" sits in the echo of `uptime -p` -- and the three-way
    agreement collapses to the WebSocket alone.
    """
    body = ocr.strip_ansi(text)
    lines = [line.rstrip("\r") for line in body.split("\n")]
    if command.strip():
        echoed = [i for i, line in enumerate(lines) if _echoes(line, command)]
        if echoed:
            lines = lines[echoed[-1] + 1 :]
    while lines and re.search(prompt, lines[-1], re.MULTILINE):
        lines = lines[:-1]
    return "\n".join(lines).strip()


class TerminalOutput:
    """One command's output as read three ways."""

    def __init__(self, websocket: str, clipboard: str, ocr_text: str):
        self.websocket = websocket
        self.clipboard = clipboard
        self.ocr_text = ocr_text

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
            f"{needle!r} seen in all three readings"
            if not missing
            else f"{needle!r} missing from: {', '.join(missing)}\n"
            f"  websocket: {self.websocket!r}\n"
            f"  clipboard: {self.clipboard!r}\n"
            f"  screen:    {self.ocr_text!r}"
        )
        return (not missing), detail


class WebTerminal:
    """The wssh iframe on a board page."""

    # Whether the last screen read found the cursor in the picture (and so
    # blanked it before OCR); None until a screen has been read.
    _cursor_seen: bool | None = None
    # Whether the last screen read had ink in the cell just left of a cursor it found.
    _glyph_against_cursor: bool = False
    # The terminal's newest WebSocket; None until the page has opened one.
    _socket = None

    def __init__(self, page, frame_selector: str = "#wssh_if", prompt: str = DEFAULT_PROMPT):
        self.page = page
        self.frame_selector = frame_selector
        self.prompt = prompt
        self._frames: list[bytes | str] = []
        self._last_screen = ""

    # -- lifecycle --

    def attach(self) -> None:
        """Start recording the terminal's WebSocket. Call before navigating."""

        def on_websocket(ws):
            if _WSSH_WS in ws.url:
                self._socket = ws
                ws.on("framereceived", lambda payload: self._frames.append(payload))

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
            self._socket = None

    def wait_for_prompt(self, timeout: float = 60.0, look_every: float = 3.0) -> None:
        """Block until a prompt is on screen.

        Two ways of telling, because neither is sufficient alone. The
        WebSocket is cheap and exact but is transport, not screen. The screen
        is what a person judges by -- and it is the only one that can see a
        prompt printed before this buffer started, which is the case after a
        reset() or after navigating back to the page, when the only new bytes
        are tmux repainting its status bar.

        Deliberately no keystrokes. Asking an idle shell to print a fresh
        prompt by pressing Enter works, but this is a shared tmux session: if
        another person has a half-typed command on the line, that Enter runs
        it. Looking costs nothing and risks nothing.
        """
        deadline = time.monotonic() + timeout
        next_look = time.monotonic()
        while time.monotonic() < deadline:
            # The bytes say when to look; the screen says whether it is there.
            # Returning on the bytes alone would call a terminal usable that
            # a person cannot see a prompt on.
            if at_a_prompt(decode_wssh_frames(self._frames), self.prompt) or time.monotonic() >= next_look:
                if self._screen_shows_prompt():
                    return
                next_look = time.monotonic() + look_every
            self.page.wait_for_timeout(500)
        line = read_shell_line(self._last_screen)
        closed = self._connection_closed()
        if line.state == "busy" and self._cursor_seen is not False and not closed:
            raise TerminalBusy(self.busy_reason(line.text, self._last_screen))
        why = "the terminal's connection is closed; " if closed else describe_busy_shell(self._last_screen)
        raise TimeoutError(
            f"no shell prompt within {timeout}s; {why}"
            f"the screen reads {ocr.normalise(self._last_screen)[-600:]!r} "
            f"and the socket sent {ocr.normalise(decode_wssh_frames(self._frames))[-600:]!r}"
        )

    def _screen_shows_prompt(self) -> bool:
        """Is there a prompt on the terminal as rendered? What a person checks.

        A glance, so it must not wait long for a terminal surface that is not
        there: on a board whose login fails there is no xterm at all, and a
        60s wait per look turned a 45s timeout into 91s. What the iframe
        shows instead -- "Authentication failed." -- is kept as the screen
        reading, because that is what the person sees.
        """
        try:
            self._last_screen = self._ocr_visible(timeout=1.0, retry_wait=1.0)
        except Exception as exc:  # noqa: BLE001 - nothing to screenshot yet is a reason to keep waiting
            self._last_screen = f"(no terminal surface: {exc})"
            return False
        return at_a_prompt(without_cursor(self._last_screen), self.prompt)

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
            except Exception as exc:  # noqa: BLE001 - a session that died while booting
                last = f"{type(exc).__name__}: {exc}"
            if time.monotonic() >= deadline:
                raise TimeoutError(f"the terminal never became usable within {timeout}s ({last})")
            self.page.wait_for_timeout(int(settle * 1000))

    # -- interaction --

    def reconnect(self, timeout: float = 300.0, attempt: float = 30.0) -> None:
        """Click the page's own 'reset ssh' button until the terminal comes back.

        One click is not enough after a power cycle. The Pi takes minutes to
        boot, and WebSSH falls back to its blank login form -- "Hostname Port
        Username Password ... Connect" -- whenever auto-connect fails, and
        then sits there. That form means "not yet", not "broken": on a healthy
        board the same click reconnects immediately. A person waits a little
        and clicks reset ssh again, which is what this does, until the
        terminal is really back or the deadline passes.
        """
        deadline = time.monotonic() + timeout
        last = ""
        while True:
            self._frames.clear()
            self._last_screen = ""
            # Forget the old connection before the click, which closes it and
            # may open the new one before click() returns.
            self._socket = None
            self.page.click("#wssh-connect")
            remaining = deadline - time.monotonic()
            try:
                self.wait_for_terminal(timeout=max(1.0, min(attempt, remaining)))
                break
            except TimeoutError as exc:
                last = str(exc)
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"the terminal never came back within {timeout}s of clicking 'reset ssh' ({last})"
                    ) from exc
                self.page.wait_for_timeout(5000)
        self.wait_for_prompt(timeout=max(10.0, deadline - time.monotonic()))

    def wait_for_terminal(self, timeout: float = 60.0) -> None:
        """Wait for the terminal surface itself to be on the page.

        Clicking "reset ssh" tears the iframe down and builds it again, so for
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
            raise TimeoutError(f"no terminal within {timeout}s; the iframe reads {said.strip()[:200]!r}") from exc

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
            f"a visitor is using the terminal: {typed!r} is on the shell's line, so nothing was typed; "
            f"the screen reads {ocr.normalise(screen)[-300:]!r}"
        )

    def refuse_if_busy(self) -> None:
        """Type nothing unless the shell's line is free: raise TerminalBusy or TerminalLost.

        The terminal may be a tmux session shared with other visitors. Typing
        appends to whatever is on the line and Enter runs the lot, so a
        visitor's half-typed `sudo apt install x` would be executed with our
        text glued onto it. Looking at the screen costs nothing.

        Only text on the prompt line itself (see read_shell_line) is a
        visitor: TerminalBusy. Everything else that is not a free line, no
        prompt, a closed session, an error or system message under the
        prompt, or text not recognised, is TerminalLost, a failure quoting
        the screen. (A visitor who starts typing in the few milliseconds
        between this look and the keystrokes cannot be detected.)

        A closed connection is TerminalLost whatever the screen shows: text
        left on a dead terminal looks just like a visitor's.
        """
        # The cursor is blanked out of the picture before OCR (see e2e.cursor),
        # so text after the prompt is glyphs. xterm blinks it, though, and a
        # shot taken in the off phase shows none: look again a few times for
        # one. With no cursor found in any look, what follows the prompt is
        # glyph ink (a painted-out cursor leaves none): a visitor typing right
        # up against the cursor merges with it, so no separate block is found.
        # That is a visitor only if every look read the same text on the last
        # prompt row with nothing under it that reads as a fault; text that
        # changes from look to look is not trusted either way.
        looks = []
        for look in range(CURSOR_LOOKS):
            screen = self._ocr_visible()
            line = read_shell_line(screen)
            looks.append((line.state, line.text))
            if self._cursor_seen is not False or look == CURSOR_LOOKS - 1:
                break
            self.page.wait_for_timeout(400)
        if self._connection_closed():
            raise TerminalLost(
                f"nothing was typed: the terminal's connection is closed; "
                f"the screen still reads {ocr.normalise(screen)[-300:]!r}"
            )
        if line.state == "busy" and self._cursor_seen is False and len(set(looks)) != 1:
            raise TerminalLost(
                f"nothing was typed: {line.text!r} follows the prompt, no cursor was found in {CURSOR_LOOKS} "
                f"looks and the reading changed between them ({looks!r}), so it cannot be told from a misread; "
                f"the screen reads {ocr.normalise(screen)[-300:]!r}"
            )
        if line.state == "busy":
            raise TerminalBusy(self.busy_reason(line.text, screen))
        if line.state == "free" and self._glyph_against_cursor:
            # OCR dropped a lone typed character (an "l", a "1") against the cursor; the picture has it.
            raise TerminalBusy(self.busy_reason("a character OCR could not read, against the cursor", screen))
        if line.state != "free":
            raise TerminalLost(
                f"nothing was typed: the shell's line is {line.state} ({line.text!r}); "
                f"the screen reads {ocr.normalise(screen)[-300:]!r}"
            )

    def run(self, command: str, timeout: float = 30.0, settle: float = 1.5) -> TerminalOutput:
        """Type a command, wait for the prompt, and read the output three ways.

        Raises TerminalBusy or TerminalLost, typing nothing, unless the
        shell's line is free (see refuse_if_busy). Raises TimeoutError if the prompt does not come back: a command that
        is still running is not a command whose output can be read, and
        typing the next one into it would feed a hung process.
        """
        self.wait_for_terminal()
        self._focus()  # a click inside the terminal: types nothing, and the cursor then draws as it does for a person
        self.refuse_if_busy()  # immediately before the keystrokes
        mark = len(self._frames)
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
                f"`{command}` did not return to a prompt within {timeout}s; it printed {ocr.normalise(raw)[-400:]!r}"
            )
        return TerminalOutput(
            websocket=strip_prompt_and_echo(raw, command, self.prompt),
            clipboard=strip_prompt_and_echo(self._copy_visible(), command, self.prompt),
            ocr_text=strip_prompt_and_echo(self._ocr_visible(), command, self.prompt),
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

    def leave(self, wait: float = 5.0) -> str:
        """End this login's shell so that its tmux window closes (see LEAVE_COMMAND).

        Types nothing on a line that is not free, exactly like `run`. Returns
        what happened, for the log, and never raises: it runs as a test ends,
        and a terminal that cannot be left is reported, not failed on.
        """
        try:
            self.wait_for_terminal(timeout=15)
            self._focus()
            self.refuse_if_busy()
        except (TerminalBusy, TerminalLost) as exc:
            return f"typed nothing, so its shell stays: {exc}"
        except Exception as exc:  # noqa: BLE001 - a page that is gone cannot be typed into
            return f"could not look at the terminal, so its shell stays: {exc!r}"
        mark = len(self._frames)
        self.page.keyboard.type(self.LEAVE_COMMAND)
        self.page.keyboard.press("Enter")
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            out = ocr.strip_ansi(decode_wssh_frames(self._frames[mark:]))
            if re.search(rf"^{self.LEAVE_KEPT}\s*$", out, re.MULTILINE):
                return "kept its shell: not a tmux window of this login's own (window 0, shared, or several panes)"
            if self._connection_closed():
                return "exited its shell; the connection closed"
            self.page.wait_for_timeout(250)
        return (
            f"typed the guarded exit and saw no {self.LEAVE_KEPT!r} within {wait:.0f} s, "
            "so its window should be closed"
        )

    def exit_status(self) -> tuple[int | None, str]:
        """Ask the shell what the last command returned, the way the site's own demos do.

        Read like everything else: the number has to be on screen too, not
        only in the WebSocket bytes. None when no status could be read, with
        the detail saying what was seen instead.
        """
        out = self.run("echo $?")
        # A whole line that is a number: the first integer anywhere would take
        # a "0" from a tmux status repaint and call a failed command a success.
        match = re.search(r"^\s*(-?\d+)\s*$", out.text, re.MULTILINE)
        if match is None:
            return None, f"could not read an exit status from {out.text!r}"
        shown, detail = out.shows(match.group(1))
        return (int(match.group(1)) if shown else None), detail

    # -- the two screen-side readings --

    def _retrying(self, read, wait: float = 60.0):
        """Read the terminal surface, once more if it was mid-rebuild.

        WebSSH does not rebuild the iframe once and settle: after "reset ssh"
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
        original = Image.open(io.BytesIO(shot))
        picture, cursors = cursor.blank_cursors(original)
        self._cursor_seen = bool(cursors)
        self._glyph_against_cursor = any(cursor.glyph_before(original, box) for box in cursors)
        return ocr.read_text(picture, psm=6)
