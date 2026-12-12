"""The camera and the terminal must be high enough to use, not only there (#26)."""

from types import SimpleNamespace

import pytest

from e2e import journeys
from e2e.board import Board
from e2e.camera import CameraNotShown
from e2e.evidence import EvidenceLog

URL, VIDEO = "https://site/fpgas/pi-sw2-p44.html", "#video-player44 video"


class _Page:
    """The second page: its elements have the given heights; None is one that is not displayed."""

    def __init__(self, heights):
        self.heights, self.did, self.blocked = heights, [], []

    def route(self, pattern, handler):
        self.did.append("route")
        handler(SimpleNamespace(abort=lambda: self.blocked.append(pattern)))

    def set_viewport_size(self, size):
        self.did.append(size)

    def goto(self, url, wait_until):
        self.did.append(url)

    def close(self):
        self.did.append("closed")

    def locator(self, selector):
        def bounding_box(timeout):
            height = self.heights[selector]
            if isinstance(height, Exception):
                raise height
            return None if height is None else {"x": 0, "y": 0, "width": 600, "height": height}

        return SimpleNamespace(first=SimpleNamespace(bounding_box=bounding_box))


def _run(heights, has_camera=None, shown=True):
    second, log = _Page(heights), EvidenceLog()

    def video_selector():
        if not shown:
            raise CameraNotShown("no camera picture is displayed")
        return VIDEO

    session = SimpleNamespace(
        board=Board("pi-sw2-p44", 44, "Arty", has_camera=has_camera),
        page=SimpleNamespace(  # the first page is only named, and in front again at the end
            url=URL, context=SimpleNamespace(new_page=lambda: second), bring_to_front=lambda: second.did.append("first")
        ),
        camera=SimpleNamespace(on=lambda page: SimpleNamespace(video_selector=video_selector)),
    )
    try:
        journeys.camera_and_terminal_are_large_enough(session, log)
    finally:
        assert second.did == ["route", journeys.LAPTOP, URL, "closed", "first"] and second.blocked == ["**/wssh/**"]
    return [f.detail for f in log.failures]


def test_a_usable_page_passes():
    assert _run({VIDEO: 495, "#wssh_if": 300}) == []


def test_the_page_of_12_december_fails_with_its_height():
    assert _run({VIDEO: 158, "#wssh_if": 158}) == ["#wssh_if is 158 px high", f"{VIDEO} is 158 px high"]


def test_a_part_that_is_not_displayed_fails_and_the_other_is_still_measured():
    assert _run({VIDEO: 495, "#wssh_if": None}) == ["#wssh_if is not displayed"]
    assert _run({"#wssh_if": 158}, shown=False) == ["#wssh_if is 158 px high", "no camera picture is displayed"]


def test_a_board_without_a_camera_is_measured_by_its_terminal_alone():
    assert _run({"#wssh_if": 495}, has_camera=False) == []


def test_the_second_page_is_closed_whatever_happens():
    with pytest.raises(TimeoutError):
        _run({"#wssh_if": TimeoutError("gone")})
