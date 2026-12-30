import base64
import json
from pathlib import Path

import pytest

from e2e.screen import ScreenMirror, replay
from e2e.terminal import (
    DEFAULT_PROMPT,
    JOIN_HINT,
    TerminalBusy,
    TerminalLost,
    TerminalNoSocket,
    TerminalNotOwn,
    TerminalOutput,
    WebTerminal,
    at_a_prompt,
    current_window,
    decode_wssh_frames,
    joined_window,
    lists_window,
    read_text_screen,
    strip_prompt_and_echo,
    text_status_row,
    window_closed,
)

# Captured off wss://ps1.fpgas.online/wssh/ws on 2026-09-12. WebSSH sends the
# server->client direction as BINARY frames of raw terminal bytes -- its own
# client does read_file_as_text(msg.data, term_write, decoder) and writes them
# straight to xterm. Only the client->server direction is JSON.
REAL_FRAME = b"Linux pi2 6.12.75+rpt-rpi-v7 #1 SMP Raspbian 1:6.12.75-1+rpt1 (2026-03-11) armv7l\r\n"


def test_decode_wssh_frames_decodes_the_binary_frames_webssh_really_sends():
    assert decode_wssh_frames([REAL_FRAME]) == REAL_FRAME.decode()


def test_decode_wssh_frames_concatenates_in_order():
    assert decode_wssh_frames([b"hel", b"lo\r\n"]) == "hello\r\n"


def test_decode_wssh_frames_accepts_text_frames_too():
    assert decode_wssh_frames([b"a", "b"]) == "ab"


def test_decode_wssh_frames_does_not_raise_on_undecodable_bytes():
    """A frame can split a multi-byte character; losing one glyph beats an exception."""
    assert "ok" in decode_wssh_frames([b"\xff\xfeok"])


def test_strip_prompt_and_echo_removes_the_typed_command_and_the_trailing_prompt():
    raw = "cat /proc/uptime\r\n812.34 1600.11\r\npi@pi-sw2-p16:~ $ "
    assert strip_prompt_and_echo(raw, "cat /proc/uptime") == "812.34 1600.11"


def test_output_shows_a_needle_present_in_all_three_readings():
    out = TerminalOutput(
        websocket="total 2192119 top.bit",
        clipboard="total 2192119 top.bit",
        ocr_text="total 2l92ll9 top.bit",
    )
    shown, detail = out.shows("top.bit")
    assert shown, detail


def test_output_does_not_show_a_needle_missing_from_the_clipboard():
    out = TerminalOutput(
        websocket="total 2192119 top.bit",
        clipboard="",
        ocr_text="total 2192119 top.bit",
    )
    shown, detail = out.shows("top.bit")
    assert not shown
    assert "clipboard" in detail


def test_output_accepts_ocr_that_merely_resembles_the_websocket_text():
    """OCR mangles letters; the reading must still be recognisable, not exact."""
    out = TerminalOutput(
        websocket="Arty pmod wire test passed",
        clipboard="Arty pmod wire test passed",
        ocr_text="Arty pmod wlre test passed",
    )
    shown, detail = out.shows("wire test passed")
    assert shown, detail


def test_output_text_prefers_the_websocket_reading():
    out = TerminalOutput(websocket="a", clipboard="b", ocr_text="c")
    assert out.text == "a"


def test_ansi_sequences_do_not_hide_a_needle():
    out = TerminalOutput(
        websocket="\x1b[0;32mpi@host\x1b[0m:~ $ done",
        clipboard="pi@host:~ $ done",
        ocr_text="pi@host:~ $ done",
    )
    shown, _ = out.shows("done")
    assert shown


@pytest.mark.parametrize("needle", ["", "   "])
def test_shows_rejects_an_empty_needle(needle):
    out = TerminalOutput(websocket="x", clipboard="x", ocr_text="x")
    with pytest.raises(ValueError):
        out.shows(needle)


class _FakeKeyboard:
    def __init__(self):
        self.pressed = []

    def press(self, key):
        self.pressed.append(key)

    def type(self, text):
        self.pressed.append(text)


class _FakePage:
    """Just enough page for wait_for_prompt, and a keyboard that records abuse."""

    def __init__(self):
        self.keyboard = _FakeKeyboard()
        self.clicks = []

    def click(self, selector):
        self.clicks.append(selector)

    def wait_for_timeout(self, _ms):
        pass


def _mirror(screen: str, bar: str | None = None, cols: int = 80, rows: int = 24, paint: str = "30;42") -> ScreenMirror:
    """A terminal showing `screen`, the cursor where its text ends, and tmux's bar on the last row.

    The bar is drawn the way tmux draws it: the cursor saved, moved to the
    last row, the whole row painted in the status style (setup-pi's black on
    green; a message is black on yellow, paint="30;43"), the cursor restored.
    paint="" writes the same text unpainted.
    """
    mirror = ScreenMirror(cols, rows)
    mirror.received(screen.replace("\n", "\r\n"))
    if bar is not None:
        style = f"\x1b[{paint}m" if paint else ""
        mirror.received(f"\x1b7\x1b[{rows};1H{style}{bar.ljust(cols)[:cols]}\x1b[0m\x1b8")
    return mirror


def _terminal(page, frames, screen, bar=None):
    term = WebTerminal.__new__(WebTerminal)
    term.frame_selector = "#wssh_if"
    term.prompt = DEFAULT_PROMPT
    term._frames = list(frames)
    term.page = page
    term._mirror = _mirror(screen, bar)
    term._logins = 1
    # What its connection showed of its window (#74): with a bar, setup-pi's login, whose join hint came;
    # without one, no tmux. Either is the login's own window.
    term._seen = {"opened": 0.0, "hint": bar is not None, "tmux": bar is not None, "tail": ""}
    return term


PROMPT = "03:26:04 pi@pi7:~ $ "
# setup-pi's bar for a login's session: status-left "[default-10] " cut to 10 columns, the windows, host and clock.
BAR = "[default-10:h- 1:bash*                                pi-sw2-p46 10:50PM"


def test_wait_for_prompt_reads_the_whole_screen_not_only_new_bytes():
    """A shell already at a prompt has nothing left to say.

    After reset(), or after navigating back, the prompt was printed before
    the byte buffer started and the only new bytes are tmux repainting its
    status bar; the mirrored screen still has the prompt, as the page does.
    """
    term = _terminal(_FakePage(), frames=[], screen=PROMPT, bar=BAR)

    term.wait_for_prompt(timeout=2.0)


def test_wait_for_prompt_never_types_into_a_shared_session():
    """Pressing Enter to make an idle shell print a prompt would submit whatever another person has half-typed."""
    page = _FakePage()
    term = _terminal(page, frames=[], screen="")

    with pytest.raises(TimeoutError):
        term.wait_for_prompt(timeout=0.5)

    assert page.keyboard.pressed == []


def test_wait_for_prompt_timeout_quotes_the_screen():
    """A person reporting a dead terminal says what it showed them."""
    term = _terminal(_FakePage(), frames=[], screen="socket closed.")

    with pytest.raises(TimeoutError, match="socket closed."):
        term.wait_for_prompt(timeout=0.5)


def test_reconnect_clicks_reset_ssh_again_while_webssh_shows_its_login_form():
    """After a power cycle the Pi is still booting, so the first click fails.

    WebSSH falls back to a blank login form when auto-connect fails and then
    sits there. That means "not yet", not "broken" -- the same click works
    immediately on a healthy board -- so a person waits and clicks again.
    """
    page = _FakePage()
    term = _terminal(page, frames=[], screen="")
    term.wait_for_prompt = lambda timeout=60.0: None

    attempts = []

    def not_yet(timeout=60.0):
        attempts.append(timeout)
        if len(attempts) < 3:
            raise TimeoutError("no terminal; the iframe reads 'Hostname Port Username Password ... Connect'")

    term.wait_for_terminal = not_yet
    term.reconnect(timeout=60.0, attempt=1.0)

    assert page.clicks == ["#wssh-connect"] * 3


