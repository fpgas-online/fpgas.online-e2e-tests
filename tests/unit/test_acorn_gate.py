"""The detach gate, fed the raw streams a shared tmux session sends, through the real terminal parsing.

The terminal's readings are cut to what a command printed (e2e.terminal.strip_prompt_and_echo): after the last line
that echoes the command, without trailing prompt lines. tmux places text with cursor movements, which strip_ansi
removed without a newline, so a card line glued to the prompt, or a redraw that repeats the echo, left an empty
reading with the card still listed. The review of PR 53 found three such streams; an absence-only gate passed all
three. The gate's pass is therefore a positive token, and the lspci stream is read uncut as well. Since #54 the
parsing keeps each placed row a line (ocr.as_lines), so the cut readings keep the card line too; the gate's
defences stay, because no reading of a terminal is ever certain to hold every line.
"""

import pytest

from e2e import acorn
from e2e.terminal import TerminalOutput, strip_prompt_and_echo

PROMPT = "\x1b[32mpi@acorn-sycamore\x1b[0m:~ $ "
CARD = "0001:01:00.0 Memory controller [0580]: Xilinx Corporation Device [10ee:7021]"
GONE_LINE = acorn.GONE_TOKEN


def cup(row, col=1):
    return f"\x1b[{row};{col}H"


def reading(command, raw):
    """What WebTerminal.run returns for this stream, every screen reading made the same way (the worst case)."""
    cut = strip_prompt_and_echo(raw, command)
    return TerminalOutput(cut, cut, cut, raw=raw)


def plain(command, printed):
    return reading(command, f"{command}\r\n{printed}\r\n{PROMPT}" if printed else f"{command}\r\n{PROMPT}")


# The review's three streams, each with the card still listed.
REVIEW_STREAMS = {
    "the card line, then a cursor move, then the prompt": f"{acorn.LIST}\r\n{CARD}{cup(3)}{PROMPT}",
    "a full redraw after the output, repeating echo, card line and prompt by CUP": (
        f"{acorn.LIST}\r\n{CARD}\r\n{PROMPT}\x1b[H\x1b[2J{cup(1)}{PROMPT}{acorn.LIST}{cup(2)}{CARD}{cup(3)}{PROMPT}"
    ),
    "the output placed by CUP straight after the echo": f"{acorn.LIST}{cup(2)}{CARD}{cup(3)}{PROMPT}",
}
GONE = plain(acorn.ABSENT, GONE_LINE)


@pytest.mark.parametrize("stream", list(REVIEW_STREAMS.values()), ids=list(REVIEW_STREAMS))
def test_each_review_stream_keeps_the_card_line_in_the_cut_reading(stream):
    """Why an absence-only gate once passed: the parsing lost the card's line. Since #54 it keeps it."""
    assert reading(acorn.LIST, stream).websocket == CARD


@pytest.mark.parametrize("stream", list(REVIEW_STREAMS.values()), ids=list(REVIEW_STREAMS))
def test_the_gate_refuses_each_review_stream_even_with_the_positive_token_shown(stream):
    passed, detail = acorn.detach_gate(reading(acorn.LIST, stream), 0, GONE, 0)
    assert not passed
    assert "10ee:7021" in detail


@pytest.mark.parametrize("stream", list(REVIEW_STREAMS.values()), ids=list(REVIEW_STREAMS))
def test_the_gate_refuses_each_review_stream_by_the_positive_check_alone(stream):
    """With the card on the bus its sysfs entry exists: `test ! -e` prints nothing and exits 1."""
    listing = reading(acorn.LIST, stream)
    listing.raw = f"{acorn.LIST}\r\n{PROMPT}"  # as if the uncut stream had missed it too
    passed, detail = acorn.detach_gate(listing, 0, plain(acorn.ABSENT, ""), 1)
    assert not passed
    assert acorn.GONE_TOKEN in detail


def test_the_gate_passes_only_on_the_token_in_every_reading_an_empty_listing_and_both_exit_statuses():
    passed, detail = acorn.detach_gate(plain(acorn.LIST, ""), 0, GONE, 0)
    assert passed, detail


def test_lspcis_failed_exit_status_fails_the_gate():
    passed, detail = acorn.detach_gate(plain(acorn.LIST, ""), 1, GONE, 0)
    assert not passed
    assert "exit status 1" in detail


def test_an_unread_exit_status_fails_the_gate():
    assert not acorn.detach_gate(plain(acorn.LIST, ""), None, GONE, 0)[0]
    assert not acorn.detach_gate(plain(acorn.LIST, ""), 0, GONE, None)[0]


@pytest.mark.parametrize("which", ["clipboard", "ocr_text"])
def test_the_card_in_any_one_reading_fails_the_gate(which):
    listing = plain(acorn.LIST, "")
    setattr(listing, which, CARD)
    passed, detail = acorn.detach_gate(listing, 0, GONE, 0)
    assert not passed
    assert CARD in detail


@pytest.mark.parametrize("which", ["websocket", "clipboard", "ocr_text"])
def test_the_token_missing_from_any_one_reading_fails_the_gate(which):
    absent = plain(acorn.ABSENT, GONE_LINE)
    setattr(absent, which, "")
    passed, _ = acorn.detach_gate(plain(acorn.LIST, ""), 0, absent, 0)
    assert not passed


def test_an_empty_or_unreadable_stream_never_counts_as_a_pass():
    listing = plain(acorn.LIST, "")
    listing.raw = ""
    assert not acorn.detach_gate(listing, 0, GONE, 0)[0]
    assert not acorn.detach_gate(plain(acorn.LIST, ""), 0, TerminalOutput("", "", "", raw=""), 0)[0]


def test_the_echo_of_the_positive_check_does_not_carry_its_token():
    """Split by quotes, as LEAVE_COMMAND's marker is: an echo read as output can never pass the gate."""
    assert acorn.GONE_TOKEN not in acorn.ABSENT
    echo_only = reading(acorn.ABSENT, f"{acorn.ABSENT}{cup(2)}{PROMPT}")
    assert not acorn.detach_gate(plain(acorn.LIST, ""), 0, echo_only, 0)[0]


def test_the_tokens_line_is_not_taken_for_an_echo_of_the_command():
    assert GONE.websocket == acorn.GONE_TOKEN
