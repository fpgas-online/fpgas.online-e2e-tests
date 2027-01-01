"""What a person does on a board page, as procedures that record evidence.

Each journey takes an open BoardSession and an EvidenceLog and does one thing
a user does -- watch the camera, use the terminal, follow the ssh
instructions, press Reset -- recording what it saw. The one-board tests in
tests/shared and the whole-site audit both call these, so the audit measures
exactly what the tests measure and nothing else.

A journey stops at the first ground-truth failure (the log raises), and
carries on past a failed claim so that it still gets to look at reality.
"""

from __future__ import annotations

import datetime
import re
import shlex
import time
from pathlib import Path
from urllib.parse import urlsplit

from e2e import acorn, inuse, ipv6, loader, pagestate, presscheck, presslog, releasefixtures
from e2e.camera import CameraNotShown, ClockOrder, box_verdict, player_name
from e2e.evidence import EvidenceLog
from e2e.picker import named
from e2e.quote import quoted
from e2e.registrywatch import RegistryWatch, cut_time, listed_verdict, offered_verdict
from e2e.registrywatch import verdict as registry_verdict
from e2e.session import BoardSession
from e2e.sites import NO_PICTURE_SITES, PAGE_STATE_SITES, SITES
from e2e.sshbanner import parse_instructions
from e2e.sshclient import (
    SETUP_PI_VERSION,
    UNKNOWN_TERM,
    SshFailed,
    SshNoBannerPassword,
    SshUnreachable,
    log_in_with_the_printed_command,
    said_unknown_terminal,
)
from e2e.terminal import TMUX_STARTED, TerminalBusy, TerminalNotOwn

# /proc/uptime is exactly two floats on one line: seconds up, seconds idle.
# Anchored, because an unanchored number picks up the clock in the prompt
# ("06:25:33 pi@pi2:~ $" yields 33) and a plausible-looking wrong answer is
# worse than no answer.
UPTIME = re.compile(r"^\s*(\d+\.\d+)\s+\d+\.\d+\s*$", re.MULTILINE)

# What the board page says about itself while it reboots: the kernel "can take
# up to 2 minutes", and the video feed runs about 60s behind. The waits below
# come from those numbers rather than from guesses.
BOOT_BUDGET = 300.0

# The camera step of a board whose fleet registry entry lists no camera (Board.has_camera).
NO_CAMERA = "no camera on this board"

# The least height, in CSS pixels, at which a person can use the camera and the terminal, and the window they are
# measured in: an ordinary laptop's. On 12 December 2026 both were 158 px high for part of a day (#26).
USABLE_HEIGHT = 300
LAPTOP = {"width": 1280, "height": 900}


def page_names_the_board(session: BoardSession, evidence: EvidenceLog) -> None:
    """The page that opened is the board's page, and it says what hardware it is.

    A person choosing a board needs both: a heading that stops at the hostname
    leaves them to guess what they are about to program. welland's heading is the
    board's name ("acorn-sycamore -- Acorn CLE-215+") and carries the hostname as
    data-hostname; older builds' reads "Accessing pi-sw2-p37 -- Digilent Arty A7-35T".
    """
    board = session.board
    first = session.page.locator("h1").first
    heading = first.inner_text(timeout=10_000)
    named = first.get_attribute("data-hostname", timeout=10_000)
    if named is not None:
        evidence.claim(
            f"the page is {board.hostname}'s", named == board.hostname, detail=f"its heading carries {quoted(named)}"
        )
        evidence.claim(
            "the page says what FPGA board is fitted",
            heading.strip() not in ("", board.hostname),
            detail=f"heading reads {quoted(heading)}",
        )
        # "acorn-sycamore — Acorn CLE-215+" here is "acorn-sycamore Acorn CLE-215+" there
        evidence.claim(
            "the page names the board the index named",
            heading.replace("—", " ").split() == board.fpga_board.split(),
            detail=f"heading reads {quoted(heading)}; the index said {quoted(board.fpga_board)}",
        )
        return
    evidence.claim(
        f"the page heading names {board.hostname}",
        board.hostname in heading,
        detail=f"heading reads {quoted(heading)}",
    )
    after_name = heading.split(board.hostname, 1)[-1].strip(" -\u2014\u2013:") if board.hostname in heading else ""
    evidence.claim(
        "the page says what FPGA board is fitted",
        bool(after_name) or bool(board.fpga_board),
        detail=f"heading reads {quoted(heading)}; the index said {quoted(board.fpga_board)}",
    )


def camera_is_live(session: BoardSession, evidence: EvidenceLog, timeout: float = 60.0) -> None:
    """A live picture, using the page's own "Restart the video" button if needed.

    Recovering, not just waiting: a stuck player never starts however long
    you wait, and calls a healthy camera dead about a quarter of the time.
    """
    board, camera = session.board, session.camera
    if board.has_camera is False:
        # Nothing to watch, and nothing to fail: the other steps stand on their own.
        evidence.claim(
            f"{named(board)}: {NO_CAMERA}",
            True,
            detail="the fleet registry lists no camera for it, so the camera step is not run",
        )
        return
    live, detail = camera.check_live_with_recovery(timeout=timeout)
    evidence.ground_truth(
        f"{named(board)}'s camera is showing a live picture",
        live,
        # player_state() is DOM internals, which no user sees. It belongs in
        # the detail of a failure, not in the record of what proved a pass.
        detail=detail if live else f"{detail}; player {camera.player_state()}",
    )


def camera_and_terminal_are_large_enough(session: BoardSession, evidence: EvidenceLog) -> None:
    """In a laptop's window the camera's picture and the terminal are high enough to use.

    Measured on the same page opened a second time, with the terminal's own
    address blocked: the frame is there at its size, and no second client
    joins the shared terminal, nor does a resize of ours redraw it for a
    visitor who is typing.
    """
    page = session.page.context.new_page()
    try:
        page.route("**/wssh/**", lambda route: route.abort())
        page.set_viewport_size(LAPTOP)
        page.goto(session.page.url, wait_until="load")
        measured = {"terminal": _height(page, "#wssh_if")}
        if session.board.has_camera is not False:
            try:
                measured["camera"] = _height(page, session.camera.on(page).video_selector())
            except CameraNotShown as exc:
                measured["camera"] = (None, str(exc))
    finally:
        page.close()
        session.page.bring_to_front()  # the next journey reads its terminal by clipboard and screenshot
    for what, (height, detail) in measured.items():
        evidence.claim(
            f"the {what} is at least {USABLE_HEIGHT} px high in a {LAPTOP['width']}x{LAPTOP['height']} window",
            height is not None and height >= USABLE_HEIGHT,
            detail=detail,
        )