def test_reconnect_gives_up_with_what_the_iframe_was_showing():
    page = _FakePage()
    term = _terminal(page, frames=[], screen="")

    def never(timeout=60.0):
        raise TimeoutError("no terminal; the iframe reads 'Hostname Port Username Password ... Connect'")

    term.wait_for_terminal = never
    with pytest.raises(TimeoutError) as caught:
        term.reconnect(timeout=2.0, attempt=0.5)

    assert "Hostname" in str(caught.value)


def test_wait_until_usable_tries_again_when_the_channel_closes_after_connecting():
    """Captured from ps1 pi7 after a real power cycle on 2026-09-13.

    WebSSH connected, drew a prompt, and the channel closed moments later --
    sshd accepts before the login wrapper can attach to the shared tmux
    session. The iframe was left showing its login form and "chan closed".
    """
    page = _FakePage()
    term = _terminal(page, frames=[], screen="")
    term.reconnect = lambda timeout=60.0: None

    tries = []

    def flaky_run(command, timeout=30.0):
        tries.append(command)
        if len(tries) < 3:
            raise TimeoutError("no terminal; the iframe reads '... Connect Reset\\nchan closed'")

    term.run = flaky_run
    term.wait_until_usable(timeout=60.0, settle=0.01)

    assert tries == ["true"] * 3


# The whole viewport as the clipboard and OCR readings see it: an earlier
# prompt, an earlier command, and then the one just typed. Cutting at the
# first echo would leave "pi7" from the prompts in the reading; cutting at the
# last leaves only what `hostname` printed.
VIEWPORT = (
    "07:38:03 pi@pi7:~ $ uptime -p\n"
    "up 3 days, 2 hours\n"
    "07:38:10 pi@pi7:~ $ hostname\n"
    "pi7\n"
    "07:38:11 pi@pi7:~ $ "
)


def test_strip_prompt_and_echo_cuts_at_the_last_echo_of_the_command():
    assert strip_prompt_and_echo(VIEWPORT, "hostname") == "pi7"


def test_strip_prompt_and_echo_accepts_an_ocr_misread_of_the_echo():
    misread = VIEWPORT.replace("$ hostname", "$ hostnane")
    assert strip_prompt_and_echo(misread, "hostname") == "pi7"


def test_strip_prompt_and_echo_does_not_take_a_short_word_as_the_echo():
    """A two-letter command must match exactly; fuzzy matching would find it everywhere."""
    text = "pi@pi7:~ $ ls\nfoo\npi@pi7:~ $ "
    assert strip_prompt_and_echo(text, "ls") == "foo"


def test_a_needle_that_only_sits_in_the_prompt_is_not_shown():
    """The hostname is in every prompt. Sliced readings make that count for nothing."""
    out = TerminalOutput(
        websocket=strip_prompt_and_echo("pi@pi7:~ $ true\npi@pi7:~ $ ", "true"),
        clipboard=strip_prompt_and_echo("pi@pi7:~ $ true\npi@pi7:~ $ ", "true"),
        ocr_text=strip_prompt_and_echo("pi@pi7:~ $ true\npi@pi7:~ $ ", "true"),
    )
    shown, _ = out.shows("pi7")
    assert not shown


def test_output_lines_are_the_websocket_reading_line_by_line():
    assert TerminalOutput("pi7\r\n", "pi7", "pi7").lines() == ["pi7"]


# -- refusing to type into a terminal someone is using ------------------------


class _RespondingKeyboard(_FakeKeyboard):
    """Records keystrokes; Enter makes the shell answer, as a real one would."""

    def __init__(self, term):
        super().__init__()
        self.term = term

    def press(self, key):
        super().press(key)
        if key == "Enter":
            self.term._frames.append(b"hostname\r\npi7\r\n03:30:00 pi@pi7:~ $ ")


def _ready_terminal(screen, bar=BAR):
    page = _FakePage()
    term = _terminal(page, frames=[], screen=screen, bar=bar)
    page.keyboard = _RespondingKeyboard(term)
    term.wait_for_terminal = lambda timeout=60.0: None
    term._focus = lambda: None
    term._copy_visible = lambda: "pi7"
    term._ocr_visible = lambda **_: "hostname\npi7\n03:30:00 pi@pi7:~ $"
    return page, term


def test_run_types_and_presses_enter_when_the_prompt_line_is_empty():
    page, term = _ready_terminal(PROMPT)

    out = term.run("hostname", settle=0)

    assert page.keyboard.pressed == ["hostname", "Enter"]
    assert out.websocket == "pi7"


def test_run_keeps_the_whole_stream_uncut_as_raw():
    _, term = _ready_terminal(PROMPT)

    out = term.run("hostname", settle=0)

    assert out.raw == "hostname\r\npi7\r\n03:30:00 pi@pi7:~ $ "


def test_run_reads_the_output_without_tmuxs_status_line():
    """Run 50147217551: the bar under the prompt kept the prompt and the bar in the screen readings.

    OCR read pi-sw1-p2 as pi-swi-p2, which looks like the WebSocket's pi-sw1-p2
    only once the reading is the output alone.
    """
    page, term = _ready_terminal(PROMPT)
    term._copy_visible = lambda: "hostname\npi-sw1-p2\n20:15:30 pi@pi-sw1-p2:~ $\n\n\n" + BAR
    seen = "hostname\npi-swi-p2\n\n20:15:30 pi@pi-swi-p2:~ $\n\n[detault-20:h- 1:bash* pi-swi-p2 08:15pm"
    term._ocr_visible = lambda **_: seen
    page.keyboard = _RespondingKeyboard(term)
    page.keyboard.press = lambda key: term._frames.append(b"hostname\r\npi-sw1-p2\r\n20:15:30 pi@pi-sw1-p2:~ $ ")

    out = term.run("hostname", settle=0)

    assert (out.clipboard, out.ocr_text) == ("pi-sw1-p2", "pi-swi-p2")
    assert out.shows("pi-sw1-p2")[0]


def test_without_tmux_the_last_row_of_a_reading_is_kept():
    page, term = _ready_terminal(PROMPT, bar=None)
    term._ocr_visible = lambda **_: "hostname\npi7\n03:30:00 pi@pi7:~ $"

    assert term.run("hostname", settle=0).ocr_text == "pi7"


def test_run_types_nothing_when_someone_has_a_half_typed_command_on_the_line():
    """Without the guard `type` appends to the line and Enter runs the visitor's command plus ours."""
    page, term = _ready_terminal("03:26:04 pi@pi7:~/Demos $ sudo apt install pipx")

    with pytest.raises(TerminalBusy) as caught:
        term.run("hostname", settle=0)

    assert "'sudo apt install pipx'" in str(caught.value)
    assert page.keyboard.pressed == []


def test_run_types_nothing_and_fails_when_no_prompt_line_is_visible():
    """No prompt at all is a dead terminal, not a visitor: a failure quoting the screen."""
    page, term = _ready_terminal("Reading package lists...\nBuilding dependency tree...")

    with pytest.raises(TerminalLost, match="Building dependency tree") as caught:
        term.run("hostname", settle=0)

    assert not isinstance(caught.value, TerminalBusy)
    assert page.keyboard.pressed == []


def test_a_prompt_seen_moments_ago_that_is_then_gone_is_a_failure_not_a_skip():
    page, term = _ready_terminal(PROMPT)
    term.wait_for_prompt(timeout=2.0)  # the prompt is there

    term._mirror = _mirror("Authentication failed.")  # and then it is not

    with pytest.raises(TerminalLost, match="Authentication failed"):
        term.run("hostname", settle=0)
    assert page.keyboard.pressed == []


def test_run_focuses_the_terminal_before_looking_and_looks_before_typing():
    page, term = _ready_terminal(PROMPT)
    order = []
    look = term.text_screen
    term._focus = lambda: order.append("focus")
    term.text_screen = lambda: order.append("look") or look()
    page.keyboard.type = lambda text: order.append("type")

    term.run("hostname", settle=0)

    assert order[:3] == ["focus", "look", "type"]


