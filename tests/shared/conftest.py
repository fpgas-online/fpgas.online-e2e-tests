"""The board_page factory: pick a board, open it, and wire up the primitives."""

from __future__ import annotations

import datetime
import os

import pytest

from e2e import board_names, inuse, protection
from e2e.evidence import will_fail
from e2e.picker import OnDead, choose, kind, named, why_picked
from e2e.quote import quoted
from e2e.session import BoardSession, board_recording, open_board
from e2e.site import detect_cameras, page_fetcher, parse_boards
from e2e.terminal import Leaving, TerminalBusy, WindowLeftBehind
from tests.busy import skip_for_busy_terminal


@pytest.fixture
def board_page(
    request,
    pytestconfig,
    browser,
    browser_context_args,
    browser_identity,
    page,
    site,
    seed,
    on_dead,
    evidence,
    output_dir,
    boards_wanted,
    boards_resolved,
    disruption_guard,
):
    """Factory: board_page() -> BoardSession on a live, working board.

    Any board the index lists will do, and what FPGA it is comes from what the
    index shows (Board.fpga_type).
    Every board page opened is closed when the test ends, whatever happened,
    and screenshotted first if the test failed (#83): pytest-playwright only
    records its own context, and every failure happens on ours. For the same
    reason each board page's context records a video whenever --video records
    the run's page, and a trace as --tracing does but only in a disruptive
    test, kept by the same rule (#104).
    """
    opened: list[BoardSession] = []
    tried: set[str] = set()
    busy: list[str] = []  # "hostname: why", every board passed over because a visitor was on its terminal
    listed: list = []  # the boards the index listed, read once per fresh board_page() call
    disruptive_test = request.node.get_closest_marker("disruptive") is not None

    def _open(of_kind=None) -> BoardSession:
        """A working board; with `of_kind`, only one of that kind (picker.kind) not tried yet, from the list
        the fresh call read: read again, an unreadable registry would change every board's kind (#56)."""
        if of_kind is None:
            tried.clear()
            busy.clear()
            page.goto(site.index_url, wait_until="domcontentloaded")
            listed[:] = detect_cameras(parse_boards(page.content()), page_fetcher(page, site))
        boards = listed
        # A claim, not ground truth: this is the site talking about itself.
        # Recording it as ground truth satisfied has_ground_truth for every
        # live test before its body ran, which disarmed the one guard the
        # suite has against passing on claims alone.
        evidence.claim(
            "the index page lists at least one board",
            bool(boards),
            detail=f"listed: {[(named(b), b.fpga_board) for b in boards]}",
        )

        if disruptive_test and not boards_wanted:
            pytest.fail("a disruptive test never chooses its board: run it with --boards <label>", pytrace=False)
        candidates = choose(
            boards, seed, wanted=boards_wanted, described={h: m.described for h, m in boards_resolved.machines.items()}
        )
        problems = []
        for board in candidates:
            if board.hostname in tried or (of_kind is not None and kind(board) != of_kind):
                continue
            tried.add(board.hostname)
            # A board --boards named must still be the machine it named (#62): its label now against the one
            # resolved when the run started. Before its page is opened.
            wrong = board_names.mismatch(boards_resolved, board.hostname, board.label)
            if wrong:
                pytest.fail(f"refused: {wrong}", pytrace=False)
            if disruptive_test:
                # Before the board's page is even opened, and for a board that was named explicitly too.
                refusal = disruption_guard.refusal(board)
                if refusal:
                    pytest.fail(f"refused: {refusal}", pytrace=False)
            # pytest-playwright declares --video and --tracing; without it (the unit tests' -p no:playwright)
            # no page of the run is recorded, so the board page is not either. Its trace only in a disruptive test.
            recording = board_recording(
                video=pytestconfig.getoption("--video", default="off"),
                tracing=pytestconfig.getoption("--tracing", default="off"),
                disruptive=disruptive_test,
                folder=output_dir / request.node.name / board.hostname,
            )
            session = open_board(browser, browser_context_args, site, board, recording)
            if disruptive_test:
                session.refusal_check = lambda board=board: disruption_guard.refusal(board)
                # The in-use check before each press (e2e.presscheck, issue 146), by the same definition as the run's
                # first check: the board page's ssh command, the tool's script, the nonce and the run's own window.
                session.inuse_check = lambda nonce, own, board=board: inuse.check(
                    site.base_url, board.hostname, protection.http_get, nonce=nonce, own=own
                )
            opened.append(session)
            # In the junit report, so a failure's summary names its board even when its message does not (#40).
            request.node.user_properties.append(("board", named(board)))
            print(f"[e2e] {why_picked(board, boards, seed, boards_wanted)}")
            try:
                ok, why = _is_working(session)
            except TerminalBusy as exc:
                # A visitor is typing: not a fault, and not a reason to observe
                # nothing. The next idle board of the same kind stands in (#56);
                # the test skips only when there is none. A terminal with no
                # prompt at all is dead, and still lands in `problems` below.
                busy.append(f"{named(board)}: {exc}")
                if boards_wanted:
                    # A run given its boards (--boards) tests those and no other: a stand-in would report a
                    # board fine that was never looked at. It ends with the busy board named (#56).
                    print(f"[e2e] {named(board)} is in use by a visitor; named by --boards, so no other stands in")
                    break
                of_kind = kind(board) if of_kind is None else of_kind
                print(f"[e2e] {named(board)} is in use by a visitor; trying the next idle board of its kind")
                continue
            if ok:
                print(f"[e2e] testing on {named(board)} ({board.fpga_board})")
                if problems:
                    # --on-dead retry lets the test run on a working board so
                    # that the deep check still happens; it does not make the
                    # dead ones disappear. Recorded as a claim that failed,
                    # so the ledger shows them and the run stays red.
                    evidence.claim(
                        "every board tried was working",
                        False,
                        detail="skipped: " + "; ".join(problems),
                    )
                return session
            problems.append(f"{named(board)}: {why}")
            print(f"[e2e] {named(board)} is not usable: {why}")
            if on_dead is OnDead.FAIL:
                break
        if busy and not problems:
            what = "the board named by --boards was" if boards_wanted else "every board of its kind was"
            skip_for_busy_terminal(evidence, TerminalBusy(f"{what} in use by a visitor:\n  " + "\n  ".join(busy)))
        if busy:
            problems += [f"in use by a visitor, passed over: {b}" for b in busy]
        raise AssertionError("no usable board.\n  " + "\n  ".join(problems) + f"\n(--on-dead={on_dead.value})")

    def next_idle(session: BoardSession, exc: TerminalBusy) -> BoardSession:
        """A visitor came to `session`'s terminal during the test: the next idle board of its kind, or a skip."""
        busy.append(f"{named(session.board)}: {exc}")
        if boards_wanted:
            # Pinned by --boards: never another board (see _open).
            skip_for_busy_terminal(
                evidence,
                TerminalBusy("the board named by --boards was in use by a visitor:\n  " + "\n  ".join(busy)),
            )
        print(f"[e2e] {named(session.board)} is in use by a visitor; trying the next idle board of its kind")
        return _open(of_kind=kind(session.board))

    _open.next_idle = next_idle

    def _is_working(session) -> tuple[bool, str]:
        """The glance a person gives a board before deciding to use it.

        The camera first, then the terminal: a visitor on the terminal skips
        the test (TerminalBusy propagates), and that must never be reachable
        for a board whose picture is dead.
        """
        # Wait for the picture rather than sampling it once. video.js has to
        # fetch the playlist, buffer a few one-second segments and start
        # decoding; a single sample taken the moment the terminal connects
        # catches readyState 0 every time and calls a healthy board dead.
        if session.board.has_camera is False:
            # Tested for what it has: the page, the web terminal and ssh. A
            # board with a camera that is slow is still a failure, below.
            return _terminal_ready(session, "no camera on this board")
        try:
            live, detail = session.camera.check_live_with_recovery(timeout=45)
        except Exception as exc:  # noqa: BLE001
            return False, f"the camera could not be read ({exc})"
        if not live:
            return False, f"the camera feed never went live ({detail})"
        return _terminal_ready(session, f"the camera feed is live ({detail})")

    def _terminal_ready(session, ok_detail: str) -> tuple[bool, str]:
        try:
            session.terminal.wait_for_prompt(timeout=45)
        except TerminalBusy:
            # Text on the line of a window this login did not make is no visitor of ours to wait out (#74).
            joined = session.terminal.joined_window()
            if joined is not None:
                return False, f"the web terminal {joined}"
            raise
        except TimeoutError as exc:
            return False, f"the web terminal never reached a prompt ({exc})"
        # Before any test types: a window this login did not make is someone else's to type into (#74).
        joined = session.terminal.joined_window()
        if joined is not None:
            return False, f"the web terminal {joined}"
        print(f"[e2e] {named(session.board)}: the web terminal is in {session.terminal.own_window_evidence()}")
        return True, ok_detail

    yield _open

    left_behind = []
    # A picture only of a test that failed (#83): its setup or call, or the evidence check that runs after this
    # teardown; or, below, a window this teardown finds left behind. A skip or a passing run keeps nothing.
    failed = will_fail(request.node, evidence)

    def picture(session):
        try:
            session.snapshot(output_dir / request.node.name / f"{session.board.hostname}.png")
        except Exception as exc:  # noqa: BLE001 - a page that is gone still has to be closed
            print(f"[e2e] no screenshot of {named(session.board)}: {exc}")

    for session in opened:
        if failed:
            picture(session)
        # After the screenshot, so the record shows the terminal as the test left it.
        # A login that is not ended leaves its window in the board's shared tmux
        # session, on a board visitors use, until the board restarts: a failure.
        try:
            leaving = session.terminal.leave()
        except Exception as exc:  # noqa: BLE001 - the page still has to be closed
            leaving = Leaving(False, f"leaving raised {quoted(exc)}")
        print(f"[e2e] {named(session.board)}: the web terminal {leaving.said}")
        if not leaving.closed and leaving.visitor:
            # Nothing typed on a visitor's line, the only reason: setup-pi's
            # tidy closes the window once they go. Never silent (#56).
            _report_left_for_tidy(session.board, leaving)
        elif not leaving.closed:
            left_behind.append(f"{named(session.board)}: {leaving.said}")
            if not failed:
                picture(session)  # the error raised below fails the test: the picture shows the window left
    # Closed only once every window is known: a window left on a later board fails the test, and the recordings of
    # the boards closed before it must be kept for that failure too. Every page is closed even when one close raises
    # (issue 46): the pages after it, and their recordings, are not lost, and a window left behind is still the error.
    close_failures: list[tuple[str, BaseException]] = []
    for session in opened:
        try:
            for kept in session.close(failed=failed or bool(left_behind)):
                print(f"[e2e] {named(session.board)}: the board page's recording is kept: {kept}")
        except Exception as exc:  # noqa: BLE001 - the remaining pages still have to be closed
            print(f"[e2e] {named(session.board)}: closing the board page raised {quoted(exc)}")
            close_failures.append((named(session.board), exc))
    if left_behind:
        also = "".join(f"; closing {board}'s page also raised {quoted(exc)}" for board, exc in close_failures)
        raise WindowLeftBehind("the test left its web terminal window behind on the board: " + "; ".join(left_behind)
                               + also)
    if len(close_failures) == 1:
        raise close_failures[0][1]
    if close_failures:
        raise ExceptionGroup("closing the board pages raised", [exc for _, exc in close_failures])


def _report_left_for_tidy(board, leaving: Leaving) -> None:
    """Print, and list in the job summary, a window left only because a visitor's text was on its line."""
    when = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    line = (
        f"{named(board)}, {when}: left for setup-pi's tidy: a visitor was on the line "
        f"({quoted(leaving.visitor)})"
    )
    print(f"[e2e] {line}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as out:
            out.write(f"- Web terminal window {line}\n")