def _height(page, selector: str) -> tuple[float | None, str]:
    box = page.locator(selector).first.bounding_box(timeout=10_000)
    if box is None:
        return None, f"{selector} is not displayed"
    return box["height"], f"{selector} is {box['height']:.0f} px high"


def terminal_reaches_the_board(session: BoardSession, evidence: EvidenceLog, timeout: float = 45.0) -> None:
    """The web terminal gives a prompt on the board the page says it is."""
    board, terminal = session.board, session.terminal
    try:
        terminal.wait_for_prompt(timeout=timeout)
    except TimeoutError as exc:
        evidence.ground_truth("the web terminal reaches a shell prompt", False, detail=str(exc))

    # The terminal is a canvas, so this also proves all three readings agree:
    # the WebSocket bytes, the clipboard copy, and OCR of the pixels. The
    # name must be a line of its own in the output: tmux's status line also
    # carries the hostname, and a repaint of it is not `hostname` answering.
    hostname = terminal.run("hostname")
    shown, detail = hostname.shows(board.hostname)
    evidence.ground_truth(
        "the web terminal reaches the board the page says it is",
        shown and board.hostname in hostname.lines(),
        detail=f"{detail}; output lines {quoted(hostname.lines())}",
    )

    uptime = terminal.run("uptime -p")
    shown, detail = uptime.shows("up")
    evidence.ground_truth("the Pi answers a second command", shown, detail=detail)


def pages_are_older(url: str) -> bool:
    """Is `url` at a site whose board pages are older than e2e.sites.PAGE_STATE_SITES's? Its box may still write the
    Pi's ssh line in the words before site f5cd66c (e2e.statuslog.OLD_SSH_UP, issue 93)."""
    return site_of(url) not in PAGE_STATE_SITES


def site_of(url: str) -> str:
    """The name e2e.sites gives the site `url` is on, or its host when it is none of them."""
    host = urlsplit(url).netloc
    return next((name for name, base in SITES.items() if urlsplit(base).netloc == host), host)


def state_line_says_ready(session: BoardSession, evidence: EvidenceLog) -> None:
    """The line under the title says the board passed its boot check and is running: the line the site writes for an
    offered board whose check passed, and the only one (e2e.pagestate, issue 91). Any other line the page can give
    (restarting, offline, not offered) is wrong for a board that was just picked as working; a line in no wording the
    site was read for fails with the place each wording was taken from."""
    line = session.page.locator(pagestate.STATE_LINE)
    count = line.count()
    site = site_of(session.page.url)
    if site not in PAGE_STATE_SITES:
        # an older board page (e2e.sites.PAGE_STATE_SITES): nothing to read, unless it now has the line
        evidence.claim(
            f"{site}'s board page has no state line, as e2e.sites.PAGE_STATE_SITES says",
            count == 0,
            detail=f"{count} elements {pagestate.STATE_LINE}: add {site} to PAGE_STATE_SITES" if count else
            "the state line and the heartbeat are not checked there",
        )
        return
    if count != 1:
        evidence.claim(
            "the board page has its state line",
            False,
            detail=f"{count} elements {pagestate.STATE_LINE}, where {pagestate.PASSED_FROM} writes one",
        )
        return
    reading = pagestate.read_state_line(line.inner_text(timeout=10_000))
    evidence.claim(
        "the board page's state line says the board passed its boot check",
        reading.ready,
        detail=f"it reads {quoted(reading.text)}: {reading.kind}, by the wording of {reading.source}",
    )


def status_log_stays_connected(session: BoardSession, evidence: EvidenceLog) -> None:
    """The status log's socket stays open across a heartbeat, and the site answers it (site issue 308).

    The page sends its first heartbeat 25 s after the socket opened and takes a socket silent for 10 s more as dead
    (e2e.pagestate.HEARTBEAT_MS, ANSWER_MS): so this waits until the first answer, or until the page would have
    given up on it, counted from when the socket opened. Run last, the wait is what the test's other steps did not
    already spend: about 25 s less their time, and at most 37 s.
    """
    if site_of(session.page.url) not in PAGE_STATE_SITES:
        return  # an older board page (e2e.sites.PAGE_STATE_SITES); state_line_says_ready said so
    frames = session.frames
    opened = frames.opened_at()
    if opened is None:
        evidence.claim("the board page opened its status socket", False, detail=f"no socket to {pagestate.SOCKET_PATH}")
        return
    began = time.monotonic()
    deadline = opened + (pagestate.HEARTBEAT_MS + pagestate.ANSWER_MS) / 1000 + 2
    while not any(f.what == "answered" for f in frames.frames) and time.monotonic() < deadline:
        session.page.wait_for_timeout(500)
    waited = time.monotonic() - began
    ok, detail = pagestate.heartbeat_verdict(frames.frames, time.monotonic())
    print(f"[e2e] {named(session.board)}: waited {waited:.1f} s for the status socket's heartbeat; {detail}")
    evidence.claim(
        "the board page's status socket answered its heartbeat and stayed open",
        ok,
        detail=f"{detail}; this test waited {waited:.1f} s for it",
    )
    lost = pagestate.lost_lines(session.status.text())
    evidence.claim(
        "the status log never says its socket was lost",
        not lost,
        detail=f"lines: {quoted(lost)} ({pagestate.NO_ANSWER_FROM}; {pagestate.CLOSED_FROM})" if lost else "none",
    )


def poe_status_is_reported(session: BoardSession, evidence: EvidenceLog, timeout: float = 30.0) -> str:
    """Press "Check PoE" and read what the status box says. Returns "on", "off" or "".

    The box is the site talking about itself, so this is a claim. The one
    cross-check available to a person is the picture: a camera that is
    streaming is running on a Pi that has power, so a box that says "off"
    under a live picture is wrong.
    """
    board, status, page = session.board, session.status, session.page
    baseline = status.text()
    page.click(f"#status{board.port}")
    # Only what the click added counts: an old line from before the click is
    # not an answer to it, and neither is "checking status: <port>", which
    # only says the question was asked.
    state, detail = status.wait_for_poe_state(baseline, timeout=timeout)
    evidence.claim("the status box reports the PoE state after 'Check PoE'", bool(state), detail=detail)
    if state == "off":
        live, picture = session.camera.check_live(timeout=15)
        evidence.claim(
            "the status box does not say 'off' under a live picture",
            not live,
            detail=f"the box says PoE off; {picture}",
        )
    return state


