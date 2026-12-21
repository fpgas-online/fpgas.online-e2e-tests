"""The terminal's cut readings keep an answer that repeats the command, and rows tmux places with the cursor (#54).

strip_prompt_and_echo keeps what follows the last echo of the command. The echo test used to be a fuzzy cover
(matching runs over 75 % of the command anywhere in a line), so an answer that repeats the command's path was taken
for the echo and cut; and strip_ansi deleted cursor positioning without a line break, so rows tmux placed were glued
to the rows before them. Most tests here failed before #54's fix; those that guard what must not change (the echo
is still cut, so a needle in the command or a prompt never counts) passed before and after.
"""

import json
from pathlib import Path

import pytest

from e2e import ocr
from e2e.terminal import TerminalOutput, _echoes, strip_prompt_and_echo

PROMPT = "\x1b[32mpi@pi-sw2-p44\x1b[0m:~ $ "
PLAIN_PROMPT = "pi@pi-sw2-p44:~ $ "


def stream(command: str, *printed: str) -> str:
    """The WebSocket from the keystrokes on: the echo, what the command printed, the next prompt."""
    return "\r\n".join([command, *printed, PROMPT])


def viewport(command: str, *printed: str) -> str:
    """A screen reading: an earlier command, then this one after its prompt, then the next prompt."""
    return "\n".join([f"{PLAIN_PROMPT}true", f"{PLAIN_PROMPT}{command}", *printed, PLAIN_PROMPT])


GPIOCHIP0 = "crw-rw---- 1 root gpio 254, 0 Dec 20 10:00 /dev/gpiochip0"
UPLOADED = "-rw-r--r-- 1 pi pi 2281457 Dec 20 10:00 /home/pi/Uploads/acorn-cle-215p-sqrl_acorn.bit"
NO_SUCH = "ls: cannot access '/sys/bus/pci/devices/0001:01:00.0': No such file or directory"


def test_an_answer_that_ends_in_the_path_the_command_names_is_kept():
    command = "ls -l /dev/gpiochip0"
    assert strip_prompt_and_echo(stream(command, GPIOCHIP0), command) == GPIOCHIP0
    assert strip_prompt_and_echo(viewport(command, GPIOCHIP0), command) == GPIOCHIP0


def test_a_listing_of_a_long_uploaded_name_is_kept():
    command = "ls -l ~/Uploads/acorn-cle-215p-sqrl_acorn.bit"
    assert strip_prompt_and_echo(stream(command, UPLOADED), command) == UPLOADED
    assert strip_prompt_and_echo(viewport(command, UPLOADED), command) == UPLOADED


def test_a_no_such_file_answer_that_quotes_the_path_is_kept():
    command = "ls /sys/bus/pci/devices/0001:01:00.0"
    assert strip_prompt_and_echo(stream(command, NO_SUCH), command) == NO_SUCH


def test_an_answer_is_never_an_echo_but_the_echo_after_a_prompt_or_at_the_start_is():
    assert not _echoes(GPIOCHIP0, "ls -l /dev/gpiochip0")
    assert not _echoes(UPLOADED, "ls -l ~/Uploads/acorn-cle-215p-sqrl_acorn.bit")
    assert _echoes("ls -l /dev/gpiochip0", "ls -l /dev/gpiochip0")
    assert _echoes(f"{PLAIN_PROMPT}ls -l /dev/gpiochip0", "ls -l /dev/gpiochip0")
    assert _echoes("07:38:11 pi@pi7:~ $ hostnane", "hostname")  # OCR's misread, after a clock and a prompt
    assert _echoes("root@pi7:~# hostname", "hostname")


def test_the_answer_of_a_row_placed_by_the_cursor_is_not_glued_to_the_prompt():
    """tmux places rows with CUP; without a line break the answer, the prompt and the bar were one line."""
    raw = (
        "hostname\r\npi-sw1-p2\r\n\x1b[24;1H[default-80:h- 1:bash*\x1b[60Cpi-sw1-p2 09:58AM"
        "\x1b[23;1H09:58:07 pi@pi-sw1-p2:~ $ "
    )
    assert strip_prompt_and_echo(raw, "hostname") == "pi-sw1-p2"