def test_wait_for_prompt_says_busy_when_the_only_prompt_line_has_text_after_it():
    page = _FakePage()
    term = _terminal(page, frames=[], screen=PROMPT + "sudo apt install pipx", bar=BAR)

    with pytest.raises(TerminalBusy, match="a visitor is using the terminal: 'sudo apt install pipx'"):
        term.wait_for_prompt(timeout=0.5)
    assert page.keyboard.pressed == []


def test_wait_for_prompt_with_no_prompt_line_at_all_is_still_a_timeout():
    """Dead stays a failure exactly as before."""
    term = _terminal(_FakePage(), frames=[], screen="Authentication failed.")

    with pytest.raises(TimeoutError) as caught:
        term.wait_for_prompt(timeout=0.5)
    assert not isinstance(caught.value, TerminalBusy)


def test_exit_status_is_refused_too_when_the_line_is_not_empty():
    page, term = _ready_terminal(PROMPT + "ls -l")

    with pytest.raises(TerminalBusy):
        term.exit_status()

    assert page.keyboard.pressed == []


# -- reading the shell's line from the terminal's text ------------------------


@pytest.mark.parametrize("bar", [None, BAR], ids=["no tmux", "under tmux"])
@pytest.mark.parametrize(
    ("screen", "state"),
    [
        # free: the cursor right after a prompt, nothing typed, nothing under it
        (PROMPT, "free"),
        ("03:26:04 pi@pi7:~ $", "free"),
        ("03:26:04 pi@pi7:~ # ", "free"),
        ("03:24:27 pi@pi7:~ $ echo hi\nhi\n" + PROMPT, "free"),
        # anything typed is a visitor's, one character or a bracket pair alike: the text is exact
        (PROMPT + "|", "busy"),
        (PROMPT + "l", "busy"),
        (PROMPT + "[]", "busy"),
        (PROMPT + "echo $HOME", "busy"),
        (PROMPT + "abc\x1b[3D", "busy"),  # typed, then the cursor moved back to the start of it
        ("03:24:27 pi@pi7:~ $\n03:26:04 pi@pi7:~ $ vi x", "busy"),
        ("\x1b[32mpi@pi7\x1b[m:~ $ \x1b[Kls", "busy"),
        # a command typed on the line that is running: its output is under it
        (PROMPT + "sleep 99\nstill going", "busy"),
        (PROMPT + "sudo apt install pipx\nReading package lists...", "busy"),
        # a broken board never reads as a visitor
        (PROMPT + "\nConnection to pi7 closed.", "broken"),
        (PROMPT + "ls\nbash: /usr/bin/ls: Stale file handle", "broken"),
        (PROMPT + "\nBroadcast message from root@pi7 (Sun 2026-10-04 22:00):\nThe system is going down", "broken"),
        (PROMPT + "\n[  123.456789] mmc0: error -110 whilst initialising SD card", "broken"),
        (PROMPT + "\ntouch: cannot touch 'x': Read-only file system", "broken"),
        (PROMPT + "apt install x\nE: Failed to fetch http://x  Read-only file system", "broken"),
        # anything else under an empty prompt is unrecognised: when in doubt, not a visitor
        (PROMPT + "\n>>> import os", "unknown"),
        (PROMPT + "\n", "unknown"),  # the cursor below an empty prompt
        (PROMPT + "\x1b[4D", "unknown"),  # the cursor back inside the prompt: not where a shell waits
        # no prompt line at all
        ("no prompt here", "none"),
        (">>> import os", "none"),
        ("", "none"),
        ("\x1b[2;1H" + PROMPT + "\x1b[1;1H", "none"),  # a prompt drawn, the cursor above it
    ],
)
def test_read_text_screen_state(screen, state, bar):
    assert read_text_screen(_mirror(screen, bar).text()).state == state


def test_the_read_quotes_what_it_judged():
    line = read_text_screen(_mirror(PROMPT + "sudo apt install pipx", BAR).text())
    assert line.state == "busy" and line.text == "sudo apt install pipx"


def test_tmuxs_status_line_is_known_by_its_paint_not_its_text():
    """The bar's very text, written on the last row without tmux's colours, is text under the prompt."""
    assert read_text_screen(_mirror(PROMPT, BAR).text()).state == "free"
    assert read_text_screen(_mirror(PROMPT, BAR, paint="").text()).state == "unknown"


def test_a_message_in_the_bars_place_is_tmuxs_status_line_too():
    """setup-pi shows its hint for 15 s after a login joins, in yellow where the bar is."""
    hint = "Shared session: everybody on this board sees this window. Leave: Ctrl-b d."
    screen = _mirror(PROMPT, hint, paint="30;43").text()
    assert read_text_screen(screen).state == "free"
    assert text_status_row(screen) is not None and current_window(text_status_row(screen)) is None


def test_a_painted_row_with_text_under_it_is_not_tmuxs_status_line():
    """tmux's status line is the lowest row that holds anything; a painted row above other text is not it (#57)."""
    mirror = _mirror(PROMPT)
    mirror.received(f"\x1b7\x1b[23;1H\x1b[30;42m{BAR.ljust(80)}\x1b[0m\x1b[24;1Hsomething under it\x1b8")
    assert mirror.text().status_row is None
    assert read_text_screen(mirror.text()).state == "unknown"


def test_a_status_line_with_no_prompt_above_it_is_not_a_shell():
    page, term = _ready_terminal("")

    assert read_text_screen(term.text_screen()).state == "none"
    with pytest.raises(TerminalLost):
        term.run("hostname", settle=0)
    assert page.keyboard.pressed == []


@pytest.mark.parametrize(
    "row",
    [
        "Connection to pi closed at 10:50",
        "Broadcast message from root@pi7 (Sun 2026-10-04 22:00): the system is going down at 22:50",
        "[  123.456789] eth0: link is down 10:50",
    ],
)
def test_run_types_nothing_and_fails_for_a_fault_under_the_prompt(row):
    page, term = _ready_terminal(PROMPT + "\n" + row)

    with pytest.raises(TerminalLost) as caught:
        term.run("hostname", settle=0)

    assert not isinstance(caught.value, TerminalBusy)
    assert page.keyboard.pressed == []


def test_the_busy_reason_quotes_the_screen_it_was_judged_from():
    page, term = _ready_terminal(PROMPT + "sudo apt install pipx")

    with pytest.raises(TerminalBusy) as caught:
        term.run("hostname", settle=0)

    assert "the screen reads" in str(caught.value) and "pi-sw2-p46" in str(caught.value)
    assert page.keyboard.pressed == []


CROPPED_AT_3 = (
    "[default-10:h  1:sleep# 2:sleep# 3:sleep* 4:sleep# 5:sleep#"
    " 6:sleep# 7:sleep# 8:sleep# 9:sleep# 10:sle>desktop 06:57AM"
)
CROPPED_AT_15 = (
    "[default-1< 11:sleep# 12:sleep# 13:sleep# 14:sleep# 15:sleep*"
    " 16:sleep# 17:sleep# 18:sleep# 19:sleep# >desktop 06:57AM"
)
CROPPED_AT_29 = (
    "[default-1<p# 21:sleep# 22:sleep# 23:sleep# 24:sleep# 25:sleep#"
    " 26:sleep# 27:sleep# 28:sleep# 29:sleep*desktop 06:57AM"
)
AFTER_CLOSING_29 = (
    "[default-10:h* 1:sleep# 2:sleep# 3:sleep# 4:sleep# 5:sleep#"
    " 6:sleep# 7:sleep# 8:sleep# 9:sleep# 10:sle>desktop 06:57AM"
)