class SshPortUnreachable(AssertionError):
    """The ssh port the page prints could not be reached at all (refused, timed out, no route, or silence).

    Nothing else: not a name that does not resolve, a refused password, a banner without a
    password, a missing prompt, a wrong board, or a page that failed.
    """


class SshBannerHasNoPassword(AssertionError):
    """The printed ssh command reached the board's password prompt, but the banner shown before it holds no password.

    Nothing else: not an unreachable port, a refused password, a closed
    connection, a missing prompt, a wrong board, or a page that failed.
    """


def command_blocks(page) -> list[str]:
    """The text of every command block (<pre>) on the page, without the copy buttons beside them."""
    return page.locator("pre").all_inner_texts()


def direct_ssh_works(session: BoardSession, evidence: EvidenceLog, known_hosts: Path, timeout: float = 30.0) -> None:
    """The ssh command the page prints, run in a real ssh client, reaches the board."""
    instructions = parse_instructions(session.page.inner_text("body"), command_blocks(session.page))
    evidence.claim(
        "the page prints an ssh command to copy",
        bool(instructions.ssh_command),
        detail=f"page says: {instructions}",
    )
    command = instructions.ssh_command
    target = f"{instructions.user}@{instructions.host}"
    if command:
        # As ssh reads it: the port after -p (joined or not), and user@host last.
        words = shlex.split(command)
        port = next((w[2:] or nxt for w, nxt in zip(words, words[1:] + [""]) if w.startswith("-p")), "")
        evidence.claim(
            "the printed command uses the port, user and host the page states",
            port == str(instructions.port) and words[-1] == target,
            detail=f"command {quoted(command)}; the page states port {instructions.port}, {target}",
        )
    _logs_in_to_the_board(command, session, evidence, known_hosts, timeout)


def direct_ssh_works_over_ipv6(
    session: BoardSession, evidence: EvidenceLog, known_hosts: Path, timeout: float = 30.0
) -> None:
    """The page's ssh command, made to use IPv6, reaches the same board.

    The page names the site, not an address, so a visitor whose network has
    IPv6 uses it without knowing. Ask e2e.ipv6.why_not before opening a board
    for this: it says whether IPv6 can be tried from here.
    """
    printed = parse_instructions(session.page.inner_text("body"), command_blocks(session.page)).ssh_command
    try:
        command = ipv6.over_ipv6(printed)
    except ValueError as exc:
        evidence.claim("the page prints an ssh command that can use IPv6", False, detail=str(exc))
        return
    _logs_in_to_the_board(command, session, evidence, known_hosts, timeout)


def _logs_in_to_the_board(
    command: str, session: BoardSession, evidence: EvidenceLog, known_hosts: Path, timeout: float
) -> None:
    board = session.board
    try:
        login = log_in_with_the_printed_command(
            command, ["hostname", SETUP_PI_VERSION], known_hosts, timeout=timeout
        )
    except SshUnreachable as exc:
        evidence.ground_truth(
            f"`{command}` logs in with the banner's password", False, detail=str(exc), error=SshPortUnreachable
        )
        return
    except SshNoBannerPassword as exc:
        evidence.ground_truth(
            f"`{command}` logs in with the banner's password", False, detail=str(exc), error=SshBannerHasNoPassword
        )
        return
    except (SshFailed, ValueError) as exc:  # reached the port but no login, or not an ssh command: other failures
        evidence.ground_truth(f"`{command}` logs in with the banner's password", False, detail=str(exc))
        return
    evidence.ground_truth(
        f"`{command}` logs in with the banner's password", True, detail=f"the banner read {quoted(login.banner)}"
    )
    # Which setup-pi made the login's tmux setup: a note for the reader, not a claim (#122).
    print(f"[e2e] setup-pi on the board: {quoted(login.outputs.get(SETUP_PI_VERSION, 'not read'))}")
    remote = login.outputs["hostname"]
    evidence.ground_truth(
        "ssh reached the board the page said it would",
        board.hostname in remote.split(),
        detail=f"page said {quoted(board.hostname)}, `hostname` over ssh printed {quoted(remote)}",
    )


# Run in the plain shell a login with an unknown terminal gets (#122): $TMUX empty, a bash, and a login shell.
# Asked of bash itself, not read from $0: setup-pi's `exec bash -l` from zsh leaves $0 "bash", without the dash sshd
# gives a login shell (review of PR 139, checked in a pty).
PLAIN_SHELL_CHECK = 'echo "tmux:[$TMUX] bash:[${BASH_VERSION:+yes}] login:$(shopt -q login_shell && echo yes)"'
PLAIN_SHELL = "tmux:[] bash:[yes] login:yes"


def unknown_terminal_gets_a_plain_shell(
    session: BoardSession, evidence: EvidenceLog, known_hosts: Path, timeout: float = 30.0
) -> None:
    """The page's ssh command from a terminal the Pi does not know: setup-pi says so and gives a plain bash (#122).

    The docs promise this fallback (setup-pi's .zprofile): tmux cannot draw on such a terminal, so the login would
    end at once; it gets a bash outside the shared session instead, and a line that says why and how to join."""
    command = parse_instructions(session.page.inner_text("body"), command_blocks(session.page)).ssh_command
    try:
        login = log_in_with_the_printed_command(
            command, [PLAIN_SHELL_CHECK], known_hosts, timeout=timeout, term=UNKNOWN_TERM
        )
    except TerminalNotOwn as exc:  # tmux started, and its window is not this login's: no plain shell
        evidence.ground_truth("the login is a plain bash, outside the shared tmux session", False, detail=str(exc))
        return
    except (SshFailed, ValueError) as exc:
        evidence.ground_truth(f"`{command}` logs in with TERM={UNKNOWN_TERM}", False, detail=str(exc))
        return
    evidence.ground_truth(
        f"`{command}` logs in with TERM={UNKNOWN_TERM}", True, detail=f"the banner read {quoted(login.banner)}"
    )
    evidence.ground_truth(
        f"setup-pi says the board does not know the terminal {quoted(UNKNOWN_TERM)}",
        said_unknown_terminal(login.transcript, UNKNOWN_TERM),
        detail=f"after the password the Pi printed {quoted(' | '.join(login.first_lines))}",
    )
    shown = login.outputs.get(PLAIN_SHELL_CHECK, "").strip()
    tmux = any(sign in login.transcript for sign in TMUX_STARTED)
    evidence.ground_truth(
        "the login is a plain bash, outside the shared tmux session",
        shown == PLAIN_SHELL and not tmux,
        detail=f"`{PLAIN_SHELL_CHECK}` printed {quoted(shown)}; tmux's start {'was' if tmux else 'was not'} seen",
    )