def test_the_run_of_20_dec_now_agrees_on_screen_despite_ocr_reading_swi():
    """Run 50610152970: OCR read 'pi-swi-p2'. Its fallback compares the OCR reading with the WebSocket one, which
    still held the prompt and tmux's bar glued after the answer, so the two did not look alike and the test failed."""
    raw = (
        "hostname\r\npi-sw1-p2\r\n\x1b[23;1H09:58:07 pi@pi-sw1-p2:~ $ "
        "\x1b[24;1H[default-80:h- 1:bash*\x1b[70Cpi-sw1-p2 09:58AM"
    )
    out = TerminalOutput(strip_prompt_and_echo(raw, "hostname"), "pi-sw1-p2", "pi-swi-p2", raw=raw)
    shown, detail = out.shows("pi-sw1-p2")
    assert shown, detail
    assert out.lines() == ["pi-sw1-p2"]


def test_a_real_tmux_clear_leaves_nothing_but_prompts_and_the_bar():
    """Bytes tmux next-3.8 sent its client for `clear` (recorded 21 Dec 2026): redrawn prompts and the bar, placed by
    the cursor. Nothing was printed, so the reading is empty; before #54 it was the glued prompts and the bar."""
    raw = (
        "clear\r\n\x1b[1;23r\x1b[1;1H\x1b[2;23r\x1b[22S\x1b[1;1H\x1b[K\x1b[1;24r\x1b[1;1Hpi@pi-sw2-p44:~ $ "
        "\x1b[?7727h\x1b(B\x1b[m\x1b[?12l\x1b[?25h\x1b[1;1H\x1b[1;24r\x1b[1;19H\x1b[?25l\x1b[Hpi@pi-sw2-p44:~ $"
        + "\x1b[K\r\n" * 22
        + "\x1b[K\x1b[38;2;13;13;13m\x1b[48;2;154;205;50m\r\n[t] \x1b[4m0:bash*\x1b(B\x1b[m\x1b[44X\x1b[44C"
        '"desktop" 12:01 21-Dec-26'
    )
    assert strip_prompt_and_echo(raw, "clear") == ""


def test_an_echo_that_wraps_onto_the_next_row_is_still_cut():
    command = "openFPGALoader --cable libgpiod --pins 26:16:5:6 /home/pi/Uploads/acorn-cle-215p-sqrl_acorn.bit"
    screen = "\n".join(
        [f"{PLAIN_PROMPT}{command[:62]}", command[62:], "Jtag frequency : requested 6.00MHz", PLAIN_PROMPT]
    )
    assert strip_prompt_and_echo(screen, command) == "Jtag frequency : requested 6.00MHz"


def test_the_echo_is_still_cut_so_a_needle_in_the_command_does_not_count():
    """The reason the cut exists: "up" sits in the echo of `uptime -p`, the hostname in every prompt."""
    out = TerminalOutput(
        strip_prompt_and_echo(stream("uptime -p"), "uptime -p"),
        strip_prompt_and_echo(viewport("uptime -p"), "uptime -p"),
        strip_prompt_and_echo(viewport("uptime -p"), "uptime -p"),
    )
    assert out.websocket == out.clipboard == ""
    assert not out.shows("up")[0]
    assert not out.shows("pi-sw2-p44")[0]


def test_as_lines_starts_a_line_at_each_cursor_placement_and_keeps_blanks_of_a_cursor_forward():
    assert ocr.as_lines("a\x1b[2;1Hb\x1b[Hc") == "a\nb\nc"
    assert ocr.as_lines("0:bash*\x1b[3C\"desktop\"") == '0:bash*   "desktop"'
    assert ocr.as_lines("x\x1b[Cy") == "x y"


@pytest.mark.parametrize(
    ("command", "answer"),
    [("echo $?", "0"), ("echo $?", "1"), ("echo $?", "12"), ("echo $?", "127"), ("hostname", "pi"), ("wc -l f", "42")],
)
def test_a_short_answer_is_kept_and_not_joined_to_the_echo(command, answer):
    """The review of PR 58: joining the echo's row with a one- or two-character answer looked like a wrapped echo,
    so `echo $?`'s answer was cut and exit_status read nothing on every load."""
    assert strip_prompt_and_echo(stream(command, answer), command) == answer
    assert strip_prompt_and_echo(viewport(command, answer), command) == answer


BAR = "\x1b[24;1H[default-10:h- 1:bash*\x1b[60Cpi-sw1-p2 09:58AM"


