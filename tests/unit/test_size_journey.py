"""The camera and the terminal must be high enough to use, not only there (#26)."""

from types import SimpleNamespace

from e2e import journeys
from e2e.board import Board
from e2e.evidence import EvidenceLog

OPENED = {"width": 1600, "height": 1000}
VIDEO = "#video-player44 video"


class _Page:
    """A page whose elements have the given heights; None is one that is not displayed."""

    def __init__(self, heights):
        self.heights, self.viewport_size, self.measured_at = heights, OPENED, []

    def set_viewport_size(self, size):
        self.viewport_size = size

    def locator(self, selector):
        def bounding_box(timeout):
            self.measured_at.append(self.viewport_size)
            height = self.heights[selector]
            return None if height is None else {"x": 0, "y": 0, "width": 600, "height": height}

        return SimpleNamespace(first=SimpleNamespace(bounding_box=bounding_box))


def _run(heights, has_camera=None):
    page, log = _Page(heights), EvidenceLog()
    board = Board("pi-sw2-p44", 44, "Arty", has_camera=has_camera)
    camera = SimpleNamespace(video_selector=lambda: VIDEO)  # the player that is displayed
    journeys.camera_and_terminal_are_large_enough(SimpleNamespace(board=board, page=page, camera=camera), log)
    assert page.viewport_size == OPENED and set(map(str, page.measured_at)) == {str(journeys.LAPTOP)}
    return log


def test_a_usable_page_passes():
    assert _run({VIDEO: 495, "#wssh_if": 300}).failures == []


def test_the_page_of_12_december_fails_with_its_height():
    failures = _run({VIDEO: 158, "#wssh_if": 158}).failures
    assert [f.detail for f in failures] == [f"{VIDEO} is 158 px high", "#wssh_if is 158 px high"]


def test_a_part_that_is_not_displayed_fails():
    assert [f.detail for f in _run({VIDEO: 495, "#wssh_if": None}).failures] == ["#wssh_if is not displayed"]


def test_a_board_without_a_camera_is_measured_by_its_terminal_alone():
    assert _run({"#wssh_if": 495}, has_camera=False).failures == []