def _uptime_seconds(terminal, evidence: EvidenceLog, when: str) -> float:
    out = terminal.run("cat /proc/uptime")
    match = UPTIME.search(out.text)
    evidence.ground_truth(
        f"the Pi reported its uptime {when}",
        match is not None,
        detail=f"terminal showed {quoted(out.text)}",
    )
    seconds = float(match.group(1))
    # Cross-check the number itself on the screen, not a full stop that any
    # prompt would satisfy.
    shown, detail = out.shows(match.group(1))
    evidence.ground_truth(f"the uptime is legible on screen {when}", shown, detail=detail)
    return seconds


class DisruptionRefused(AssertionError):
    """The board must not be disrupted (a protected device, or an identity that could not be established)."""


def require_may_disrupt(session: BoardSession, press: str) -> None:
    """Ask, just now, whether this board may be disrupted; raise, doing nothing, if not.

    Called immediately before each disruptive action (`press` names it, as "the Reset"), so a device that changed
    hostname since the run began is judged by what it is now (DisruptionRefused), and a board a visitor came to since
    the run's first check is left alone (presscheck.InUseBeforePress, issue 146). The in-use check is asked only once
    the identity check passed: nothing is typed on a board that may not be touched.
    """
    if session.refusal_check is None:
        raise DisruptionRefused("refused: no identity check was attached to this board, so nothing disruptive is done")
    why = session.refusal_check()
    if why:
        raise DisruptionRefused(f"refused: {why}")
    if session.inuse_check is None:
        raise DisruptionRefused("refused: no in-use check was attached to this board, so nothing disruptive is done")
    presscheck.check_before_press(session, press)


def click_and_confirm(page, selector: str) -> None:
    """Click, and answer "OK" if the page asks first.

    The board page asks before a reset since fpgas.online-site issue 217, and Playwright answers "Cancel" to a question
    nobody listens for. An older page does not ask: then the listener is taken off again, so that it answers no later
    question.
    """

    def accept(dialog):
        dialog.accept()

    page.on("dialog", accept)
    try:
        page.click(selector)  # returns after the question is answered
    finally:
        page.remove_listener("dialog", accept)


def reset_power_cycles_the_board(session: BoardSession, evidence: EvidenceLog) -> None:
    """Does "turn it off and on again" actually turn the board off and on again?

    The claim is the status box. The ground truth is that the camera stops
    seeing a live picture -- the camera runs on the Pi, so the feed dying IS
    the Pi dying -- and that the Pi's own uptime went backwards afterwards.
    Around the Reset: the gateway's power lines, the state line and the registry's row (e2e.pagestate,
    e2e.registrywatch; issue 91).
    """
    board, page, camera, terminal = session.board, session.page, session.camera, session.terminal
    name = named(board)

    live, detail = camera.check_live(timeout=60)
    evidence.ground_truth(f"{name}'s camera feed is live before the reset", live, detail=detail)

    try:
        terminal.wait_for_prompt(timeout=45)
    except TimeoutError as exc:
        evidence.ground_truth("the web terminal works before the reset, so uptime can be read", False, detail=str(exc))
    before = _uptime_seconds(terminal, evidence, "before the reset")

    # The board's row in the site's registry, in rounds from before the click to the end (e2e.registrywatch): a
    # restart is never an outage there. A board whose row cannot be found is not reset.
    site = urlsplit(page.url)
    watch = RegistryWatch(f"{site.scheme}://{site.netloc}", board.hostname)
    try:
        watch.start()
    except Exception as exc:  # noqa: BLE001 - whatever stops the watch stops the Reset, and is the reason
        evidence.claim("the site's registry lists the board, so its row can be watched through the Reset", False,
                       detail=str(exc))
        return
    cycles: list[pagestate.PowerCycle] = []
    pressed: list[float] = []  # the click's time, once the Reset was pressed
    try:
        _reset_and_boot(session, evidence, before, cycles, pressed)
        read_the_card_after_the_reset(session, evidence, watch, cycles)
    finally:
        samples = watch.stop()
        ok, detail = registry_verdict(samples)
        evidence.claim("the registry never called the board offline (attention or missing) during the Reset", ok,
                       detail=detail)
        # The claims that need a power cut, only when the Reset was pressed: a press refused before it was made (the
        # board in use, the run's own window, the identity) makes no cut to place, and is its own skip or failure. A
        # press that was made keeps both claims, and a cut not read still fails them.
        if pressed:
            ok, detail = registry_offered(cycles, samples)
            evidence.claim("the registry did not offer the board from the power cut until its new boot's check passed",
                           ok, detail=detail)
            ok, detail = board_list_offered(cycles, samples, list(watch.listings))
            evidence.claim(
                "the board list did not offer the board from the power cut until the registry offered it again",
                ok, detail=detail)


# The Acorn card's own reading after a Reset (e2e-tests issue 168): what it is called in the press log and the evidence,
# and how long the registry may take, after the uptime read, to show the board's new boot checked.
CARD_READ = "the PCIe read after the Reset"
CARD_BACK = "the card is back on the PCIe bus after the Reset"
REGISTRY_BACK_WAIT = 180.0


def back_after(sample, cut: datetime.datetime) -> bool:
    """Is this registry read the board's new boot, checked: operational, offered, check "pass" set after the cut?"""
    # `cut` is the start of the second the gateway's off line names, and the power went off somewhere in that second,
    # while the registry dates its check to the fraction: a check dated within that second may precede the cut, so only
    # one dated from the next second on is the new boot's. A new boot's check comes a boot's time later, not within it.
    return (not sample.error and sample.offered is True and sample.condition == "operational"
            and sample.check == "pass" and sample.check_at is not None
            and sample.check_at >= cut + datetime.timedelta(seconds=1))


