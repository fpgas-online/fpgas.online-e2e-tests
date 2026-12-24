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


# The pages fpgas.online-docs copies into its own build, which allows at most 15 visible links on a page. The copy
# turns relative links into GitHub links, so they count too. A source named a second time is words, not a second link.
COPIED_BY_THE_DOCS = ["docs/browser-test.md"]
LINK_LIMIT = 15
# Each form a reader sees as a link, counted once per use. A reference definition ("[r]: url") shows nothing by itself;
# each use of a defined label ("[r]", "[text][r]", "[r][]") is a link. A picture inside a link's text is part of it.
_DEFINITION = re.compile(r"^(?:[ \t]*>)*[ ]{0,3}\[(?!\^)([^\]\n]+)\]:[ \t]*\S.*$", re.MULTILINE)
_INLINE = re.compile(
    r"(?<!!)\[(?:[^\[\]\n]|!?\[[^\[\]\n]*\](?:\([^)\s]*\))?)*\]"
    r"\((?:<[^<>\n]*>|[^)\s]*)(?:[ \t]+(?:\"[^\"\n]*\"|'[^'\n]*'|\([^()\n]*\)))?[ \t]*\)"
)
_REFERENCE = re.compile(r"(?<![!\]\\])\[(?!\^)([^\[\]\n]+)\](?:\[([^\[\]\n]*)\])?(?![(:\[])")
_AUTOLINK = re.compile(r"<[A-Za-z][\w+.-]{1,31}:[^\s<>]*>|<[^\s<>@]+@[^\s<>@]+\.[^\s<>@]+>")
_HTML_LINK = re.compile(r"<a\s[^>]*\bhref=[^>]*>", re.IGNORECASE)
_BARE = re.compile(r"(?<![/\w.])(?:https?://|www\.)[^\s)<>\"']+")


def links(text: str) -> list[str]:
    """The links a reader sees in `text`, outside code and comments: inline links, uses of defined references,
    autolinks, HTML links, and bare web addresses (GitHub links "www." too)."""
    for pattern in (_FENCE, _COMMENT, _CODE_SPAN):
        text = pattern.sub(_blank, text)
    labels = {m.group(1).strip().lower() for m in _DEFINITION.finditer(text)}
    text = _DEFINITION.sub(_blank, text)
    found = []
    for pattern in (_INLINE, _AUTOLINK, _HTML_LINK):
        found += [m.group(0) for m in pattern.finditer(text)]
        text = pattern.sub(_blank, text)
    for m in _REFERENCE.finditer(text):
        if (m.group(2) or m.group(1)).strip().lower() in labels:
            found.append(m.group(0))
    return found + _BARE.findall(text)


@pytest.mark.parametrize("page", COPIED_BY_THE_DOCS)
def test_a_page_the_docs_copy_has_at_most_15_links(page):
    found = links((ROOT / page).read_text(encoding="utf-8"))
    assert len(found) <= LINK_LIMIT, f"{page}: {len(found)} links, over the docs' {LINK_LIMIT}: {found}"


def test_links_are_counted_as_a_reader_sees_them():
    text = (
        "[a](https://x.example/1) and [b](README.md) and <https://x.example/2> and https://x.example/3\n"
        "`[not](https://x.example/4)` ![picture](p.png) <!-- [hidden](https://x.example/5) -->\n"
        "```\n[fenced](https://x.example/6)\n```\n"
    )
    assert len(links(text)) == 4


# The rarer forms the review of PR 97 found uncounted or miscounted, each as a reader sees it.
@pytest.mark.parametrize(
    ("text", "count"),
    [
        ('[t](https://x.example/1 "a title")', 1),
        ("[a [b] c](https://x.example/1)", 1),
        ("[![alt](p.png)](https://x.example/1)", 1),  # a picture that is a link: one link
        ("see [r] and [the r][r] and [r][]\n\n[r]: README.md\n", 3),  # each use of a reference is a link
        ("[r]: https://x.example/1\n", 0),  # a definition alone shows nothing
        ("[not a reference] here", 0),
        ('<a href="https://x.example/1">x</a>', 1),
        ("www.example.org/page", 1),
        ("a <b:c> is no link, nor is <x>", 0),
        # the second review's cases
        ('a quoted "https://x.example/1" and (https://x.example/2) are linked by GitHub', 2),
        ("[t](https://x.example/1 'x') [u](https://x.example/2 (y)) [v](<a b>)", 3),
        ("<me@example.org>", 1),
        ("> [r]: https://x.example/1\n\nsee [r]", 1),
        ("a footnote[^1]\n\n[^1]: the note", 0),
        ("foo.www.example.org is no address", 0),
    ],
)
def test_the_rarer_link_forms_are_counted_as_a_reader_sees_them(text, count):
    assert len(links(text)) == count, links(text)
