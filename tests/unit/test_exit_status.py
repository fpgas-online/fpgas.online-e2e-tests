"""How a command's exit status is asked for and read: a word in every reading, not a bare `0` (issue 98).

Run 51589942593 (24 Dec 2026, acorn-olive 0x0054e48664b04854) asked with `echo $?`. The cleanup's answer read
websocket '0', clipboard '0', screen 'Q', so no status could be read, and the gate's two answers before it stopped
the Acorn load the same way, very probably. Run 51582748739 read no exit status: its upload stopped before any.
"""

import difflib

import pytest

from e2e import ocr
from e2e.terminal import EXIT_FAILED, EXIT_OK, STATUS_COMMAND, TerminalOutput, read_exit_status, strip_prompt_and_echo

PROMPT = "\x1b[32mpi@pi-sw2-p44\x1b[0m:~ $ "


def three(websocket, clipboard=None, screen=None):
    return TerminalOutput(websocket, websocket if clipboard is None else clipboard,
                          websocket if screen is None else screen, raw=websocket)


def likeness(a, b):
    return difflib.SequenceMatcher(None, ocr.normalise(a), ocr.normalise(b)).ratio()


# -- the run's own reading ------------------------------------------------------------------------------------------


def test_the_runs_bare_0_with_q_on_screen_is_still_no_status():
    """Run 51589942593's reading, exactly: the old answer is never read as a status, whatever the readings say."""
    assert read_exit_status(three("0", "0", "Q"))[0] is None
    assert read_exit_status(three("0"))[0] is None  # a bare number is not the answer STATUS_COMMAND prints


@pytest.mark.parametrize("screen", ["exit-status-0k", "exit-status-Qk", "exlt-status-ok", "exit-status-ok"])
def test_the_word_survives_one_misread_character_on_screen(screen):
    """The same kind of misread, one character, now leaves OCR's likeness above its 0.85 (ocr.looks_like)."""
    assert read_exit_status(three(EXIT_OK, EXIT_OK, screen))[0] == 0


@pytest.mark.parametrize("screen", ["Q", "", "exit", "exit-status-failed-1"])
def test_every_reading_is_still_required(screen):
    assert read_exit_status(three(EXIT_OK, EXIT_OK, screen))[0] is None


def test_the_clipboard_must_agree_exactly():
    assert read_exit_status(three(EXIT_OK, "exit-status-failed-1"))[0] is None
    assert read_exit_status(three(EXIT_OK, ""))[0] is None


# -- the two words cannot be taken for each other or for the echo ---------------------------------------------------


@pytest.mark.parametrize("failed", [EXIT_FAILED + "1", EXIT_FAILED + "2", EXIT_FAILED + "127"])
def test_ok_and_failed_are_too_unlike_for_ocr_to_confuse(failed):
    assert likeness(EXIT_OK, failed) < 0.85
    assert read_exit_status(three(failed, failed, EXIT_OK))[0] is None  # a failure OCR read as ok is no status
    assert read_exit_status(three(EXIT_OK, EXIT_OK, failed))[0] is None


@pytest.mark.parametrize("word", [EXIT_OK, EXIT_FAILED + "1", EXIT_FAILED + "127"])
def test_neither_word_is_in_or_like_the_commands_own_echo(word):
    assert word not in STATUS_COMMAND
    assert likeness(word, STATUS_COMMAND) < 0.85


def test_an_echo_left_in_a_reading_is_no_answer():
    """If the cut ever left the echo in, its quote-split words are not the answer's whole line."""
    assert read_exit_status(three(STATUS_COMMAND))[0] is None


# -- what is read ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("printed", "status"), [(EXIT_OK, 0), (EXIT_FAILED + "1", 1), (EXIT_FAILED + "127", 127)])
def test_the_status_is_the_words(printed, status):
    assert read_exit_status(three(printed))[0] == status


@pytest.mark.parametrize(
    "printed",
    ["xexit-status-ok", "exit-status-ok!", "exit-status-failed-", "exit-status-failed-x", f"{EXIT_OK}\n{EXIT_OK}",
     f"{EXIT_OK}\n{EXIT_FAILED}1", "exit-status-okay", "exit-status-", "exit-status-failed-0",
     "exit-status-failed-01"],
)
def test_anything_but_one_whole_answer_line_is_no_status(printed):
    assert read_exit_status(three(printed))[0] is None


@pytest.mark.parametrize("printed", [EXIT_OK, EXIT_FAILED + "1"])
def test_the_long_command_is_cut_from_its_answer_even_when_it_wraps(printed):
    """The command is 109 characters: on an 80-column screen its echo wraps; the answer is still cut out alone."""
    assert strip_prompt_and_echo(f"{STATUS_COMMAND}\r\n{printed}\r\n{PROMPT}", STATUS_COMMAND) == printed
    wrapped = f"{STATUS_COMMAND[:62]}\r\n{STATUS_COMMAND[62:]}\r\n{printed}\r\n{PROMPT}"
    assert strip_prompt_and_echo(wrapped, STATUS_COMMAND) == printed


def test_the_command_keeps_the_status_before_anything_else_runs():
    """`$?` changes with each command: the first thing STATUS_COMMAND does is keep it."""
    assert STATUS_COMMAND.startswith("e2e_status=$?;")
    assert "exit-''status-ok" in STATUS_COMMAND and "exit-''status-failed-$e2e_status" in STATUS_COMMAND


def test_the_terminal_asks_with_status_command_and_reads_with_read_exit_status():
    """The one helper all five callers use (the gate's two, the loader's, the cleanup's, the Arty load's)."""
    from e2e.terminal import WebTerminal

    term, typed = WebTerminal.__new__(WebTerminal), []
    term.run = lambda command, **_: typed.append(command) or three(EXIT_FAILED + "2")
    assert term.exit_status()[0] == 2
    assert typed == [STATUS_COMMAND]