def _card_not_read(session: BoardSession, why: str) -> None:
    """The card was not read, because typing on the board then could reach someone: said in the log and the press
    log (the daily run's summary, as a "checked:" line: it is no press), and no claim either way."""
    presslog.record(f"{named(session.board)}: {CARD_READ}: not read at {inuse.now_utc()}: {why}")


def read_the_card_after_the_reset(session: BoardSession, evidence: EvidenceLog, watch, cycles: list) -> None:
    """For a board the run would load (an Acorn CLE-215+, acorn_fixture_for), the card's own reading after the Reset:
    load.md step 2's listing (acorn.IDENTIFY), judged by acorn.identify, once and only once. Besides it only the in-use
    check's own marker and its exit-status read are typed (presscheck.check_before_press, as before a press): no
    detach, no rescan, no load, no write.

    In order: the gateway's cut must have been read, so that the registry's new boot can be told from its old one;
    the registry watch must show the board back (back_after) within REGISTRY_BACK_WAIT, or the card is not read and
    that fails; the run's terminal must be in its own window, or TerminalNotOwn is raised with nothing typed (a
    failure, as everywhere, #74); and the board must read idle at the in-use check just before the listing
    (require_may_disrupt), or the listing is not typed, which is said and is no claim (not a skip: the Reset was
    pressed, PR 159). A card that is not listed, or not the design on a CLE-215+, fails the Reset test.
    """
    board, terminal = session.board, session.terminal
    if acorn_fixture_for(board) is None:
        return
    if not cycles:
        evidence.ground_truth(CARD_BACK, False, detail="not read: the gateway's off line was not read, so the "
                              "registry's new boot cannot be told from the boot before the Reset")
        return
    near = watch.samples[0].at if watch.samples and watch.samples[0].at else datetime.datetime.now(datetime.UTC)
    cut = cut_time(cycles[0].off_at, near)
    back = watch.wait_for(lambda s: back_after(s, cut), REGISTRY_BACK_WAIT)
    if back is None:
        last = watch.samples[-1].said() if watch.samples else "no read"
        evidence.ground_truth(CARD_BACK, False, detail=(
            f"not read: the registry did not show the board operational, offered and checked after the cut within "
            f"REGISTRY_BACK_WAIT ({REGISTRY_BACK_WAIT:.0f} s) of the uptime read; its last read: {last}"))
        return
    joined = terminal.joined_window()
    if joined is not None:  # the run's own terminal is in a window it did not make: a failure, as everywhere (#74)
        raise TerminalNotOwn(f"before {CARD_READ}, nothing typed: {joined}")
    try:
        require_may_disrupt(session, CARD_READ)
        seen = terminal.run(acorn.IDENTIFY)
    except (presscheck.InUseBeforePress, TerminalBusy) as exc:  # a visitor on the board, or on the shell's line
        _card_not_read(session, f"{exc}; so the listing was not typed")
        return
    except DisruptionRefused as exc:
        evidence.ground_truth(CARD_BACK, False, detail=f"not read: {exc}")
        return
    ok, detail = acorn.identify(seen.text)
    shown = " | ".join(line.strip() for line in seen.text.splitlines() if line.strip()) or "nothing"
    evidence.ground_truth(CARD_BACK, ok, detail=(
        f"`{acorn.IDENTIFY}` printed {quoted(shown)}; expected acorn.DESIGN_ID with acorn.CLE215P_SUBSYSTEM "
        f"(acorn.identify): {detail}; the registry showed the new boot checked at {back.said()}"))


def registry_offered(cycles: list[pagestate.PowerCycle], samples: list) -> tuple[bool, str]:
    """The registry's offered claim (e2e-tests issue 108), placed at the gateway's off line; it fails when that line
    was not read or no read has a time, as then the window cannot be placed."""
    if not cycles:
        return False, "the gateway's off line was not read, so the cut cannot be placed"
    if not samples or samples[0].at is None:
        return False, "the registry was never read with a time"
    return offered_verdict(samples, cut_time(cycles[0].off_at, samples[0].at))


def board_list_offered(cycles: list[pagestate.PowerCycle], samples: list, listings: list) -> tuple[bool, str]:
    """The board list's offered claim (e2e-tests issue 108), placed at the gateway's off line as registry_offered's is;
    it fails when that line was not read or the list was never read with a time."""
    if not cycles:
        return False, "the gateway's off line was not read, so the cut cannot be placed"
    if not listings or listings[0].at is None:
        return False, "the board list was never read with a time"
    return listed_verdict(listings, samples, cut_time(cycles[0].off_at, listings[0].at))