@pytest.mark.parametrize(
    ("bar", "current", "listed", "not_listed"),
    [
        # status-left "[default-10] " cut to 10 columns runs into the window list: "[default-1" + "0:h-"
        ("[default-10:h- 1:bash*      pi-sw2-p46 10:50PM", "1", ["0", "1"], ["10", "2"]),
        ("[default-30:h- 1:bash# 2:bash# 3:bash*      pi-sw2-p46 07:54pm", "3", ["0", "1", "2", "3"], ["30"]),
        ("[default-30:h* 1:bash# 2:bash#      pi-sw2-p46 07:54pm", "0", ["0", "1", "2"], ["3", "30"]),
        ("[3] 0:h- 1:bash*      pi7 10:50PM", "1", ["0", "1"], ["3"]),
        ("[main] 0:h 1:bash*      pi7 10:50PM", "1", ["0", "1"], ["2"]),
        ("[default] 0:h* 1:bash      pi7 10:50PM", "0", ["0", "1"], ["2"]),
        ("Shared session: everybody on this board sees this window.", None, [], ["0", "1"]),
        # tmux next-3.8's own bars with setup-pi's tmux.conf, 30 windows at 119 columns, read through the mirror:
        # a window with no flag leaves two spaces; a list too long is cropped, marked "<" and ">"
        (CROPPED_AT_3, "3", [str(i) for i in range(11)], ["11", "06"]),
        (CROPPED_AT_15, "15", [str(i) for i in range(11, 20)], ["10", "20"]),
        (CROPPED_AT_29, "29", [str(i) for i in range(21, 30)], ["20", "2"]),
        # a visitor's window named with a "*": the flags tell; when they cannot, no answer
        ("[default-10:h- 1:x*y 3:bash*      pi7 10:50PM", "3", ["0", "1", "3"], ["10"]),
        ("[default-10:h- 1:x* 3:bash*      pi7 10:50PM", None, ["0", "1", "3"], []),
    ],
)
def test_the_bars_windows(bar, current, listed, not_listed):
    assert current_window(bar) == current
    assert all(lists_window(bar, index) for index in listed)
    assert not any(lists_window(bar, index) for index in not_listed)


@pytest.mark.parametrize(
    ("after", "window", "closed"),
    [
        # window 29 closed: the bar is cropped again around window 0, which tmux shows the login
        (AFTER_CLOSING_29, "29", True),
        ("[default-30:h* 1:bash# 2:bash#      pi-sw2-p46 07:54pm", "3", True),
        # still current: not closed, whatever the list
        (CROPPED_AT_29, "29", False),
        # another window current, ours still listed (or its index already a new login's): not certain
        ("[default-30:h* 1:bash# 2:bash# 3:bash#      pi-sw2-p46 07:54pm", "3", False),
        # cropped out of view with ours still current is impossible; out of view and not current is gone
        (CROPPED_AT_15, "29", True),
        # setup-pi's hint in the bar's place: no current window, so nothing is known
        ("Shared session: everybody on this board sees this window.", "3", False),
    ],
)
def test_a_window_is_closed_when_the_session_left_it_and_the_bar_does_not_list_it(after, window, closed):
    assert window_closed(after, window) is closed


# -- a real session: acorn-willow's web terminal, recorded on 18 Dec 2026 --------
#
# Both directions of the board page's WebSocket, recorded in real Chrome on
# the board labelled acorn-willow at welland (a Pi 5, pi-sw2-p46 at the time),
# while the page logged in, `hostname` was typed, then the guarded exit. The
# bytes before tmux took the screen (the login banner, with the previous
# login's address and the NFS mounts) are cut off; tmux redraws everything.

RECORDING = Path(__file__).parent / "data" / "web-terminal-tmux-acorn-willow.jsonl"
EVENTS = [json.loads(line) for line in RECORDING.read_text().splitlines()]


def _keystroke(data, after=0):
    """The index of the first keystroke `data` the page sent, from event `after` on."""
    return next(
        i
        for i, event in enumerate(EVENTS)
        if i >= after and event["dir"] == "sent" and json.loads(event["text"]).get("data") == data
    )


BEFORE_HOSTNAME = _keystroke("h")
BEFORE_LEAVE = _keystroke("i", BEFORE_HOSTNAME)


def _first_screen(upto, check):
    """The first screen, replaying events one at a time up to `upto`, for which `check` holds."""
    for n in range(1, upto + 1):
        screen = replay(EVENTS[:n]).text()
        if check(screen):
            return screen
    raise AssertionError("no such screen in the recording")


def test_the_recording_holds_only_tmuxs_session():
    received = [base64.b64decode(e["b64"]) for e in EVENTS if e["dir"] == "recv"]
    assert received[0].startswith(b"\x1b[?1049h")  # tmux taking the screen is the first byte
    assert not any(b"Last login" in data for data in received)


def test_the_recorded_login_is_free_with_its_own_window_current():
    screen = replay(EVENTS[:BEFORE_HOSTNAME]).text()

    assert len(screen.rows) == 32 and len(screen.rows[0]) <= 119  # the size the page asked for
    assert read_text_screen(screen).state == "free"
    assert current_window(text_status_row(screen)) == "3"


def _hint_and_prompt(screen):
    """setup-pi's hint in the bar's place, and the login's prompt drawn above it (tmux draws the hint first)."""
    status = text_status_row(screen)
    return status is not None and status.startswith("Shared session:") and any("pi@" in row for row in screen.rows)


def test_while_setup_pis_hint_shows_the_line_is_free_but_no_window_is_named():
    screen = _first_screen(BEFORE_HOSTNAME, _hint_and_prompt)

    assert text_status_row(screen).startswith("Shared session:")
    assert current_window(text_status_row(screen)) is None
    assert read_text_screen(screen).state == "free"


def test_a_half_typed_command_in_the_recording_is_busy():
    screen = _first_screen(BEFORE_LEAVE, lambda s: read_text_screen(s).text == "host")

    assert read_text_screen(screen).state == "busy"


def test_the_recorded_hostname_came_back_to_a_free_line():
    screen = replay(EVENTS[:BEFORE_LEAVE]).text()

    assert "pi-sw2-p46" in [row.strip() for row in screen.rows]
    assert read_text_screen(screen).state == "free"


def test_after_the_recorded_leave_its_window_is_gone_from_the_bar():
    screen = replay(EVENTS).text()
    bar = text_status_row(screen)

    assert current_window(bar) == "0"  # tmux shows the login the help window
    assert not lists_window(bar, "3")
    assert lists_window(bar, "1") and lists_window(bar, "2")  # other logins' windows are not touched


def test_the_help_window_shown_after_leaving_is_no_shell_to_type_in():
    """A status line and no prompt above it: nothing is typed."""
    page, term = _ready_terminal("")
    term._mirror = replay(EVENTS)

    assert read_text_screen(term.text_screen()).state == "none"
    with pytest.raises(TerminalLost):
        term.run("hostname", settle=0)
    assert page.keyboard.pressed == []


def test_run_types_on_the_recorded_login():
    page, term = _ready_terminal("")
    term._mirror = replay(EVENTS[:BEFORE_HOSTNAME])

    term.run("hostname", settle=0)

    assert page.keyboard.pressed == ["hostname", "Enter"]


# -- a closed connection ------------------------------------------------------

# How a setup-pi login starts on an 80x24 terminal: tmux takes the alternate screen and paints the join hint in
# the bar's place, black on yellow, as in the recorded welland session (events 1 and 5).
HINT_TEXT = "Shared session: everybody on this board sees this window. Leave: Ctrl-b d."
HINT_FRAME = f"\x1b[?1049h\x1b[H\x1b[2J\x1b7\x1b[24;1H\x1b[30;43m{HINT_TEXT.ljust(80)}\x1b[0m\x1b8".encode()


class _FakeSocket:
    def __init__(self, url="wss://welland.fpgas.online/wssh/ws?id=1", closed=False):
        self.url = url
        self.closed = closed
        self.handlers = {}

    def on(self, event, handler):
        self.handlers[event] = handler

    def is_closed(self):
        return self.closed


class _PageWithSockets(_FakePage):
    def on(self, event, handler):
        assert event == "websocket"
        self.open_socket = handler


