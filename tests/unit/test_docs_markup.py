"""No Markdown page of the repository has text in angle brackets outside code.

GitHub and Sphinx both read `<site>` in running text as an HTML tag and show nothing, so "not tested (<site>)"
reads as "not tested ()". The docs repository copies docs/browser-test.md and fails its own test on such text, which
held its copy back five pull requests. Inside a code span or a fenced block the brackets are shown as written.
"""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]

# What a renderer takes for a tag: "<" and a letter or "/", up to the next ">" on the line. An autolink,
# <https://...> or <mailto:...>, is shown as its address, so it is not swallowed.
_TAG = re.compile(r"<(/?[A-Za-z][^<>\n]*)>")
_AUTOLINK = re.compile(r"^(https?|mailto):", re.IGNORECASE)
_CODE_SPAN = re.compile(r"(`+)(.+?)\1")
_FENCE = re.compile(r"^\s*(```|~~~)")


def swallowed(text: str) -> list[tuple[int, str]]:
    """(line number, tag) for each piece of `text` that a Markdown renderer would hide as an HTML tag."""
    found = []
    fence = None
    for number, line in enumerate(text.splitlines(), 1):
        opened = _FENCE.match(line)
        if opened:
            if fence is None:
                fence = opened.group(1)
            elif opened.group(1) == fence:
                fence = None
            continue
        if fence is not None:
            continue
        for tag in _TAG.finditer(_CODE_SPAN.sub("", line)):
            if not _AUTOLINK.match(tag.group(1)):
                found.append((number, tag.group(0)))
    return found


def _markdown_pages() -> list[str]:
    listed = subprocess.run(["git", "ls-files", "*.md"], cwd=ROOT, capture_output=True, text=True, check=True)
    return listed.stdout.split()


def test_there_are_pages_to_check():
    assert "docs/browser-test.md" in _markdown_pages()
    assert "README.md" in _markdown_pages()


@pytest.mark.parametrize("page", _markdown_pages())
def test_no_page_hides_text_as_a_tag(page):
    found = swallowed((ROOT / page).read_text(encoding="utf-8"))
    assert not found, f"{page}: angle brackets outside code, shown as nothing: " + ", ".join(
        f"line {n}: {tag}" for n, tag in found
    )


@pytest.mark.parametrize(
    "text",
    [
        'the job "When a deploy holds a site: not tested (<site>)" says why',
        "named `<label>` and then <hostname>",
        "a closing </details> tag",
    ],
)
def test_running_text_in_angle_brackets_is_found(text):
    assert swallowed(text)


@pytest.mark.parametrize(
    "text",
    [
        "the job `When a deploy holds a site: not tested (<site>)` says why",
        "a span of two backticks: ``a `<b>` c``",
        "an autolink: <https://fpgas.online/>",
        "a comparison, 1 < 2 and 3 > 2",
        "```\nprint('<site>')\n```",
        "~~~\n<site>\n```\nstill inside\n~~~",
    ],
)
def test_text_shown_as_written_is_not_found(text):
    assert not swallowed(text)