def _reset_and_boot(
    session: BoardSession,
    evidence: EvidenceLog,
    before: float,
    cycles: list[pagestate.PowerCycle],
    pressed: list[float],
) -> None:
    """Press Reset, and follow the board through the power cut and its boot: reset_power_cycles_the_board's middle.
    The click's time goes in `pressed` just before the click, so the claims that need a cut are recorded only when it
    was made (or may have been); the gateway's power cycle, once read, is put in `cycles`, so the registry's claim
    can place the cut even when a later step raises."""
    board, page, camera, status, terminal = (
        session.board,
        session.page,
        session.camera,
        session.status,
        session.terminal,
    )
    name = named(board)
    # Everything the box says from here on is a consequence of the click. The
    # box accumulates and the click itself makes the page re-ask for the PoE
    # state, so without this baseline the status assertion matches text the
    # click produced whether or not the port was ever switched.
    require_may_disrupt(session, "the Reset")
    # The page draws its camera-lost box only over a low-latency view that had a picture (site PR 334, `lose`).
    try:
        shown_before = player_name(camera.video_selector())
    except CameraNotShown as exc:  # no picture shown before the press: no box to expect
        shown_before = f"none ({exc})"
    whep_before = shown_before == "WHEP"
    baseline = status.text()
    clicked_at = time.monotonic()
    pressed.append(clicked_at)  # from here the press may have been made: every claim that needs the cut is kept
    presslog.note(f"{name}: Reset pressed")
    click_and_confirm(page, f"#reset{board.port}")

    seen, detail = status.wait_for_reset_report(baseline, timeout=30)
    evidence.claim("the status box reports the PoE port being switched", seen, detail=detail)

    box_seen: list[tuple[datetime.datetime, str]] = []
    cycle = _power_cycle_is_told(session, evidence, baseline, box_seen=box_seen)
    if cycle is not None:
        cycles.append(cycle)
    cut = cycle.off_at if cycle is not None else None
    if cut is not None and site_of(page.url) in NO_PICTURE_SITES and whep_before:
        ok, detail = box_verdict(box_seen[0] if box_seen else None, cut)
        evidence.claim("the page put its camera-lost box over the picture at the cut, with the cut's times", ok,
                       detail=detail)
    elif cut is not None and site_of(page.url) in NO_PICTURE_SITES:
        evidence.claim("the camera-lost box is not expected: the low-latency view showed no picture before the press, "
                       "and the page draws the box only over one that did", True,
                       detail=f"shown before the press: {shown_before}")

    # Every clock the page shows from here until the picture is back, across both players (issue 104).
    order = ClockOrder()
    stopped, detail = camera.check_stopped(timeout=120, cut=cut, order=order)
    evidence.ground_truth(f"{name} stopped sending video, so it really lost power", stopped, detail=detail)

    returned, detail = camera.check_back_with_recovery(timeout=BOOT_BUDGET, cut=cut, order=order)
    evidence.ground_truth(f"{name}'s camera feed came back, with a clock after the cut", returned, detail=detail)
    ok, detail = order.verdict()
    evidence.claim("the picture never showed a clock older than one it had already shown", ok, detail=detail)

    # Wait for the page to say ssh is back before trying to use it. The Pi has
    # only just rebooted, so clicking "Reconnect the terminal" first gets an authentication
    # failure and no terminal is ever built -- which is what a person would
    # see too, and why the page announces this.
    seen, detail = status.wait_for_ssh_up(baseline, timeout=180, older_site=pages_are_older(page.url))
    evidence.claim("the status box reports the Pi's ssh server coming back", seen, detail=detail)

    # Not just "did it come back" but "did it stay up": right after a reboot
    # the channel can close moments after connecting.
    terminal.wait_until_usable(timeout=300)
    after = _uptime_seconds(terminal, evidence, "after the reset")

    # The reasoning a person does: it cannot have been up for longer than the
    # time since I pressed the button. That is the whole test; "uptime went
    # backwards" is not, because a board that was rebooted ten minutes ago
    # and is rebooted again now has a larger uptime after than before, and
    # a fixed ceiling fails a slow but perfectly good power cycle.
    elapsed = time.monotonic() - clicked_at
    evidence.ground_truth(
        "the Pi booted after the button was pressed",
        booted_since_the_press(after, elapsed),
        detail=f"uptime {after:.1f}s (was {before:.1f}s), {elapsed:.1f}s since the click",
    )


def booted_since_the_press(uptime: float, elapsed: float) -> bool:
    """Has the Pi been up for less time than has passed since the press: did it start after it?

    `elapsed` is taken just before the click and read after the uptime, and the Pi's kernel starts only after the
    power comes back, at least pagestate.OFF_SECONDS' low end after the press: so a Pi that restarted always reads
    less, with no margin needed. (Until 25 Dec 2026 the check allowed 30 s more, a margin with no recorded reason,
    while docs/browser-test.md said "less than the time since the press".)
    """
    return uptime < elapsed


def _power_cycle_is_told(
    session: BoardSession,
    evidence: EvidenceLog,
    baseline: str,
    timeout: float = 60.0,
    box_seen: list | None = None,
) -> pagestate.PowerCycle | None:
    """After the click: the pressing page's own log has the gateway's off line and the on line that ends the Reset,
    the power stayed off pagestate.OFF_SECONDS by the gateway's times, and the state line read meanwhile gives the
    same times to the second (e2e.pagestate, issue 91). `timeout` is six times the 10 s off. Returns the cycle, or
    None when the lines did not come. The camera-lost box (e2e.camera.NO_PICTURE), the first time it is seen
    meanwhile, goes into `box_seen` with its words and when (UTC)."""
    status, page = session.status, session.page
    readings: list[pagestate.StateLine] = []

    def read_line() -> None:
        line = page.locator(pagestate.STATE_LINE)
        if line.count() == 1:
            reading = pagestate.read_state_line(line.inner_text(timeout=5_000))
            if not readings or readings[-1].text != reading.text:
                readings.append(reading)

    def look_for_box() -> None:
        if box_seen is None or box_seen:
            return
        try:
            words = session.camera.box_words()
        except Exception:  # noqa: BLE001 - not seeing the box is what box_verdict reports, never an error here
            return
        if words is not None:
            box_seen.append((datetime.datetime.now(datetime.UTC), words))

    deadline = time.monotonic() + timeout
    while True:
        read_line()
        look_for_box()
        current = status.text()
        added = current[len(baseline) :] if current.startswith(baseline) else current
        cycle, why = pagestate.power_cycle(added)
        if cycle is not None or pagestate.POWER_ON_FAILED.search(added) or time.monotonic() >= deadline:
            break
        page.wait_for_timeout(250)
    read_line()  # the on's line and the state line's on come in one message: the line as it is after the log's line

    poller = cycle is not None and cycle.by != "the Reset"
    evidence.claim(
        "the pressing page's status log has the gateway's off line and the on line that ends the Reset",
        cycle is not None,
        detail=(
            f"{quoted(cycle.off_line)}, then {quoted(cycle.on_line)}"
            + (" (the switch poller's on, which also ends a Reset: the Reset's own did not come)" if poller else "")
            if cycle is not None
            else f"{why}; within {timeout:.0f} s"
        ),
    )
    unknown = [r.text for r in readings if r.kind == "unknown"]
    evidence.claim(
        "every state line read during the Reset is in a wording the site was read for",
        not unknown,
        detail=f"not: {quoted(unknown)} ({pagestate.EVERY_WORDING})" if unknown else f"{len(readings)} lines read",
    )
    if cycle is None:
        return None
    low, high = pagestate.OFF_SECONDS
    ok, detail = pagestate.off_time_verdict(cycle)
    evidence.claim(f"the power stayed off {low} to {high} s, by the gateway's own times", ok, detail=detail)
    wrong, compared = pagestate.disagreements(cycle, readings)
    evidence.claim(
        "the state line's cut and on times agree with the gateway's lines to the second",
        not wrong,
        detail=("; ".join(wrong) if wrong else f"{compared} state lines carried the gateway's times, and all agree")
        + f" ({pagestate.POWER_CUT_FROM})",
    )
    return cycle