def _attached_terminal(screen, *sockets):
    _page, term = _ready_terminal(screen)
    term.page = _PageWithSockets()
    term.page.keyboard = _page.keyboard
    term._mirror, term._logins = None, 0
    term.attach()
    for socket in sockets:
        term.page.open_socket(socket)
        if "framereceived" in socket.handlers:  # the terminal's own connection (not another socket of the page)
            socket.handlers["framereceived"](HINT_FRAME)  # setup-pi's login: its join hint comes first (#74)
    term._mirror = _mirror(screen, BAR)  # what the newest connection shows
    return term


def test_attach_mirrors_the_screen_at_the_size_the_page_sent():
    page = _PageWithSockets()
    term = WebTerminal(page)
    term.attach()
    socket = _FakeSocket()
    page.open_socket(socket)

    socket.handlers["framereceived"](b"03:26:04 pi@pi7:~ $ ")
    socket.handlers["framesent"]('{"resize": [119, 32]}')
    socket.handlers["framesent"]('{"data": "h"}')  # a keystroke changes nothing until it is echoed

    screen = term.text_screen()
    assert len(screen.rows) == 32
    assert read_text_screen(screen).state == "free"
    assert term._frames == [b"03:26:04 pi@pi7:~ $ "]


def test_each_connection_gets_a_screen_of_its_own():
    page = _PageWithSockets()
    term = WebTerminal(page)
    term.attach()
    old, new = _FakeSocket(closed=True), _FakeSocket()
    page.open_socket(old)
    old.handlers["framereceived"](b"03:26:04 pi@pi7:~ $ sudo apt install pipx")
    page.open_socket(new)
    new.handlers["framereceived"](b"03:30:00 pi@pi7:~ $ ")

    assert read_text_screen(term.text_screen()).state == "free"
    assert term._logins == 2


@pytest.mark.parametrize("left_on_the_line", ["sudo apt install pipx", ""])
def test_text_left_on_a_dead_terminal_is_a_failure_not_a_visitor(left_on_the_line):
    term = _attached_terminal(PROMPT + left_on_the_line, _FakeSocket(closed=True))

    with pytest.raises(TerminalLost, match="connection is closed.*still shows '03:26:04"):
        term.run("hostname", settle=0)
    assert term.page.keyboard.pressed == []


def test_only_the_newest_connection_counts():
    """"Reconnect the terminal" closes the old connection and opens a new one."""
    term = _attached_terminal(PROMPT + "sudo apt install pipx", _FakeSocket(closed=True), _FakeSocket())

    with pytest.raises(TerminalBusy):
        term.run("hostname", settle=0)


def test_another_websocket_of_the_page_is_not_the_terminals():
    screen = PROMPT + "sudo apt install pipx"
    term = _attached_terminal(screen, _FakeSocket(), _FakeSocket("wss://welland.fpgas.online/ws/poe", closed=True))

    with pytest.raises(TerminalBusy):
        term.run("hostname", settle=0)


def test_waiting_for_a_prompt_on_a_dead_terminal_is_a_timeout_not_a_visitor():
    term = _attached_terminal(PROMPT + "sudo apt install pipx", _FakeSocket(closed=True))

    with pytest.raises(TimeoutError, match="connection is closed"):
        term.wait_for_prompt(timeout=0.5)


def test_reset_forgets_the_old_connection_and_its_screen():
    """After navigating back, the old connection is closed but the terminal is not dead."""
    term = _attached_terminal(PROMPT + "sudo apt install pipx", _FakeSocket(closed=True))

    term.reset()

    assert term._socket is None and term._mirror is None
    assert read_text_screen(term.text_screen()).state == "none"


def test_reconnect_forgets_the_old_connection_and_its_screen_before_clicking():
    """'Reconnect the terminal' closes the old connection; only one opened by the click may count, nor may its old
    screen."""
    term = _attached_terminal(PROMPT, _FakeSocket(closed=True))
    term.wait_for_prompt = lambda timeout=60.0: None
    seen_at_click = []
    term.page.click = lambda selector: seen_at_click.append((term._socket, term._mirror))

    term.reconnect(timeout=10.0, attempt=1.0)

    assert seen_at_click == [(None, None)]
    assert not term._connection_closed()


def test_a_connection_opened_by_the_click_is_kept():
    term = _attached_terminal(PROMPT, _FakeSocket(closed=True))
    term.wait_for_prompt = lambda timeout=60.0: None
    new = _FakeSocket(closed=True)
    term.page.click = lambda selector: term.page.open_socket(new)

    term.reconnect(timeout=10.0, attempt=1.0)

    assert term._socket is new and term._connection_closed()


def test_reset_keeps_a_connection_the_page_already_opened_again():
    new = _FakeSocket()
    term = _attached_terminal(PROMPT, _FakeSocket(closed=True), new)

    term.reset()

    assert term._socket is new


# -- leaving the terminal: the login's tmux window must not stay behind --


class _AnsweringKeyboard(_FakeKeyboard):
    """Records keystrokes; Enter makes the board answer: with `answer`, or with the recorded events."""

    def __init__(self, term, answer=b"", events=()):
        super().__init__()
        self.term, self.answer, self.events = term, answer, events

    def press(self, key):
        super().press(key)
        if key != "Enter":
            return
        received = [self.answer] if self.answer else []
        received += [base64.b64decode(e["b64"]) for e in self.events if e["dir"] == "recv"]
        for data in received:
            self.term._frames.append(data)
            self.term._mirror.received(data)


def _leaving_terminal(mirror, answer=b"", events=(), closed=False):
    page, term = _ready_terminal("")
    term._mirror = mirror
    page.keyboard = _AnsweringKeyboard(term, answer, events)
    term._connection_closed = lambda: closed and bool(page.keyboard.pressed)
    return page, term


def test_leave_closes_the_logins_window_and_sees_it_gone():
    """The recorded session: the guarded exit typed, and tmux's bar no longer lists window 3."""
    page, term = _leaving_terminal(replay(EVENTS[:BEFORE_LEAVE]), events=EVENTS[BEFORE_LEAVE:])

    leaving = term.leave(wait=2)

    assert page.keyboard.pressed == [WebTerminal.LEAVE_COMMAND, "Enter"]
    assert leaving.closed, leaving.said
    assert leaving.said.startswith("closed window 3; tmux's bar now reads '[default-30:h* 1:bash# 2:bash#")


def test_leave_keeps_a_shell_that_is_not_its_own_window_and_says_so():
    """The command's own echo carries the marker split by quotes; only the printed line counts."""
    echo = (WebTerminal.LEAVE_COMMAND + "\r\n").encode()
    page, term = _leaving_terminal(_mirror(PROMPT, BAR), answer=echo + b"e2e-kept-its-shell\r\n03:30:00 pi@pi7:~ $ ")

    leaving = term.leave(wait=2)

    assert not leaving.closed
    assert leaving.said.startswith("kept window 1")
    assert WebTerminal.LEAVE_KEPT not in WebTerminal.LEAVE_COMMAND


def test_leave_does_not_take_the_echo_for_a_window_closed():
    page, term = _leaving_terminal(_mirror(PROMPT, BAR), answer=(WebTerminal.LEAVE_COMMAND + "\r\n").encode())

    leaving = term.leave(wait=0.3)

    assert not leaving.closed
    assert "window 1 is still there" in leaving.said


def test_leave_sees_the_connection_close_when_there_is_no_tmux():
    page, term = _leaving_terminal(_mirror(PROMPT), closed=True)

    leaving = term.leave(wait=1)

    assert leaving[:2] == (True, "exited its shell (no tmux); the connection closed")


def test_leave_types_nothing_when_a_visitor_is_on_the_line():
    page, term = _leaving_terminal(_mirror("03:26:04 pi@pi7:~/Demos $ sudo apt install pipx", BAR))

    leaving = term.leave(wait=0.3)

    assert page.keyboard.pressed == []
    assert not leaving.closed and leaving.said.startswith("typed nothing, so window 1 stays")
    assert leaving.visitor == "sudo apt install pipx"  # the positive sign, the only reason: setup-pi's tidy (#56)


