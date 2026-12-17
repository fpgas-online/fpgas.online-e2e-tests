"""The terminal's cursor is found in the picture and blanked before OCR; OCR never reads it.

tesseract read xterm's idle block cursor as "9}" on a live run (and as "[]" on
another). Whether the shell's line is free is read from the terminal's text
now (e2e.screen), but OCR still reads command output off the picture, and the
cursor must not end up in that reading, nor take a typed character with it.
The fixtures are crops of the terminal from that live run of 2026-10-04: one
with the focused terminal's filled block cursor, one with the unfocused
terminal's hollow cursor.
"""

from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from e2e import cursor, ocr
from e2e.terminal import at_a_prompt

FIXTURES = Path(__file__).parents[2] / "fixtures" / "terminal"
CELL = (244, 410, 253, 427)  # where the cursor is in both fixtures


@pytest.mark.parametrize("name", ["idle-block-cursor-a", "idle-block-cursor-b"])
def test_the_cursor_is_found_in_the_real_screenshots_and_only_it(name):
    image = Image.open(FIXTURES / f"{name}-2026-10-04.png")
    assert cursor.find_cursors(image) == [CELL]


@pytest.mark.parametrize("name", ["idle-block-cursor-a", "idle-block-cursor-b"])
def test_an_idle_prompt_with_the_real_cursor_blanked_reads_as_a_bare_prompt(name):
    """The real screens, OCRed after blanking: the prompt ends its line, with no "[]" after it."""
    image = Image.open(FIXTURES / f"{name}-2026-10-04.png")
    blanked, boxes = cursor.blank_cursors(image)
    assert boxes == [CELL]
    assert at_a_prompt(ocr.read_text(blanked, psm=6))


def test_blanking_leaves_the_text_it_was_not_asked_to_touch():
    image = Image.open(FIXTURES / "idle-block-cursor-a-2026-10-04.png")
    blanked, _ = cursor.blank_cursors(image)
    text = ocr.normalise(ocr.read_text(blanked, psm=6))
    assert "Codename: bookworm" in text and "pi@pi-sw2-p47" in text


# --- synthetic screens: what is, and is not, a cursor ---

FONT = ImageFont.load_default(size=17)


def _screen(text="", cursor_at=None, hollow=False, size=(400, 60)):
    image = Image.new("RGB", size, "black")
    draw = ImageDraw.Draw(image)
    draw.text((4, 4), text, fill="white", font=FONT)
    if cursor_at is not None:
        x = cursor_at
        box = (x, 4, x + 9, 21)
        draw.rectangle(box, outline="white") if hollow else draw.rectangle(box, fill="white")
    return image


def test_a_filled_block_is_a_cursor():
    assert len(cursor.find_cursors(_screen("12:00:00 pi@h:~ $", cursor_at=200))) == 1


def test_a_hollow_rectangle_is_a_cursor():
    assert len(cursor.find_cursors(_screen("12:00:00 pi@h:~ $", cursor_at=200, hollow=True))) == 1


def test_two_cells_wide_is_not_a_cursor():
    """Brackets typed side by side outline a rectangle two cells wide, which no cursor is."""
    image = Image.new("RGB", (60, 40), "black")
    ImageDraw.Draw(image).rectangle((10, 5, 27, 21), outline="white")
    assert cursor.find_cursors(image) == []


def test_bars_drawn_like_typed_brackets_are_not_a_hollow_cursor():
    """A typed "[]" has a stroke where the two glyphs meet, so the inside is not empty."""
    image = Image.new("RGB", (60, 40), "black")
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 5, 28, 22), outline="white")
    draw.line((19, 5, 19, 22), fill="white")
    assert cursor.find_cursors(image) == []


def test_a_wide_status_bar_is_not_a_cursor():
    image = Image.new("RGB", (400, 40), "black")
    ImageDraw.Draw(image).rectangle((0, 20, 399, 37), fill=(0, 170, 0))
    assert cursor.find_cursors(image) == []


def test_text_typed_after_the_prompt_survives_blanking():
    """A half-typed command, cursor after it: the cursor goes, the command stays."""
    image = _screen("12:00:00 pi@h:~ $ sudo apt", cursor_at=280)
    blanked, boxes = cursor.blank_cursors(image)
    assert len(boxes) == 1
    assert "sudo apt" in ocr.read_text(blanked, psm=6)


# --- a glyph abutting the cursor must survive the blanking ---


def _abutting(glyph, gap):
    """A prompt, then `glyph`, then the cursor `gap` pixels after the glyph's own ink ends."""
    image = Image.new("RGB", (400, 60), "black")
    draw = ImageDraw.Draw(image)
    draw.text((4, 4), "12:00:00 pi@h:~ $ ", fill="white", font=FONT)
    x = 4 + round(draw.textlength("12:00:00 pi@h:~ $ ", font=FONT))
    draw.text((x, 4), glyph, fill="white", font=FONT)
    ink_right = max(i for i in range(image.width) if any(image.getpixel((i, y))[0] > 80 for y in range(60)))
    left = ink_right + 1 + gap
    draw.rectangle((left, 4, left + 8, 20), fill="white")
    return image, (left, 4, left + 9, 21)


@pytest.mark.parametrize("glyph", ["l", "i", "|", "1"])
@pytest.mark.parametrize("gap", [0, 1, 2])
def test_a_typed_glyph_abutting_the_cursor_is_never_erased_with_it(glyph, gap):
    import numpy as np

    image, box = _abutting(glyph, gap)
    blanked, boxes = cursor.blank_cursors(image)
    before, after = np.asarray(image), np.asarray(blanked)
    if boxes:
        assert boxes[0][:3] == box[:3] and boxes[0][3] in (box[3] - 1, box[3])  # the cursor, nothing wider
    outside = np.ones(before.shape[:2], dtype=bool)
    outside[box[1] : box[3], box[0] : box[2]] = False
    if boxes:
        assert (before[outside] == after[outside]).all()  # every pixel but the cursor's own is untouched
    else:
        assert (before == after).all()  # merged with the glyph: nothing blanked, the ink is left to be read
