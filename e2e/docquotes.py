"""The few sentences of the docs that this repository quotes word for word, because their exact words are the point.

Elsewhere a comment names the step it follows ("load.md step 3") and quotes nothing, so that a page's rewording
cannot leave a quote behind that the page no longer says (e2e-tests PR 136 fixed four such). What is quoted here is
held to the page twice:

- offline, tests/unit/test_docquotes.py: each quote appears, word for word, in every file that says it quotes it;
- online, scripts/docs_drift.py (the `docs-drift` CI job): each quote appears in its page at the docs commit read,
  and the job fails, naming it, when the page no longer says it.

Both compare text flattened by `flat`: line breaks and runs of spaces are one space, a Markdown link is its text, and
a comment's leading `#` is dropped, so that wrapping a line never counts as a change of words.
"""

from __future__ import annotations

import re
from typing import NamedTuple

LOAD = "docs/user/boards/acorn/load.md"
GPIOCHIP0 = "docs/boards/acorn/inc/gpiochip0.inc"
DESIGN = "docs/boards/acorn/overview/design.md"


class Quote(NamedTuple):
    page: str  # the docs page, as a path in fpgas-online/fpgas.online-docs
    text: str  # the page's words, exactly
    used_in: tuple[str, ...]  # the files of this repository that quote them
    why: str  # why the words themselves matter, so that naming the step would not do


QUOTES = (
    Quote(
        DESIGN,
        "The board is named in the PCI subsystem ID: `1e24:021f` for a CLE-215+ and `1e24:0101` for a CLE-101.",
        ("e2e/acorn.py",),
        "CLE215P_SUBSYSTEM and CLE101_SUBSYSTEM are these IDs: the test tells the two cards apart by them",
    ),
    Quote(
        GPIOCHIP0,
        "The line below is for `gpiochip15`: put your chip's number in place of 15.",
        ("e2e/acorn.py", "tests/unit/test_acorn_docs_pin.py"),
        "link_command types the page's line with another number in it: this sentence is the rule for that",
    ),
    Quote(
        LOAD,
        "in place of `design.bit`",
        ("e2e/acorn.py",),
        "load_command types step 5's command with the uploaded file's path in it: these words allow that",
    ),
    Quote(
        LOAD,
        "puts it in `/home/pi/Uploads/`",
        ("e2e/acorn.py",),
        "uploaded_path is this folder (spelled from ~): the test loads and deletes the file there",
    ),
    Quote(
        LOAD,
        "Wait one second, then rescan the bus",
        ("e2e/acorn.py",),
        "WAIT is `sleep 1`: the length of the wait is the page's",
    ),
    Quote(
        LOAD,
        "The ready design has a bridge there, UARTBone, and no console, so it gives no prompt.",
        ("tests/unit/test_acorn_docs_pin.py",),
        "the reason the serial-port section's commands are not typed: the test loads the ready design",
    ),
)

_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_COMMENT = re.compile(r"^\s*#\s?", re.MULTILINE)


def flat(text: str) -> str:
    """Text as words: Markdown links as their text, comment markers dropped, every run of whitespace one space."""
    return " ".join(_COMMENT.sub("", _LINK.sub(r"\1", text)).split())


def missing(quotes, texts: dict[str, str]) -> list[Quote]:
    """The quotes whose words their page (a key of `texts`) no longer contains."""
    return [q for q in quotes if flat(q.text) not in flat(texts[q.page])]