# The exemption (#56) rests only on a visitor's text on the prompt row: nothing unreadable or ours earns it.


def test_leave_on_a_line_it_cannot_classify_names_no_visitor():
    page, term = _leaving_terminal(_mirror("03:26:04 pi@pi7:~ $ \nsomething it does not recognise", BAR))

    leaving = term.leave(wait=0.3)

    assert page.keyboard.pressed == [] and not leaving.closed
    assert "unknown" in leaving.said and leaving.visitor == ""


def test_leave_on_a_broken_line_names_no_visitor():
    page, term = _leaving_terminal(_mirror("03:26:04 pi@pi7:~ $ \nConnection to pi closed at 10:50", BAR))

    leaving = term.leave(wait=0.3)

    assert not leaving.closed and "broken" in leaving.said and leaving.visitor == ""


def test_leave_on_its_own_command_still_running_names_no_visitor():
    """A command the test typed that never returned is on the prompt row too: busy, but not a visitor."""
    page, term = _leaving_terminal(_mirror("03:26:04 pi@pi7:~ $ openFPGALoader --cable libgpiod top.bit", BAR))
    term._typed = ("openFPGALoader --cable libgpiod top.bit",)

    leaving = term.leave(wait=0.3)

    assert page.keyboard.pressed == [] and not leaving.closed and leaving.visitor == ""


def test_leave_on_the_start_of_its_own_wrapped_command_names_no_visitor():
    page, term = _leaving_terminal(_mirror("03:26:04 pi@pi7:~ $ openFPGALoader --cable", BAR))
    term._typed = ("openFPGALoader --cable libgpiod top.bit",)

    assert term.leave(wait=0.3).visitor == ""


def test_leave_after_several_logins_names_no_visitor_even_on_a_visitors_line():
    """An earlier login's window cannot be reached at all: that is left behind whatever is on this line."""
    page, term = _leaving_terminal(_mirror("03:26:04 pi@pi7:~ $ sudo apt install pipx", BAR))
    term._logins = 2

    leaving = term.leave(wait=0.3)

    assert not leaving.closed and leaving.visitor == ""


def test_leave_on_a_closed_connection_names_no_visitor_even_with_text_on_the_line():
    page, term = _leaving_terminal(_mirror("03:26:04 pi@pi7:~ $ sudo apt install pipx", BAR), closed=True)
    term._connection_closed = lambda: True

    leaving = term.leave(wait=0.3)

    assert not leaving.closed and leaving.visitor == ""


def test_leave_under_its_own_running_command_whose_output_looks_like_a_prompt_names_no_visitor():
    """journalctl -f printing a prompt-shaped line: the text after it is output, not a visitor (review of #61)."""
    page, term = _leaving_terminal(_mirror("03:26:04 pi@pi7:~ $ journalctl -f\nDec 21 pi@pi7:~ $ sudo reboot\n", BAR))
    term._typed = ("journalctl -f",)

    leaving = term.leave(wait=0.3)

    assert page.keyboard.pressed == [] and not leaving.closed and leaving.visitor == ""


def test_leave_with_no_tmux_names_no_visitor_even_on_a_line_with_text():
    """Without tmux nobody else can type into the login's shell, and setup-pi's tidy does not apply."""
    page, term = _leaving_terminal(_mirror("03:26:04 pi@pi7:~ $ sudo apt install pipx"))

    leaving = term.leave(wait=0.3, bar_wait=0.3)

    assert page.keyboard.pressed == [] and not leaving.closed
    assert "its shell (no tmux)" in leaving.said and leaving.visitor == ""


def test_run_remembers_what_it_typed_for_telling_its_own_line_from_a_visitors():
    page, term = _ready_terminal(PROMPT)
    term.page.keyboard = _AnsweringKeyboard(term, f"hostname\r\npi7\r\n{PROMPT}".encode())
    term.run("hostname", settle=0)
    assert term._typed == ("hostname",)


def test_leave_waits_for_the_bar_and_types_nothing_while_only_setup_pis_hint_shows():
    hint_only = _first_screen(BEFORE_HOSTNAME, _hint_and_prompt)
    mirror = ScreenMirror(119, 32)
    page, term = _leaving_terminal(mirror)
    term.text_screen = lambda: hint_only

    leaving = term.leave(wait=0.3, bar_wait=0.3)

    assert page.keyboard.pressed == []
    assert not leaving.closed and "shows no current window" in leaving.said


def test_leave_on_a_connection_already_closed_says_the_window_stays():
    page, term = _leaving_terminal(_mirror(PROMPT, BAR))
    term._connection_closed = lambda: True

    leaving = term.leave(wait=0.3)

    assert page.keyboard.pressed == []
    assert not leaving.closed and "already closed" in leaving.said


def test_leave_after_a_reconnect_says_an_earlier_logins_window_may_be_left():
    page, term = _leaving_terminal(replay(EVENTS[:BEFORE_LEAVE]), events=EVENTS[BEFORE_LEAVE:])
    term._logins = 2

    leaving = term.leave(wait=2)

    assert not leaving.closed
    assert "this page made 2 logins" in leaving.said


def test_leave_never_raises_when_the_page_is_gone():
    page, term = _leaving_terminal(_mirror(PROMPT, BAR))

    def gone(timeout=60.0):
        raise RuntimeError("Target page, context or browser has been closed")

    term.wait_for_terminal = gone

    leaving = term.leave(wait=0.3)

    assert not leaving.closed and leaving.said.startswith("there is no terminal")
    assert page.keyboard.pressed == []


def _terminal_gone(logins):
    page, term = _ready_terminal("")
    term._logins = logins

    def no_terminal(timeout):
        raise TimeoutError("no terminal within 15s; the iframe reads 'Unable to connect to 192.0.2.7:22'")

    term.wait_for_terminal = no_terminal
    return page, term


def test_a_terminal_that_never_connected_left_no_window():
    """A dead board: webssh never logged in, so the page opened no connection and no window exists (#65)."""
    page, term = _terminal_gone(logins=0)

    leaving = term.leave(wait=1)

    assert leaving.closed and not leaving.visitor
    assert leaving.said.startswith("never connected (the page opened no terminal connection), so it made no login")
    assert "Unable to connect" in leaving.said
    assert page.keyboard.pressed == []


def test_a_terminal_that_connected_and_is_gone_may_have_left_its_window():
    page, term = _terminal_gone(logins=1)

    leaving = term.leave(wait=1)

    assert not leaving.closed
    assert leaving.said.startswith("there is no terminal to type into, so its window stays")


# -- a tmux status-bar repaint after the prompt (#71) --

# A real repaint of setup-pi's tmux bar, as welland's pi-sw2-p46 sent it (the recorded session above): the cursor is
# hidden, moved to the bar's row, the bar written, and moved back to the prompt. No line feed anywhere.
BAR_REPAINT = base64.b64decode(EVENTS[9]["b64"])


class _RepaintingKeyboard(_FakeKeyboard):
    """Enter makes the board answer as in scheduled run 51139814306: the answer, the prompt, then tmux's bar."""

    def __init__(self, term, repaints):
        super().__init__()
        self.term, self.repaints = term, repaints

    def press(self, key):
        super().press(key)
        if key == "Enter":
            answer = b"uptime -p\r\nup 4 hours, 21 minutes\r\n\x1b[32m18:48:00 pi@pi-sw2-p44:~ $ \x1b[0m"
            self.term._frames.append(answer)
            self.term._frames.extend([BAR_REPAINT] * self.repaints)


def test_the_recorded_repaint_is_a_bar_with_no_line_feed():
    assert b"[default-30:h- " in BAR_REPAINT and b"07:54pm" in BAR_REPAINT
    assert b"\n" not in BAR_REPAINT and b"\x1b[32;1H" in BAR_REPAINT


@pytest.mark.parametrize("repaints", [1, 2])
def test_a_bar_repaint_after_the_prompt_is_not_a_command_still_running(repaints):
    """The board answered and printed its prompt; tmux then repainted its bar. run() returns (#71)."""
    page, term = _ready_terminal(PROMPT)
    page.keyboard = _RepaintingKeyboard(term, repaints)

    out = term.run("uptime -p", timeout=2.0, settle=0)

    assert "up 4 hours, 21 minutes" in out.websocket


