"""page_names_the_board reads both headings: the board's own name with its host name apart, and the older host name."""

import pytest

from e2e.board import Board
from e2e.evidence import EvidenceLog
from e2e.journeys import page_names_the_board


class Heading:
    def __init__(self, text, hostname=None):
        self.text, self.hostname = text, hostname

    @property
    def first(self):
        return self

    def locator(self, selector):
        assert selector == "h1"
        return self

    def inner_text(self, timeout):
        return self.text

    def get_attribute(self, name, timeout):
        assert name == "data-hostname"
        return self.hostname


class Session:
    def __init__(self, page, fpga):
        self.page, self.board = page, Board("pi-sw2-p43", 43, fpga)


def results(session):
    log = EvidenceLog()
    page_names_the_board(session, log)  # reads the page's first <h1>: the board's, "Accessing directly" is later
    return [entry.passed for entry in log.entries]


@pytest.mark.parametrize(
    ("heading", "passed"),
    [
        (Heading("acorn-sycamore — Acorn CLE-215+", "pi-sw2-p43"), [True, True, True]),
        (Heading("acorn-holly — Acorn CLE-215+", "pi-sw2-p43"), [True, True, False]),  # not what the index said
        (Heading("acorn-sycamore — Acorn CLE-215+", "pi-sw2-p44"), [False, True, True]),  # another board's page
        (Heading("pi-sw2-p43", "pi-sw2-p43"), [True, False, False]),  # names no board
        (Heading("", "pi-sw2-p43"), [True, False, False]),
        (Heading("Accessing pi-sw2-p43 — Acorn (cle-215+)"), [True, True]),  # the older page
        (Heading("Accessing pi-sw2-p43"), [True, False]),
        (Heading("acorn-sycamore"), [False, False]),  # no host name anywhere
    ],
)
def test_the_heading_says_which_page_and_which_board(heading, passed):
    fpga = "" if heading.hostname is None else "acorn-sycamore Acorn CLE-215+"  # ps1's list names no board
    assert results(Session(heading, fpga)) == passed
