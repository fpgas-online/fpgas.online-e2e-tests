"""The web terminal's screen as text, rebuilt from the bytes the board sent.

What the terminal shows is decided by the bytes the server sends and by the
size the page asks for, nothing else: xterm.js in the page and a terminal
emulator here, fed the same bytes at the same size, show the same rows. So the
shell's line, the cursor and tmux's status bar can be read exactly, as text,
instead of guessed from a picture by OCR, which misreads them ("detault",
"bash™", run 50051855975 and 50130746778).

WebSSH keeps its xterm object inside a closure, so the page's own buffer
cannot be read without changing the page's script. Its WebSocket can: the
server sends raw terminal bytes in binary frames, and the page sends JSON,
`{"data": ...}` for keystrokes and `{"resize": [cols, rows]}` when it sizes
the terminal (WebSSH's static/js/main.js). The pty starts at 80x24 (paramiko's
invoke_shell default) until the first resize.

The emulator is pyte (pure Python, LGPL-3.0, used unmodified as a library).
"""

from __future__ import annotations

import base64
import json
from typing import NamedTuple

import pyte

# The pty's size before the page sends its first resize: paramiko's
# invoke_shell default, which WebSSH does not override.
FIRST_SIZE = (80, 24)


class TextScreen(NamedTuple):
    """The terminal's rows, right-stripped, and the cursor as (column, row), both from 0.

    status_line: the last row is painted across the whole width in one
    background colour that is not the terminal's own. That is how tmux draws
    its status line, the window bar (setup-pi's is green) or a message shown
    in its place (yellow, such as setup-pi's 15 s hint when a login joins),
    and no shell prompt or output row looks like it.
    """

    rows: list[str]
    cursor: tuple[int, int]
    status_line: bool = False

    def describe(self, last: int = 6) -> str:
        """The last rows that hold text, for a message: what a person would read off the screen."""
        shown = [row for row in self.rows if row.strip()][-last:]
        return " | ".join(shown) if shown else "(a blank screen)"


class _Screen(pyte.Screen):
    """pyte's screen, for a mirror that only looks.

    tmux asks the terminal questions (device status, `CSI ? 6 n` among them).
    The page's xterm answers them; the mirror must not, and pyte 0.8.2 even
    calls its handler with a `private` argument it does not accept, raising
    TypeError mid-stream. A query changes nothing on the screen, so it is
    ignored here.
    """

    def report_device_status(self, *args, **kwargs) -> None:
        pass


class ScreenMirror:
    """A terminal fed the same bytes, at the same size, as the page's terminal."""

    def __init__(self, cols: int = FIRST_SIZE[0], rows: int = FIRST_SIZE[1]):
        self._screen = _Screen(cols, rows)
        self._stream = pyte.ByteStream(self._screen)

    def received(self, payload: bytes | str) -> None:
        """Bytes the server sent to the terminal."""
        self._stream.feed(payload.encode("utf-8") if isinstance(payload, str) else payload)

    def sent(self, payload: bytes | str) -> None:
        """A message the page sent: only a resize changes the screen; keystrokes come back as echo."""
        try:
            message = json.loads(payload)
        except (TypeError, ValueError):
            return
        if isinstance(message, dict) and isinstance(message.get("resize"), list) and len(message["resize"]) == 2:
            cols, rows = message["resize"]
            self.resize(int(cols), int(rows))

    def resize(self, cols: int, rows: int) -> None:
        self._screen.resize(lines=rows, columns=cols)

    def text(self) -> TextScreen:
        screen = self._screen
        last = screen.buffer[screen.lines - 1]
        backgrounds = {last[x].bg for x in range(screen.columns)}
        return TextScreen(
            [row.rstrip() for row in screen.display],
            (screen.cursor.x, screen.cursor.y),
            status_line=len(backgrounds) == 1 and backgrounds != {"default"},
        )


def replay(events: list[dict]) -> ScreenMirror:
    """A mirror fed a recorded session: events as `record_event` writes them, in order."""
    mirror = ScreenMirror()
    for event in events:
        if event["dir"] == "recv":
            mirror.received(base64.b64decode(event["b64"]))
        elif event["dir"] == "sent":
            mirror.sent(event["text"])
    return mirror


def record_event(direction: str, payload: bytes | str, t: float) -> dict:
    """One WebSocket frame as a JSON-able event: received bytes in base64, sent text as text."""
    if direction == "recv":
        data = payload.encode("utf-8") if isinstance(payload, str) else payload
        return {"t": round(t, 3), "dir": "recv", "b64": base64.b64encode(data).decode("ascii")}
    return {"t": round(t, 3), "dir": "sent", "text": payload.decode("utf-8") if isinstance(payload, bytes) else payload}
