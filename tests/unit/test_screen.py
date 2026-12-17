"""ScreenMirror where pyte 0.8.2 falls short of what tmux sends (see e2e.screen._Screen)."""

import pytest

from e2e.screen import ScreenMirror


def _mirror_of(*rows):
    mirror = ScreenMirror(cols=20, rows=len(rows))
    mirror.received("\r\n".join(rows).encode())
    return mirror


@pytest.mark.parametrize(
    "sequence",
    [
        b"\x1b[?6n",  # device status (tmux asks for the cursor)
        b"\x1b[?1;2c",  # device attributes, with two parameters
        b"\x1b[c",
        b"\x1b[?r",  # restore private modes, not the scroll region
        b"\x1b[?m",
        b"\x1b[?H",
    ],
)
def test_a_private_form_or_a_query_changes_nothing_and_raises_nothing(sequence):
    mirror = _mirror_of("a", "b", "c")
    before = mirror.text()

    mirror.received(sequence + b"d")

    assert mirror.text().rows == ["a", "b", "cd"] and mirror.text().cursor == (before.cursor[0] + 1, 2)


def test_the_rest_of_a_frame_after_a_private_form_is_still_drawn():
    mirror = _mirror_of("a", "b", "c")

    mirror.received(b"\x1b[?m\x1b[1;1Hz")

    assert mirror.text().rows[0] == "z"


def test_su_scrolls_the_region_up_and_leaves_the_cursor_and_the_rows_below():
    mirror = _mirror_of("a", "b", "c", "d", "bar")
    mirror.received(b"\x1b[1;4r\x1b[3;2H\x1b[2S")  # region rows 1-4, cursor on row 3, scroll up 2

    assert mirror.text().rows == ["c", "d", "", "", "bar"]
    assert mirror.text().cursor == (1, 2)


def test_sd_scrolls_the_region_down():
    mirror = _mirror_of("a", "b", "c", "d", "bar")
    mirror.received(b"\x1b[1;4r\x1b[T")

    assert mirror.text().rows == ["", "a", "b", "c", "bar"]


def test_su_by_more_than_the_region_clears_it():
    mirror = _mirror_of("a", "b", "c", "d", "bar")
    mirror.received(b"\x1b[1;4r\x1b[31S")  # tmux's clear in a 32-row terminal sends SU 31

    assert mirror.text().rows == ["", "", "", "", "bar"]