def test_a_bar_repainted_while_the_command_is_typed_does_not_split_the_echo():
    """tmux repaints its bar mid-keystrokes and puts the cursor back after what was typed (row 23, column 25)."""
    typed = f"hostn{BAR}\x1b[23;25Hame\r\n"
    assert strip_prompt_and_echo(f"{typed}pi-sw1-p2\r\n{PROMPT}", "hostname") == "pi-sw1-p2"
    # Nothing printed: the bar's hostname must not become the answer.
    assert strip_prompt_and_echo(f"{typed}{PROMPT}", "hostname") == ""


def test_a_full_redraw_while_the_command_is_typed_keeps_only_this_commands_answer():
    """A redraw repaints every row, an earlier `hostname` and its answer included, then puts the cursor back."""
    redraw = (
        "\x1b[H\x1b[2J\x1b[1;1Hpi@pi-sw1-p2:~ $ hostname\x1b[2;1Hpi-sw1-p2\x1b[3;1Hpi@pi-sw1-p2:~ $ ls "
        + BAR
        + "\x1b[3;22H"
    )
    raw = f"ls {redraw}-l /dev/null\r\ncrw-rw-rw- 1 root root 1, 3 Jul  5 17:06 /dev/null\r\n{PROMPT}"
    assert strip_prompt_and_echo(raw, "ls -l /dev/null") == "crw-rw-rw- 1 root root 1, 3 Jul  5 17:06 /dev/null"


def test_an_ocr_reading_of_the_prompt_sign_as_s_is_still_an_echo():
    screen = "pi@pi-sw1-p2:~ S true\npi@pi-sw1-p2:~ S hostname\npi-swi-p2\npi@pi-sw1-p2:~ $"
    assert strip_prompt_and_echo(screen, "hostname") == "pi-swi-p2"


def test_an_echo_that_wraps_at_a_blank_is_cut_even_without_the_trailing_blank():
    command = "openFPGALoader --cable libgpiod --pins 26:16:5:6 /home/pi/Uploads/acorn-cle-215p-sqrl_acorn.bit"
    cut = command.index(" /home")
    screen = "\n".join([f"{PLAIN_PROMPT}{command[:cut]}", command[cut + 1 :], "done", PLAIN_PROMPT])
    assert strip_prompt_and_echo(screen, command) == "done"


def test_a_real_tmux_redraw_while_typing_keeps_only_this_commands_answer():
    """Recorded by the review of PR 58: tmux redrew the whole screen while `ls -l /dev/null` was typed, the long
    prompt wrapping on an 80-column screen. The cursor came back after what was typed; the rest of the command must
    join that row, or no echo is found and the whole redrawn screen is read as the answer."""
    recorded = json.loads((Path(__file__).parent / "data" / "tmux-redraw-mid-echo.json").read_text())
    assert strip_prompt_and_echo(recorded["raw"], recorded["command"]) == (
        "crw-rw-rw- 1 root root 1, 3 Jul  5 17:06 /dev/null"
    )


WIDE_BAR = "\x1b[32;1H[default] 1:bash*" + " " * (119 - 34) + "pi-sw1-p2 09:58AM"


def test_text_after_a_bar_repaint_at_column_2_is_not_put_onto_the_bar():
    """The delta review of PR 58: the bar spans the width, so by length it "ends" before column 2 or 3. Resumed
    onto, it took the rest of an answer with it when it was dropped, and a whole answer line vanished."""
    uptime = "uptime\r\n " + WIDE_BAR + "\x1b[31;2H12:00:00 up 3 days\r\n" + PROMPT
    assert strip_prompt_and_echo(uptime, "uptime") == "12:00:00 up 3 days"
    status = "echo $?\r\n1" + WIDE_BAR + "\x1b[31;2H0\r\n" + PROMPT
    assert strip_prompt_and_echo(status, "echo $?") == "10"


def test_a_wrapped_echo_whose_second_row_is_resumed_at_column_2_is_still_cut():
    bar = "\x1b[24;1H[default] 1:bash*" + " " * (80 - 34) + "pi-sw1-p2 09:58AM"
    prompt = "09:58:07 pi@pi-sw1-p2:~ $ "
    command = "openFPGALoader --cable libgpiod --pins 10:9:11:8 /home/pi/Uploads/top.bit"
    typed = 80 - len(prompt) + 1  # one character on the second row: the cursor comes back at column 2
    raw = command[:typed] + bar + "\x1b[23;2H" + command[typed:] + "\r\nwrite to flash done 1\r\n" + PROMPT
    assert strip_prompt_and_echo(raw, command) == "write to flash done 1"
