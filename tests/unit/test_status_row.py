"""tmux's bar drawn for a client smaller than the page's terminal: a row above the bottom, short of the edge (#57).

At welland the bar was a row above the terminal's bottom and ended short of its right edge (run 50644421609's
screenshot of pi-sw2-p35): tmux drew for a smaller client. Read only on the last row, the bar was not seen, so
`leave` took the shell for one outside tmux and reported a closed window left behind, and `read_text_screen` read
the bar as text under the prompt ("the shell's line is unknown ('[default-50...')").
"""

from e2e.screen import ScreenMirror, replay
from e2e.terminal import WebTerminal, read_text_screen, text_status_row
from tests.unit.test_terminal import EVENTS, _leaving_terminal

PROMPT = "15:36:25 pi@pi-sw2-p35:~ $ "
COLS, ROWS = 119, 32
# tmux's client: one row and two columns smaller than the page's terminal.
BAR_ROW, BAR_COLS = ROWS - 1, COLS - 2


def bar(windows: str) -> str:
    text = f"[default-60:{windows}"
    right = "pi-sw2-p35 03:36pm"
    return text + " " * (BAR_COLS - len(text) - len(right)) + right


def paint_bar(windows: str) -> str:
    """tmux's bar as tmux paints it, on its client's last row: the cursor saved, the row painted, the cursor back."""
    return f"\x1b7\x1b[{BAR_ROW};1H\x1b[30;42m{bar(windows)}\x1b[0m\x1b8"


def screen_with_bar(windows: str = "h- 1:bash*") -> ScreenMirror:
    mirror = ScreenMirror(COLS, ROWS)
    mirror.received(f"{PROMPT}hostname\r\npi-sw2-p35\r\n{PROMPT}")
    mirror.received(paint_bar(windows))
    return mirror


def test_the_bar_a_row_above_the_bottom_and_short_of_the_edge_is_tmuxs_status_line():
    screen = screen_with_bar().text()
    assert screen.status_line and screen.status_row == BAR_ROW - 1
    assert text_status_row(screen).startswith("[default-60:h- 1:bash*")


def test_the_shell_line_above_such_a_bar_is_free_not_unknown():
    assert read_text_screen(screen_with_bar().text()).state == "free"


def test_leave_closes_the_window_under_such_a_bar_and_sees_it_gone():
    """Run 50644421609: after the guarded exit tmux showed window 0 only, '[default-60:h*'. Read on the right row,
    the window is seen gone instead of 'its shell (no tmux) is still there'."""
    page, term = _leaving_terminal(screen_with_bar(), answer=paint_bar("h*").encode())

    leaving = term.leave(wait=2)

    assert page.keyboard.pressed == [WebTerminal.LEAVE_COMMAND, "Enter"]
    assert leaving.closed, leaving.said
    assert leaving.said.startswith("closed window 1; tmux's bar now reads '[default-60:h*")


def test_a_blank_screen_has_no_status_line():
    assert ScreenMirror(COLS, ROWS).text().status_row is None


def test_the_recorded_bar_drawn_before_the_pages_resize_reached_tmux_is_found():
    """acorn-willow's recording: the page has resized to 119x32 while tmux still draws at 80x24, its status line
    (setup-pi's hint) on row 23; once the resize reaches tmux it moves to the last row, 31."""
    for upto, row in ((3, 23), (4, 23), (5, 23), (6, 31)):
        screen = replay(EVENTS[:upto]).text()
        assert (len(screen.rows), screen.status_row) == (32, row), upto
        assert text_status_row(screen).startswith("Shared session: everybody on t"), upto
