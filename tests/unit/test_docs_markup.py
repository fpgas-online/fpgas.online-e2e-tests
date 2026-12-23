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

# What a renderer takes for a tag: "<" and a letter or "/", a name, and anything up to the next ">" on the line.
# Not an autolink (<https://...>, <mailto:...>, any scheme: a name followed by ":"), not an escaped "\<".
_TAG = re.compile(r"(?<!\\)</?([A-Za-z][\w-]*)(?![\w-]*:)[^>\n]*>")
_EMAIL = re.compile(r"<[^\s<>@]+@[^\s<>@]+>")
# A fence: three or more backticks with no backtick after them on the line (a line like ```x``` is inline code), or
# three or more tildes; it ends at a line of the same character, at least as long, or else at the end of the page
# (CommonMark). A blockquote's "> " may lead.
_FENCE = re.compile(r"^[ >]*(`{3,}(?![^\n]*`)|~{3,}).*?(?:\n(?:.*\n)*?[ >]*\1[`~]*[ \t]*$|(?:\n.*)*\Z)", re.MULTILINE)
# A code span: a run of backticks and the next run of the same length, across a line break too, but not across a
# blank line, which ends the paragraph (CommonMark).
_CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)(?:(?!\n[ \t]*\n).)+?(?<!`)\1(?!`)", re.DOTALL)
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


def _blank(match: re.Match) -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


def swallowed(text: str) -> list[tuple[int, str]]:
    """(line number, tag) for each piece of `text` that a Markdown renderer would hide as an HTML tag."""
    for pattern in (_FENCE, _COMMENT, _CODE_SPAN, _EMAIL):
        text = pattern.sub(_blank, text)
    return [(text.count("\n", 0, tag.start()) + 1, tag.group(0)) for tag in _TAG.finditer(text)]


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
        "```x``` is inline code, not a fence\nthe job not tested (<site>) here",
        "```x``` is inline code, not a fence\nnot tested (<site>)\n```\na real fence\n```",
        "a `b\nc` <x> `d",
        "`` <x> `",
        "a stray ` backtick\n\nnot tested (<site>)\n\nanother ` here",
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
        "````\n```\n<site>\n```\n````",
        "> ```\n> <site>\n> ```",
        "a span across lines: `a\n<x>`",
        "escaped: \\<site>",
        "other autolinks: <ssh://example.org/> and <someone@example.org>",
        "<!-- a comment with <site> in it -->",
        "```\na fence never closed runs to the end of the page\n<site>\n",
    ],
)
def test_text_shown_as_written_is_not_found(text):
    assert not swallowed(text)