def test_the_repaint_is_its_own_line_so_the_prompt_still_ends_its_line():
    text = "uptime -p\r\nup 4 hours\r\n\x1b[32m18:48:00 pi@pi-sw2-p44:~ $ \x1b[0m" + BAR_REPAINT.decode()
    assert at_a_prompt(text)
    assert not at_a_prompt(text.replace("$ \x1b[0m", "\x1b[0m"))  # still no prompt where there is none


# -- a window the login did not make (#74) --

# ps1's bar at scheduled run 51139814306 (the artifact's screenshots, 22 Dec 2026): one window, current, no help
# window, and no join hint on the connection. Only the bar's text is taken; the window's contents were a person's.
PS1_BAR = "[default-10:bash*" + " " * 52 + "pi3 06:50pm"


def _joined(line_after_prompt=""):
    """A connection as at ps1: tmux starts, a shell's prompt in an existing window, the bar, never the hint."""
    return [b"\x1b[?1049h\x1b[H\x1b[2Jpi@pi3:~ $ " + line_after_prompt.encode(),
            f"\x1b7\x1b[24;1H\x1b[30;42m{PS1_BAR.ljust(80)}\x1b[0m\x1b8".encode()]


def _own():
    """setup-pi's login: tmux starts with the hint in the bar's place, then a fresh window's prompt."""
    return [HINT_FRAME, b"\x1b[1;1H03:26:04 pi@pi7:~ $ "]


def _connected(frames, opened_ago=10.0):
    """A terminal whose newest connection received `frames`, through attach() as the page delivers them."""
    import time

    page = _PageWithSockets()
    term = WebTerminal(page)
    term.attach()
    socket = _FakeSocket()
    page.open_socket(socket)
    for frame in frames:
        socket.handlers["framereceived"](frame)
    term._seen["opened"] = time.monotonic() - opened_ago  # long enough ago that a missing hint is not still coming
    term.wait_for_terminal = lambda timeout=60.0: None
    term._focus = lambda: None
    return page, term


def test_the_recorded_welland_login_is_its_own_window():
    text = decode_wssh_frames([base64.b64decode(e["b64"]) for e in EVENTS if e["dir"] == "recv"])
    assert JOIN_HINT in text and "\x1b[?1049h" in text
    assert joined_window(text, 32, 119) is None  # the size the page sent
    assert joined_window(text.replace(JOIN_HINT, "x" * len(JOIN_HINT)), 32, 119) is not None


@pytest.mark.parametrize("typed", ["", "make"])
def test_a_bar_without_the_join_hint_is_a_joined_window(typed):
    page, term = _connected(_joined(typed))
    reason = term.joined_window()
    assert reason.startswith("the login joined a window that is not its own: the site's tmux does not give each")
    assert "nothing was typed" in reason and "[default-10" not in reason  # the joined window's bar is not quoted


def test_own_window_and_no_tmux_are_not_joined():
    assert _connected(_own())[1].joined_window() is None
    assert _connected([b"03:26:04 pi@pi7:~ $ "])[1].joined_window() is None  # no tmux: the shell is the login


def test_the_hint_cut_between_two_frames_still_counts():
    cut = len(b"\x1b[30m\x1b[43m\r\nShared session: everybody")
    frames = [HINT_FRAME[:cut], HINT_FRAME[cut:], f"\x1b7\x1b[24;1H\x1b[30;42m{BAR}\x1b[0m\x1b8".encode()]
    assert _connected(frames)[1].joined_window() is None


@pytest.mark.parametrize("typed", ["", "make"])
def test_run_types_nothing_into_a_joined_window_free_or_busy(typed):
    page, term = _connected(_joined(typed))
    with pytest.raises(TerminalNotOwn, match="the login joined a window that is not its own"):
        term.run("uptime -p", settle=0)
    assert page.keyboard.pressed == []


@pytest.mark.parametrize("typed", ["", "make"])
def test_leave_types_nothing_into_a_joined_window_and_leaves_nothing_behind(typed):
    page, term = _connected(_joined(typed))
    term._logins = 1
    leaving = term.leave(wait=0.1, bar_wait=0.1)
    assert leaving.closed and leaving.said.startswith("has no window of its own to close: the login joined")
    assert page.keyboard.pressed == []


def test_a_joined_window_is_judged_only_after_the_hint_had_time_to_come():
    page, term = _connected(_joined(), opened_ago=0.0)
    term.JOIN_HINT_WAIT = 0.3
    waits = []
    page.wait_for_timeout = lambda ms: waits.append(ms)
    assert term.joined_window() is not None and waits  # it waited, then judged


@pytest.mark.parametrize("start", ["", "\x1b[>q"])
def test_tmux_without_the_alternate_screen_is_still_tmux(start):
    """TERM=linux has no alternate screen: tmux's query, or a status row it paints, still shows it started."""
    frames = [(start + "pi@pi3:~ $ ").encode(), f"\x1b7\x1b[24;1H\x1b[30;42m{PS1_BAR.ljust(80)}\x1b[0m\x1b8".encode()]
    assert _connected(frames)[1].joined_window() is not None


def test_a_message_in_the_bars_place_is_no_evidence_of_an_own_window():
    """A tmux message (setup-pi has visual-activity on) where the hint would be: not the hint, so not own."""
    message = "Activity in window 3".ljust(80)
    frames = [b"\x1b[?1049h\x1b[H\x1b[2Jpi@pi3:~ $ ", f"\x1b7\x1b[24;1H\x1b[30;43m{message}\x1b[0m\x1b8".encode()]
    page, term = _connected(frames)
    assert term.joined_window() is not None
    with pytest.raises(TerminalNotOwn):
        term.run("uptime -p", settle=0)
    assert page.keyboard.pressed == []


def test_the_hint_as_text_in_a_window_is_not_the_hint():
    """Someone's `cat ~/.zprofile` shows the hint's words in the window, not on tmux's status row."""
    frames = [b"\x1b[?1049h\x1b[H\x1b[2J" + JOIN_HINT.encode() + b"\r\npi@pi3:~ $ ",
              f"\x1b7\x1b[24;1H\x1b[30;42m{PS1_BAR.ljust(80)}\x1b[0m\x1b8".encode()]
    assert _connected(frames)[1].joined_window() is not None


def test_no_connection_is_not_an_own_window():
    page, term = _connected([])
    term._seen = None
    assert term.joined_window() == "the page opened no terminal connection, so nothing was typed"


def test_a_reconnect_forgets_the_old_connections_hint():
    page, term = _connected(_own())
    assert term.joined_window() is None
    page.click = lambda selector: None
    term.wait_for_prompt = lambda timeout=60.0: None
    term.reconnect(timeout=1.0)
    assert term._seen is None  # the new connection must show its own hint


@pytest.mark.parametrize("sign", ["\x1b[?1049h", "\x1b[>q"])
def test_tmux_with_no_status_line_is_not_an_own_window(sign):
    """tmux started (its alternate screen, or its version query) but no bar or hint ever came: not own."""
    page, term = _connected([(sign + "\x1b[H\x1b[2Jpi@pi3:~ $ ").encode()])
    assert term.joined_window() is not None
    with pytest.raises(TerminalNotOwn):
        term.run("uptime -p", settle=0)
    assert page.keyboard.pressed == []


def test_wait_until_usable_stops_at_once_on_a_window_that_is_not_its_own():
    page, term = _connected(_joined())
    reconnects = []
    term.reconnect = lambda timeout=300.0: reconnects.append(timeout)
    with pytest.raises(TerminalNotOwn):
        term.wait_until_usable(timeout=60.0, settle=0)
    assert len(reconnects) == 1 and page.keyboard.pressed == []  # one login, then no more


