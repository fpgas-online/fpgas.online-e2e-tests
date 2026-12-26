"""Console blocks of the visitor docs, vendored so that unit tests can pin commands to them without the network.

A vendored file holds, for each docs page, every ```console block of that page in order, verbatim, under a header
that names the docs repository and the commit it was read at. `scripts/docs_drift.py` compares it with the docs, by
hand and in the CI jobs named `docs-drift` (unit and alarm workflows); the unit tests themselves only read the
vendored copy.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import NamedTuple

DOCS_REPO = "fpgas-online/fpgas.online-docs"

# A fence may be indented, inside a list item; its block is then indented as much, and is read without that indent.
_FENCE = re.compile(
    r"^(?P<indent>[ \t]*)```console[ \t]*\n(?P<body>.*?)^(?P=indent)```[ \t]*$", re.MULTILINE | re.DOTALL
)
_SECTION = re.compile(r"^== (?P<path>\S+)$")


class Vendored(NamedTuple):
    commit: str
    # docs path -> its console blocks, in page order, each the block's text without the fences
    blocks: dict[str, list[str]]


def console_blocks(markdown: str) -> list[str]:
    """Every ```console block of a page, in order, without its fences."""
    blocks = []
    for match in _FENCE.finditer(markdown):
        indent = match.group("indent")
        lines = match.group("body").rstrip("\n").split("\n")
        blocks.append("\n".join(line.removeprefix(indent) for line in lines))
    return blocks


def commands(block: str) -> list[str]:
    """The commands of a console block: its `$ ` lines, without the prompt."""
    return [line[2:] for line in block.split("\n") if line.startswith("$ ")]


def render(commit: str, blocks: dict[str, list[str]], regenerate: str) -> str:
    """The vendored file's text. `regenerate` is the command line, for the header, that compares it with the docs."""
    out = [
        f"# Console blocks of {DOCS_REPO}, vendored for the unit tests. Do not edit by hand.",
        f"# commit: {commit}",
        f"# Compare with the docs' origin/HEAD: {regenerate}",
        "# Each page is a line `== <path in the docs repo>`, then its console blocks, each ended by a line `--`.",
    ]
    for path, page_blocks in blocks.items():
        out.append(f"== {path}")
        for block in page_blocks:
            out.extend([block, "--"])
    return "\n".join(out) + "\n"


def parse(text: str) -> Vendored:
    """Read a vendored file back. Raises ValueError on anything it does not expect."""
    commit, blocks, path, current = "", {}, None, []
    for line in text.split("\n"):
        if line.startswith("# commit: "):
            commit = line.removeprefix("# commit: ").strip()
        elif line.startswith("#") and path is None:
            continue
        elif match := _SECTION.match(line):
            if current:
                raise ValueError(f"a block before {line!r} is not ended by `--`")
            path = match.group("path")
            blocks[path] = []
        elif line == "--":
            if path is None:
                raise ValueError("`--` before any page")
            blocks[path].append("\n".join(current))
            current = []
        elif path is not None and (line or current):
            current.append(line)
    if current:
        raise ValueError("the last block is not ended by `--`")
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError(f"no full commit hash in the header: {commit!r}")
    return Vendored(commit, blocks)


def read(path: Path) -> Vendored:
    return parse(path.read_text())
