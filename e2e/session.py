"""Opening one board page the way a person does, with the primitives wired up.

Both the one-board-per-run fixture and the whole-site audit go through here,
so there is exactly one notion of "open this board" in the suite.
"""

from __future__ import annotations

import dataclasses
import shutil
from collections.abc import Callable
from pathlib import Path

from e2e.board import Board
from e2e.camera import Camera
from e2e.pagestate import SocketFrames
from e2e.site import Site
from e2e.statuslog import StatusLog
from e2e.terminal import WebTerminal

MODES = ("off", "on", "retain-on-failure")


@dataclasses.dataclass(frozen=True)
class Recording:
    """Whether a board page's own context records a video and a trace, and where they go (#104).

    pytest-playwright records only its own `page` fixture's context (the
    index page); every board page is opened in a context of ours, so without
    this the page a failure happens on is the one page with no video and no
    trace. The modes are pytest-playwright's own --video and --tracing
    values, so the board page is recorded exactly when the run's page is.
    """

    video: str = "off"
    tracing: str = "off"
    folder: Path | None = None

    def __post_init__(self):
        for what, mode in (("video", self.video), ("tracing", self.tracing)):
            if mode not in MODES:
                raise ValueError(f"--{what} {mode!r} is not one of {', '.join(MODES)}")
        if (self.video != "off" or self.tracing != "off") and self.folder is None:
            raise ValueError("a recording needs a folder to keep it in")

    def keeps(self, mode: str, failed: bool) -> bool:
        return mode == "on" or (mode == "retain-on-failure" and failed)


def board_recording(video: str, tracing: str, disruptive: bool, folder: Path) -> Recording:
    """The recording of one board page: its video whenever the run records video, its trace only in a disruptive
    test (issue 104).

    A trace stores every response the page fetched, video segments included: the index page's trace in run
    51633775863 was 270 MB against 8.5 MB of video. A board page's own trace has not been measured yet; its HLS
    player fetches segments whenever it is shown (as it is when the low-latency view fails), so it can be as large.
    The trace is what explains a Reset or a load, the two things only a disruptive test does; a failure of any
    other test is read from its video, screenshot and evidence lines. GitHub may count this public repository's
    artefact storage against the organisation's allowance (unconfirmed), so the trace is not kept where it is not
    needed.
    """
    return Recording(video=video, tracing=tracing if disruptive else "off", folder=folder)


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
    # (nonce, own) -> the in-use verdict of this board now (e2e.presscheck); own: the run's own ~/Uploads window
    # (inuse.OwnChanges) or None; set for a disruptive test
    inuse_check: Callable[[str | None, object], object] | None = None
    recording: Recording = dataclasses.field(default_factory=Recording)
    # The status socket's opens, closes and heartbeats since the page first loaded (e2e.pagestate, issue 91).
    frames: SocketFrames = dataclasses.field(default_factory=SocketFrames)

    def snapshot(self, path: Path) -> None:
        """A full-page screenshot of the board page as it is now, for the record."""
        path.parent.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=str(path), full_page=True)

    def close(self, failed: bool = False) -> list[Path]:
        """Close the page's context; returns the recordings kept (by the recording's modes and `failed`)."""
        if self.context is None:
            return []
        rec, kept = self.recording, []
        if rec.tracing != "off":
            if rec.keeps(rec.tracing, failed):
                trace = rec.folder / "trace.zip"
                trace.parent.mkdir(parents=True, exist_ok=True)
                self.context.tracing.stop(path=str(trace))
                kept.append(trace)
            else:
                self.context.tracing.stop()
        self.context.close()  # writes the video
        if rec.video != "off":
            videos = rec.folder / "video"
            if rec.keeps(rec.video, failed):
                kept += sorted(videos.glob("*.webm"))
            elif videos.exists():
                shutil.rmtree(videos)
        return kept


def open_board(
    browser, context_args: dict, site: Site, board: Board, recording: Recording | None = None
) -> BoardSession:
    """A fresh browser context on the board's page, which is what a person
    who opens a board page fresh gets.

    One context per board rather than one for the run, so that nothing the
    browser accumulated on the last board is blamed on this one. Playwright's
    bundled Chromium never recovered a failed player on the next page (ps1:
    pi7 live, pi9 live, then pi2 dead and pi7 dead again); real Chrome does,
    and the suite now runs real Chrome, but a board's verdict should still
    not depend on which board came before it.
    """
    recording = recording or Recording()
    if recording.video != "off":
        context_args = {**context_args, "record_video_dir": str(recording.folder / "video")}
    context = browser.new_context(**context_args)
    try:
        if recording.tracing != "off":
            context.tracing.start(screenshots=True, snapshots=True, sources=True)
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
        recording=recording,
    )
