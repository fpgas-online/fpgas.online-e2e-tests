"""Opening one board page the way a person does, with the primitives wired up.

Both the one-board-per-run fixture and the whole-site audit go through here,
so there is exactly one notion of "open this board" in the suite.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from pathlib import Path

from e2e.board import Board
from e2e.camera import Camera
from e2e.pagestate import SocketFrames
from e2e.site import Site
from e2e.statuslog import StatusLog
from e2e.terminal import WebTerminal


@dataclasses.dataclass
class BoardSession:
    board: Board
    page: object
    terminal: WebTerminal
    camera: Camera
    status: StatusLog
    context: object = None
    # Asked immediately before each disruptive action: returns why the board
    # must not be disrupted, or "" (see e2e.protection.DisruptionGuard). None
    # means no identity check was attached, which refuses the action.
    refusal_check: Callable[[], str] | None = None
    # The status socket's opens, closes and heartbeats since the page first loaded (e2e.pagestate, issue 91).
    frames: SocketFrames = dataclasses.field(default_factory=SocketFrames)

    def snapshot(self, path: Path) -> None:
        """A full-page screenshot of the board page as it is now, for the record."""
        path.parent.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=str(path), full_page=True)

    def close(self) -> None:
        if self.context is not None:
            self.context.close()


def open_board(browser, context_args: dict, site: Site, board: Board) -> BoardSession:
    """A fresh browser context on the board's page, which is what a person
    who opens a board page fresh gets.

    One context per board rather than one for the run, so that nothing the
    browser accumulated on the last board is blamed on this one. Playwright's
    bundled Chromium never recovered a failed player on the next page (ps1:
    pi7 live, pi9 live, then pi2 dead and pi7 dead again); real Chrome does,
    and the suite now runs real Chrome, but a board's verdict should still
    not depend on which board came before it.
    """
    context = browser.new_context(**context_args)
    try:
        page = context.new_page()
        terminal = WebTerminal(page)
        terminal.attach()
        frames = SocketFrames()
        frames.attach(page)
        page.goto(site.url(board.page_path), wait_until="domcontentloaded")
    except BaseException:
        # A page that will not open must not leave its context running.
        context.close()
        raise
    return BoardSession(
        board=board,
        page=page,
        terminal=terminal,
        camera=Camera(page, f"#video-player{board.port}"),
        status=StatusLog(page, board.port),
        context=context,
        frames=frames,
    )
