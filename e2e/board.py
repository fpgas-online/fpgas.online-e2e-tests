"""One FPGA board as the index page presents it."""

from __future__ import annotations

import dataclasses


@dataclasses.dataclass(frozen=True)
class Board:
    """A board is identified by its hostname; the port is only where it is plugged in."""

    hostname: str
    port: int
    fpga_board: str
    # Whether the board has a camera, from what the fleet registry lists for it
    # (e2e.site.detect_cameras): True or False, or None when that could not be
    # read. The index and board pages show a video player for every board,
    # camera or not, so they cannot say.
    has_camera: bool | None = None
    # What the board and its Pi are called on their generated labels, from the fleet registry
    # (e2e.site.detect_cameras), e.g. "acorn-olive 0x0054e48664b04854 on Pi 5 2 GB 285df3f84af242d0".
    # None when the registry gives no label. Hardware is named by its label, never by its port.
    label: str | None = None

    @property
    def named(self) -> str:
        """The board for a person reading a report: its label, else what the site shows, and its host."""
        name = self.label or self.fpga_board.strip() or "a board the registry gives no label for"
        return f"{name} (host {self.hostname})"

    @property
    def page_path(self) -> str:
        """The per-board page, which is named by hostname.

        The element ids on that page (video-player, reset, status) still use
        the switch port, which is why `port` is carried separately.
        """
        return f"/fpgas/{self.hostname}.html"

    @property
    def fpga_type(self) -> str:
        """The family of FPGA the site says is fitted: "arty", "acorn" or "unknown".

        Derived only from the text the index shows for this board. A board
        whose type is not recognised, or which the site does not describe
        (ps1), is "unknown" rather than guessed at.
        """
        shown = self.fpga_board.lower()
        for family in ("arty", "acorn"):
            if family in shown:
                return family
        return "unknown"