# -- bitstream upload ---------------------------------------------------------

FIXTURES = Path(__file__).parents[1] / "fixtures"
# What this repo can load with one plain openFPGALoader command, by the FPGA
# type the site shows for the board: (bitstream fixture, openFPGALoader
# arguments). An Acorn is never here: it is loaded only by its own recipe
# (e2e.acorn), with a release fixture (acorn_fixture_for). A type with neither
# has no bitstream in this repo, and the upload is skipped (by the test) or
# marked skipped (by the audit) rather than guessed at.
LOADABLE = {
    "arty": (FIXTURES / "counter_test" / "top.bit", "-b arty"),
}
# Where the page's own scp instructions put files ("...:Uploads"), spelled out
# because the shared tmux session is not necessarily at $HOME: the page's
# "Blink LEDs" button leaves it in ~/Demos/counter_test.
REMOTE = "~/Uploads/top.bit"

# Fractions of the picture (below the clock overlay) whose pixels have to move
# for the board to count as changed, and as still running. Calibrated on ps1
# pi7 on 2026-09-14 with the page's own "Blink LEDs" button, which loads this
# same counter design: with the LEDs still, shots two seconds apart differed
# in 0.0000% of pixels (one blip of 0.0006%); once the counter was running,
# consecutive shots differed by 0.03% to 3%, though about one pair in ten
# was identical, which is why keeps_changing looks at several pairs. The
# change reached the picture about 40s after the click. A later pass on pi9
# saw a genuine pair at 0.018%, so the line is drawn nearer the noise: eight
# times the largest blip seen, a quarter of the smallest real change.
CHANGED = 0.00005
STILL_RUNNING = 0.00005


_ERROR_PAGE = (
    "traceback",
    "server error",
    "exception",
    "not found",
    "forbidden",
    "upload failed",  # the board page's own word for it
    "no answer within",  # submit_upload's
)


def upload_succeeded(page_text: str) -> bool:
    """Does the site's answer report the upload, and nothing gone wrong?"""
    text = page_text.lower()
    return "uploaded" in text and not any(word in text for word in _ERROR_PAGE)


# Where the board page itself answers an upload (fpgas.online-site pibup static/js/upload.js), and how that answer
# begins.
UPLOAD_ANSWER = "#upload-answer"
UPLOAD_DONE = re.compile(r"^\s*(?:Uploaded:|Upload failed)")


def submit_upload(page, timeout: float = 120.0) -> str:
    """Press the form's upload button; returns the text in which the site answers, with the board page open again.

    A page with UPLOAD_ANSWER answers there and stays open: going back would leave the board. An older page goes to
    another page that holds the answer, and has to be brought back.
    """
    if page.locator(UPLOAD_ANSWER).count() == 0:
        page.click("#upform input[type=submit]")
        try:
            page.wait_for_load_state("domcontentloaded")
            return page.inner_text("body")
        finally:
            page.go_back()
    page.click("#upform input[type=submit]")
    deadline = time.monotonic() + timeout
    while True:
        answer = page.inner_text(UPLOAD_ANSWER)
        if UPLOAD_DONE.match(answer):
            return answer
        if time.monotonic() >= deadline:
            return f"no answer within {timeout:.0f}s; the page said: {quoted(answer)}"
        page.wait_for_timeout(500)


def file_is_fresh(text: str, window: int = 600) -> tuple[bool, str]:
    """Was the file written within `window` seconds, by the Pi's own clock?

    `text` is what `date +%s; stat -c %Y FILE` printed: the Pi's clock, then
    the file's mtime, both epoch seconds from the same clock. Comparing the
    mtime against this machine's clock instead would make the answer depend
    on two clocks agreeing, which nothing here checks.
    """
    stamps = re.findall(r"^\s*(\d{9,11})\s*$", text, re.MULTILINE)
    if len(stamps) < 2:
        return False, f"could not read the Pi's clock and the file's mtime from {quoted(text)}"
    now, mtime = int(stamps[-2]), int(stamps[-1])
    age = now - mtime
    return 0 <= age <= window, f"the file is {age}s old by the Pi's own clock (now {now}, mtime {mtime})"


def loadable_for(board) -> tuple[Path, str] | None:
    """The bitstream and loader arguments for a plain one-command load of this board's FPGA type, or None.

    Always None for an Acorn, whatever LOADABLE holds: a plain load with the card on the PCIe bus reboots the host.
    """
    if board.fpga_type == "acorn":
        return None
    return LOADABLE.get(board.fpga_type)


def acorn_fixture_for(board) -> releasefixtures.ReleaseFixture | None:
    """The release fixture the Acorn recipe loads, by the card the site names; None for anything else.

    Only a CLE-215+ has one ("Acorn CLE-215+" on the board page, "Acorn (cle-215+)" on the index). The recipe still
    checks the card itself before it loads anything (e2e.acorn.identify): the label is only what the site says.
    """
    if board.fpga_type != "acorn" or "cle-215+" not in board.fpga_board.lower():
        return None
    return releasefixtures.RELEASE_FIXTURES[("acorn", "cle-215p")]


def can_upload(board) -> bool:
    """Is there something to upload and a way to load it for this board: a plain load or the Acorn recipe?"""
    return loadable_for(board) is not None or acorn_fixture_for(board) is not None


def no_bitstream_reason(board) -> str:
    """Why the upload cannot be tried on this board; used when `loadable_for` is None."""
    return (
        f"{named(board)}: no bitstream fixture or loader command for FPGA type "
        f"{quoted(board.fpga_type)} (the site shows {quoted(board.fpga_board)})"
    )