def test_the_evidence_for_the_log_names_the_hint_and_nothing_of_the_bar():
    frames = [*_own(), f"\x1b7\x1b[24;1H\x1b[30;42m{BAR.ljust(80)}\x1b[0m\x1b8".encode()]
    page, term = _connected(frames)
    assert term.joined_window() is None
    said = term.own_window_evidence()
    assert said.startswith("its own window: setup-pi's join hint came on tmux's status row ")
    assert said.endswith(" s after the connection opened") and "[default" not in said and "pi-sw2" not in said
    assert _connected([b"03:26:04 pi@pi7:~ $ "])[1].own_window_evidence() == (
        "its own shell: tmux never started on this connection"
    )


# --- the terminal on the page with no webssh socket seen: its path moved, said loud (#70) ---


class _Surface:
    def __init__(self, visible):
        self.visible = visible

    def wait_for(self, state, timeout):
        if not self.visible:
            raise TimeoutError("not visible")

    def is_visible(self, timeout=None):
        return self.visible

    def inner_text(self, timeout=None):
        return "Unable to connect to pi:22"


class _Frame:
    def __init__(self, visible):
        self.visible = visible

    def locator(self, selector):
        return _Surface(self.visible)


class _PageWithTerminal(_PageWithSockets):
    def __init__(self, visible=True):
        super().__init__()
        self.visible = visible

    def frame_locator(self, selector):
        return _Frame(self.visible)


def _no_socket_terminal(visible=True, sockets=()):
    page = _PageWithTerminal(visible)
    term = WebTerminal(page)
    term.SOCKET_WAIT = 0.0
    term.attach()
    for socket in sockets:
        page.open_socket(socket)
    return page, term


def test_a_terminal_on_screen_with_no_webssh_socket_says_its_path_may_have_moved():
    page, term = _no_socket_terminal(sockets=[_FakeSocket(url="wss://welland.fpgas.online/ssh/socket?id=1")])
    with pytest.raises(TerminalNoSocket, match=r"on screen but no /wssh/ws socket was seen .*has its path moved"):
        term.wait_for_terminal(timeout=1)
    with pytest.raises(TerminalNoSocket):
        term.run("uptime -p", settle=0)
    assert page.keyboard.pressed == []


def test_wait_for_prompt_names_the_missing_socket_not_a_slow_board():
    page, term = _no_socket_terminal()
    with pytest.raises(TerminalNoSocket):
        term.wait_for_prompt(timeout=0)
    page, term = _no_socket_terminal(visible=False)  # no terminal on the page: as before, a timeout
    with pytest.raises(TimeoutError):
        term.wait_for_prompt(timeout=0)


def test_leave_with_no_socket_seen_is_not_never_connected():
    page, term = _no_socket_terminal()
    leaving = term.leave(wait=0, bar_wait=0)
    assert not leaving.closed and "has its path moved" in leaving.said and "never connected" not in leaving.said
    assert page.keyboard.pressed == []
    page, term = _no_socket_terminal(visible=False)  # a board that is down (#65): still never connected
    assert term.leave(wait=0, bar_wait=0).said.startswith("never connected")


def test_a_terminal_whose_socket_was_seen_is_not_refused():
    page, term = _no_socket_terminal(sockets=[_FakeSocket()])
    term.wait_for_terminal(timeout=1)  # no raise
    assert term._logins == 1


class _PageWhoseSocketIsLate(_PageWithTerminal):
    """The xterm is drawn a moment before the page's socket event reaches the test (review of PR 77)."""

    def __init__(self, socket):
        super().__init__()
        self.late, self.waits = socket, 0

    def wait_for_timeout(self, _ms):
        self.waits += 1
        if self.waits == 2:
            self.open_socket(self.late)


def test_a_socket_that_comes_within_the_wait_is_not_refused():
    page = _PageWhoseSocketIsLate(_FakeSocket())
    term = WebTerminal(page)
    term.SOCKET_WAIT = 5.0
    term.attach()
    term.wait_for_terminal(timeout=1)  # no raise: the socket came on the second look
    assert term._logins == 1 and page.waits == 2


def test_a_reconnect_with_its_new_socket_not_yet_seen_is_not_a_moved_path():
    """reconnect() forgets the old socket; an earlier login on /wssh/ws still shows the path works."""
    page, term = _no_socket_terminal(sockets=[_FakeSocket()])
    term._socket = term._mirror = term._seen = None  # as reconnect() does before its click
    term.wait_for_terminal(timeout=1)  # no raise


# Issue 94, run 51582748739 (24 Dec 2026, acorn-olive 0x0054e48664b04854): the page logged in once before the Reset
# and twice after it. leave() closed window 1, and tmux's bar then listed the help window alone, 119 columns wide:
AFTER_RESET_COLS = 119
AFTER_RESET_BAR = "[default-20:h*" + " " * 87 + "pi-sw2-p44 12:24pm"  # exactly as the run's teardown quoted it
BEFORE_LEAVE_BAR = "[default-20:h- 1:bash*" + " " * 79 + "pi-sw2-p44 12:24pm"


def _repaint(bar, cols=AFTER_RESET_COLS, rows=24):
    return f"\x1b7\x1b[{rows};1H\x1b[30;42m{bar.ljust(cols)[:cols]}\x1b[0m\x1b8".encode()


def _leaving_after_logins(logins, after_bar):
    echo = (WebTerminal.LEAVE_COMMAND + "\r\n").encode()
    mirror = _mirror(PROMPT, BEFORE_LEAVE_BAR, cols=AFTER_RESET_COLS)
    page, term = _leaving_terminal(mirror, answer=echo + _repaint(after_bar))
    term._logins = logins
    return page, term


def test_the_runs_bars_are_the_width_it_quoted():
    assert len(AFTER_RESET_BAR) == len(BEFORE_LEAVE_BAR) == AFTER_RESET_COLS


def test_leave_after_a_reset_is_clean_when_the_bar_lists_only_the_help_window():
    """Every login's session is in one group (setup-pi's `new-session -t default`), so the bar lists every login's
    window: with the help window alone left, no earlier login's window exists to be left behind."""
    page, term = _leaving_after_logins(3, AFTER_RESET_BAR)

    leaving = term.leave(wait=2)

    assert page.keyboard.pressed == [WebTerminal.LEAVE_COMMAND, "Enter"]
    assert leaving.closed, leaving.said
    assert leaving.said.startswith("closed window 1; tmux's bar now reads '[default-20:h*")
    assert "no earlier login's window is left" in leaving.said


@pytest.mark.parametrize(
    "after_bar",
    [
        "[default-20:h* 2:bash" + " " * 80 + "pi-sw2-p44 12:24pm",  # an earlier login's window still there
        "[default-20:h* 2:bash-" + " " * 79 + "pi-sw2-p44 12:24pm",
        "[default-20:<h* 9:ba>" + " " * 80 + "pi-sw2-p44 12:24pm",  # a cropped list: windows out of view
        "[default-20:h* >" + " " * 85 + "pi-sw2-p44 12:24pm",  # cropped after the help window: more out of view
        "[default-20:h* 3:sleep#desktop 12:24pm" + " " * 81,  # the last window run into status-right
        "[default-20:bash*" + " " * 84 + "pi-sw2-p44 12:24pm",  # one window, not the help window
        "[default-20:h* 2:" + " " * 84 + "pi-sw2-p44 12:24pm",  # a window with no name (the review of PR 97)
        "[default-22:h*" + " " * 87 + "pi-sw2-p44 12:24pm",  # a window named h as window 2: not setup-pi's
    ],
)
def test_leave_after_several_logins_still_fails_when_another_window_may_be_there(after_bar):
    page, term = _leaving_after_logins(3, after_bar)

    leaving = term.leave(wait=0.3)

    assert not leaving.closed, leaving.said
    assert "this page made 3 logins" in leaving.said


def test_leave_after_one_login_is_unchanged_by_the_group_check():
    page, term = _leaving_after_logins(1, AFTER_RESET_BAR)

    leaving = term.leave(wait=2)

    assert leaving.closed and "earlier" not in leaving.said
