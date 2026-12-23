"""A tmux message in the bar's place is never gone on with (#59).

tmux paints a message where its bar is (`ESC[24;1H<text>ESC[K`), as long as its text only. When it is repainted
while a command is typed and the cursor comes back just past its end, the rest of the echo used to join the message
instead of the command.
"""

from pathlib import Path

from e2e import ocr
from e2e.terminal import JOIN_HINT, _is_status_bar, _tmuxs_own_row, strip_prompt_and_echo

BAR = "[default-30:h- 1:bash# 3:bash*".ljust(80)
PROMPT = "pi@pi-sw1-p2:~ $ "  # 17 characters: after "hostn" (columns 1-22) the cursor is at column 23
MESSAGE = "Welcome to pi-sw1-p2"  # 20 characters, columns 1-20: the cursor comes back two columns past it
CAPTURE = Path(__file__).parents[2] / "fixtures" / "terminal" / "tmux-message-on-the-bar-row-2026-12-23.bin"


def _bar():
    return f"\x1b[24;1H\x1b[30;42m{BAR}\x1b[0m"


def _typed_under_a_message(bar=True):
    """The issue's reproduction: `hostn`, the message repainted on the bar's row, the cursor back, `ame`."""
    return (
        (_bar() if bar else "")
        + f"\x1b[1;1H{PROMPT}hostn"
        + f"\x1b[24;1H\x1b[30;43m{MESSAGE}\x1b[K\x1b[0m"
        + "\x1b[1;23Hame\r\npi-sw1-p2\r\n"
        + PROMPT
    )


def test_a_message_on_the_bars_row_is_not_gone_on_with():
    text = _typed_under_a_message()
    lines = ocr.as_lines(text, 80, apart=_is_status_bar).split("\n")
    assert f"{PROMPT}hostname" in lines
    assert MESSAGE in lines  # as painted, nothing after it
    # The echo is found, so the answer follows it. The message itself is not dropped from the answer (only the bar
    # and setup-pi's hint are known by their text); it stays after the answer.
    assert strip_prompt_and_echo(text, "hostname").splitlines()[0] == "pi-sw1-p2"


def test_before_any_bar_a_message_row_is_not_known():
    """The rule needs the bar's row: with no bar seen, a short line there is gone on with as before."""
    lines = ocr.as_lines(_typed_under_a_message(bar=False), 80, apart=_is_status_bar).split("\n")
    assert f"{MESSAGE}  ame" in lines


def test_an_echo_counted_onto_the_bars_row_is_still_gone_on_with():
    """Only a line placed on the bar's row is apart: rows counted from line feeds do not follow tmux's scrolling."""
    text = (
        _bar()
        + "\x1b[H" + "\r\n" * 23 + f"{PROMPT}hostn"  # counted onto row 24, though tmux would have scrolled
        + _bar()
        + "\x1b[23;23Hame\r\npi-sw1-p2\r\n" + PROMPT
    )
    assert f"{PROMPT}hostname" in ocr.as_lines(text, 80, apart=_is_status_bar).split("\n")


def test_setup_pis_hint_is_tmuxs_own_before_any_bar():
    """The hint comes in a login's first 15 s, before a bar: known by its text, and dropped from the answer."""
    hint = (JOIN_HINT + ". Leave: Ctrl-b d. Help:").ljust(80)[:80]
    text = f"\x1b[H{PROMPT}hostn\r\n" + "\r\n" * 22 + hint + "\x1b[1;23Hame\r\npi-sw1-p2\r\n" + PROMPT
    assert _tmuxs_own_row(hint) and not _is_status_bar(hint)
    assert strip_prompt_and_echo(text, "hostname") == "pi-sw1-p2"


def test_the_recorded_tmux_message_is_not_gone_on_with():
    """A real capture: what a tmux client was sent while `hostn` was typed, `display-message` painted on the bar's
    row (columns 1-19) and the cursor came back to column 21 (see the fixture's README)."""
    text = CAPTURE.read_bytes().decode("utf-8")
    assert "\x1b[24;1HWelcome to pi-test!" in text and "\x1b[1;21H" in text
    lines = [line.rstrip("\r") for line in ocr.as_lines(text, 80, apart=_is_status_bar).split("\n")]
    assert "Welcome to pi-test!" in lines  # as painted, nothing after it
    assert any(line.startswith("pi@pi-test:~ $ hostn") for line in lines)


def test_text_coming_back_just_past_the_full_width_hint_is_not_lost_with_it():
    """The hint spans the width, so by length it "ends" at column 1 of the next row. Repainted while `one` is
    printed, and the cursor back at column 3 to finish it, the rest would join the hint, and be dropped with it, if
    the hint were not tmux's own."""
    hint = (JOIN_HINT + ". Leave: Ctrl-b d. Help:").ljust(80)[:80]
    # A bar first, so the width is known; the hint reached by line feeds, so only its text keeps it apart.
    text = _bar() + f"\x1b[H{PROMPT}ls\r\non\r\n{hint}\x1b[2;3He\r\n{PROMPT}"
    assert strip_prompt_and_echo(text, "ls") == "one"