def _uploaded_file_landed(
    terminal, evidence: EvidenceLog, bitstream: Path, remote: str, size_command: str | None = None
) -> None:
    """After the form's answer: the file is on the Pi at the right size, and was written just now.

    `size_command` lists the size; `ls -l <remote>` when not given, as the Arty journey has always done.
    """
    terminal.reset()
    try:
        terminal.wait_for_prompt(timeout=45)
    except TimeoutError as exc:
        evidence.ground_truth("the web terminal works after the upload", False, detail=str(exc))

    # The size alone does not prove THIS upload landed: the identical file
    # from a previous run, or another user's, satisfies it just as well. A
    # person checks the file is new, so ask when it was written too.
    listing = terminal.run(size_command or f"ls -l {remote}")
    shown, detail = listing.shows(str(bitstream.stat().st_size))
    evidence.ground_truth("the bitstream really landed on the Pi at the right size", shown, detail=detail)

    stamped = terminal.run(f"date +%s; stat -c %Y {remote}")
    fresh, detail = file_is_fresh(stamped.text)
    if fresh:
        # The numbers came off the WebSocket; the mtime has to be on screen too.
        fresh, shown = stamped.shows(detail.rsplit("mtime ", 1)[-1].rstrip(")"))
        detail = f"{detail}; {shown}"
    evidence.ground_truth("the file on the Pi was written just now, not left over from before", fresh, detail=detail)


def _posted(session: BoardSession, page) -> str:
    """The upload form posted, and the site's answer; the window from just before the POST to that answer noted as the
    run's own ~/Uploads change (presscheck: the tool's own-window rule). No answer, no note: the change, if any, then
    counts as someone's at the next check, the safe side."""
    start = time.monotonic()
    answer = submit_upload(page)
    presscheck.note_own_change(session.board.hostname, start, time.monotonic())
    return answer


def upload_programs_the_board(session: BoardSession, evidence: EvidenceLog) -> None:
    """Can a person upload a bitstream through the form and see it running?

    The claim is the site's answer. The ground truth is that the file really
    landed on the Pi at the right size and just now, that openFPGALoader
    really programmed the part, and that the LEDs visibly changed and are
    moving.

    Known limitation: counter_test/top.bit is the same bitstream the "Blink
    LEDs" button loads, so the camera proves "the LEDs changed and are
    counting" but not "this upload is what is running".

    An Acorn CLE-215+ goes through its own recipe instead (acorn_upload_programs_the_board), never the plain load.
    """
    fixture = acorn_fixture_for(session.board)
    if fixture is not None:
        acorn_upload_programs_the_board(session, evidence, fixture)
        return
    loadable = loadable_for(session.board)
    if loadable is None:
        raise ValueError(no_bitstream_reason(session.board))
    bitstream, loader_args = loadable
    page, terminal, camera = session.page, session.terminal, session.camera

    live, detail = camera.check_live_with_recovery(timeout=60)
    evidence.ground_truth("the camera is live before the upload", live, detail=detail)
    before, before_selector = camera.shot_with_selector()

    require_may_disrupt(session, "the upload")
    page.set_input_files("#upform input[type=file]", str(bitstream))
    # Read the rendered text, not the HTML source. A site running with DEBUG=True renders a failed upload as Django's
    # technical traceback, whose visible text contains both "handle_uploaded_file" and the request URL with pino= in
    # it. Only an answer that reports the upload and is not an error counts.
    answer = _posted(session, page)
    evidence.claim(
        "the upload form reports success, not an error",
        upload_succeeded(answer),
        detail=f"it showed: {quoted(answer, head=400)}",
    )
    _uploaded_file_landed(terminal, evidence, bitstream, REMOTE)

    programming = terminal.run(f"openFPGALoader {loader_args} {REMOTE}", timeout=180)
    status, detail = terminal.exit_status()
    # Exit status 0 alone is not a load: openFPGALoader exits 0 with `done 0` when the FPGA did not configure
    # (e2e.loader, from its source). The visitor's page says only `done 1` counts.
    loaded_ok, loaded_detail = loader.loaded(programming.text, status)
    evidence.ground_truth(
        "openFPGALoader programmed the FPGA",
        loaded_ok,
        detail=f"{loaded_detail} ({detail}); output: {quoted(programming.text, tail=400)}",
    )

    # The feed runs about a minute behind, so keep watching rather than
    # comparing one shot taken the moment programming finished.
    changed, detail = camera.wait_for_change(before, before_selector, threshold=CHANGED, timeout=120)
    evidence.ground_truth("the board looks different from before the upload", changed, detail=detail)

    counting, detail = camera.keeps_changing(threshold=STILL_RUNNING)
    evidence.ground_truth("the design is visibly running, not frozen", counting, detail=detail)


def acorn_upload_programs_the_board(
    session: BoardSession, evidence: EvidenceLog, fixture: releasefixtures.ReleaseFixture
) -> None:
    """Can a person upload a design through the form and load it onto an Acorn CLE-215+, as the visitor's page says?

    The recipe and its gates are e2e.acorn's. The claim is the site's answer to the upload. The ground truth is the
    file on the Pi, `done 1` from openFPGALoader as the evidence that the load happened, and the design's PCI ID after
    the rescan as the evidence that the card came back. The camera shows nothing here: the ready design is what a
    converted card already runs from its flash. Raises e2e.acorn.CardNotEligible, having changed nothing, for a card
    that is not a converted CLE-215+.
    """
    bitstream = releasefixtures.fetch(fixture)
    page, terminal = session.page, session.terminal
    try:
        terminal.wait_for_prompt(timeout=45)
    except TimeoutError as exc:
        evidence.ground_truth("the web terminal works before the upload", False, detail=str(exc))

    def upload() -> None:
        # Returns only once the file was shown written just now (the ground truths raise otherwise): the recipe
        # deletes the file only then, so a refused upload never deletes a file of that name that is not ours.
        page.set_input_files("#upform input[type=file]", str(bitstream))
        answer = _posted(session, page)
        evidence.claim(
            "the upload form reports success, not an error",
            upload_succeeded(answer),
            detail=f"it showed: {quoted(answer, head=400)}",
        )
        remote = acorn.uploaded_path(fixture.asset)
        # Not `ls -l`: its one line repeats this long path, and the terminal takes it for the echo and cuts it.
        _uploaded_file_landed(terminal, evidence, bitstream, remote, size_command=f"stat -c %s {remote}")

    acorn.load_through_the_terminal(
        terminal,
        evidence,
        fixture.asset,
        upload=upload,
        # Asked before anything is typed (before the identifying lspci), and again immediately before the detach.
        may_disrupt=lambda press: require_may_disrupt(session, press),
        # The delete of the uploaded file is the run's own ~/Uploads change too (presscheck).
        note_change=lambda start, end: presscheck.note_own_change(session.board.hostname, start, end),
        wait=lambda seconds: page.wait_for_timeout(seconds * 1000),
    )
