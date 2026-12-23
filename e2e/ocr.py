"""Reading text out of pictures, and comparing text that came from a picture.

OCR is how the suite checks that what the *user* sees matches what the server
sent. It deliberately runs against the site's default rendering: if tesseract
cannot read the terminal at the size and contrast the site ships, a human is
probably struggling too, and that is a finding rather than something to work
around by passing WebSSH its font options.
"""

from __future__ import annotations

import difflib
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

from PIL import Image

CLOCK_WHITELIST = "0123456789:"
SCRATCH = Path(__file__).resolve().parents[1] / "tmp"

_CLOCK = re.compile(r"\b([0-2]?\d:[0-5]\d:[0-5]\d)\b")
_ANSI = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]"           # CSI sequences
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC sequences
    r"|\x1b[()][B0]"                       # charset selection
    r"|\x1b[=>]"                           # keypad mode
    r"|[\x0e\x0f]"                          # shift out / shift in, which tmux sprinkles through the prompt
)
_WHITESPACE = re.compile(r"\s+")


class OcrUnavailable(RuntimeError):
    pass


def read_text(image: Image.Image, *, psm: int = 6, whitelist: str | None = None) -> str:
    """Run tesseract over an image and return what it read."""
    if shutil.which("tesseract") is None:
        raise OcrUnavailable("tesseract is not installed; apt install tesseract-ocr tesseract-ocr-eng")
    SCRATCH.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=SCRATCH) as scratch:
        path = Path(scratch) / "ocr.png"
        image.save(path)
        cmd = ["tesseract", str(path), "-", "--psm", str(psm)]
        if whitelist:
            cmd += ["-c", f"tessedit_char_whitelist={whitelist}"]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise OcrUnavailable(f"tesseract failed ({proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout


def _clock_readings(image: Image.Image, upscale: int):
    """The ways to show tesseract a clock, cheapest first.

    The Pi burns its clock over whatever the camera sees. On a dark picture
    that is white on near-black and reads straight off. On an overexposed one
    -- welland's pi37, say -- it is light grey on mid grey, which a person
    reads at a glance and which plain tesseract returns nothing at all for.
    Thresholding and inverting gives it the black-on-white it is happiest
    with, and psm 11 (sparse text) finds the digits when psm 7 sees no single
    line to read.

    This is preprocessing of a screenshot, not a change to how the site
    renders: the page is at its normal size and the clock is plainly legible.
    """
    big = image.resize((image.width * upscale, image.height * upscale), Image.LANCZOS) if upscale > 1 else image
    yield big, 7
    grey = big.convert("L")
    for cut in (200, 160):
        yield grey.point(lambda v, c=cut: 0 if v > c else 255), 11


def read_clock(image: Image.Image, upscale: int = 3) -> str | None:
    """Read an HH:MM:SS clock, such as the one the Pi burns into the camera picture."""
    for candidate, psm in _clock_readings(image, upscale):
        match = _CLOCK.search(read_text(candidate, psm=psm, whitelist=CLOCK_WHITELIST))
        if match:
            return match.group(1)
    return None


def read_clock_debug(image: Image.Image, upscale: int = 3) -> str:
    """What tesseract saw on each attempt, for when read_clock returns None."""
    seen = [
        f"psm{psm}: {read_text(candidate, psm=psm, whitelist=CLOCK_WHITELIST).strip()!r}"
        for candidate, psm in _clock_readings(image, upscale)
    ]
    return "; ".join(seen)


def strip_ansi(text: str) -> str:
    """Remove terminal escape sequences, keeping the characters a user sees."""
    return _ANSI.sub("", text)


# What as_lines acts on: cursor positioning (CUP, "ESC [ row ; col H" or "f"), cursor forward (CUF, "ESC [ n C"),
# and line feeds. Everything between them is text, stripped of its other escapes.
_LINE_TOKEN = re.compile(r"\x1b\[(\d*)(?:;(\d*))?[Hf]|\x1b\[(\d*)C|\r?\n")


# Blanks a repainted row may have lost at its end (tmux erases to the end of the row instead of writing them).
_TRIMMED_BLANKS = 2


def _blanks_to(length: int, column: int, width: int | None) -> int | None:
    """How many blanks a line this long lacks to end just before `column` (1-based), on its last row when it wraps
    at `width`: 0 when it ends there, up to _TRIMMED_BLANKS for a repaint that dropped trailing blanks, else None."""
    if length == 0:
        return None
    gap = (column - 1 - length) % width if width else column - 1 - length
    return gap if 0 <= gap <= _TRIMMED_BLANKS else None


def as_lines(text: str, width: int | None = None, apart: Callable[[str], bool] | None = None) -> str:
    """A terminal stream as the lines a user sees: rows tmux places with the cursor stay lines of their own.

    strip_ansi alone deletes cursor positioning, so a row tmux redraws is glued to the row before it: a prompt to
    the answer above it, tmux's bar to the prompt (#54). Here the cursor is followed:

    - placed at the start of a row (column 1): a new line, the row tmux is (re)drawing;
    - placed further along a row: back to a line written before, which goes on where it was. tmux repaints its
      bar, or the whole screen, in the middle of a command being typed, then puts the cursor back after what was
      typed; the rest of the command joins it instead of starting a line of its own. The line is the newest one
      whose length puts its end at that column -- with the terminal's `width` known, counting the rows a long line
      wraps over, which counting line feeds cannot see -- else the newest line on that row, else the newest line
      whose row is not known (the stream begins on a row it never names);
    - a line feed: a new line after the current one;
    - a cursor forward: that many blanks.

    `apart` names lines never to go on with, whatever their length or row: tmux's bar (e2e.terminal passes its
    test). The bar spans the width, so by length it "ends" at column 1 of a row, and a cursor coming back to
    column 2 or 3 would otherwise put the rest of an answer or an echo onto it, to be dropped with it.
    Once a line `apart` names has been seen on a row, every line tmux places at the start of that row is apart
    too, whatever it says (#59): a tmux message in the bar's place (`ESC[24;1H<text>ESC[K`) is only as long as
    its text, and a cursor coming back just past its end would otherwise put the rest of an echo onto it. Only
    a line placed there counts, not one whose row was counted from line feeds: that count does not follow
    tmux's scrolling, so an echo can be counted onto the bar's row while it is really above it.

    This is not a screen: what a row overwrites is appended, never put in its place. It is enough to keep what
    one row shows on one line, which is what reading an echo and an answer needs.
    """
    lines: list[list[str]] = [[]]
    rows: list[int | None] = [None]
    touched: list[int] = [0]
    placed: list[bool] = [False]  # opened by the cursor at the start of a row, not by a line feed
    clock = 0
    current = 0

    def write(piece: str) -> None:
        nonlocal clock
        if piece:
            clock += 1
            lines[current].append(piece)
            touched[current] = clock

    def open_line(at: int, row: int | None, by_cursor: bool = False) -> int:
        nonlocal clock
        clock += 1
        lines.insert(at, [])
        rows.insert(at, row)
        touched.insert(at, clock)
        placed.insert(at, by_cursor)
        return at

    def kept_apart(i: int, bar_rows: set[int]) -> bool:
        return apart is not None and (apart("".join(lines[i])) or (placed[i] and rows[i] in bar_rows))

    position = 0
    for match in _LINE_TOKEN.finditer(text):
        write(strip_ansi(text[position : match.start()]))
        position = match.end()
        token = match.group(0)
        if token.endswith("\n"):
            row = rows[current]
            current = open_line(current + 1, None if row is None else row + 1)
        elif token.endswith("C"):
            write(" " * int(match.group(3) or 1))
        else:
            row, column = int(match.group(1) or 1), int(match.group(2) or 1)
            if column == 1:
                current = open_line(len(lines), row, by_cursor=True)
                continue
            bar_rows = set()
            if apart is not None:
                bar_rows = {r for i, r in enumerate(rows) if r is not None and apart("".join(lines[i]))}
            open_ = [i for i in range(len(lines)) if not kept_apart(i, bar_rows)]
            short = {i: _blanks_to(len("".join(lines[i])), column, width) for i in open_}
            ends_there = [i for i, gap in short.items() if gap is not None]
            on_row = [i for i in open_ if rows[i] == row]
            unplaced = [i for i in open_ if rows[i] is None]
            if ends_there:
                current = max(ends_there, key=lambda i: touched[i])
                rows[current] = row
                write(" " * (short[current] or 0))
            elif on_row:
                current = max(on_row, key=lambda i: touched[i])
            elif unplaced:
                current = max(unplaced, key=lambda i: touched[i])
                rows[current] = row
            else:
                current = open_line(len(lines), row)
    write(strip_ansi(text[position:]))
    return "\n".join("".join(line) for line in lines)


def normalise(text: str) -> str:
    """Strip terminal escapes and collapse whitespace, so two readings can be compared."""
    return _WHITESPACE.sub(" ", strip_ansi(text)).strip()


def looks_like(a: str, b: str, threshold: float = 0.85) -> bool:
    """True when two strings are the same modulo a few OCR misreadings."""
    return difflib.SequenceMatcher(None, normalise(a), normalise(b)).ratio() >= threshold
