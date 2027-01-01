"""Loading a design onto an Acorn, as the visitor's page does it, with gates.

The commands are the visitor docs' (fpgas.online-docs `docs/user/boards/acorn/load.md` and its include
`docs/boards/acorn/inc/gpiochip0.inc`); tests/unit/test_acorn_docs_pin.py pins them to a vendored copy of those
pages' console blocks. This module holds what to type and the decisions over what came back, with no terminal in it,
so that every decision is tested on recorded output. The driver that types them is `load_through_the_terminal`.

The one thing that must never happen is a load with the card still on the PCIe bus: load.md's failure table says the
host then drops the terminal and reboots, and a reboot empties /home/pi. So the loader is typed only after the
detach gate (`detach_gate`) passed: a positive token that the card's sysfs entry is gone, in every reading, and an
lspci listing that is empty in every reading and in the uncut stream, with both exit statuses 0.
"""

from __future__ import annotations

import contextlib
import re
import time
from collections.abc import Callable

from e2e import loader, ocr, presslog
from e2e.evidence import EvidenceLog
from e2e.quote import quoted
from e2e.terminal import TerminalBusy, TerminalLost

SLOT = "0001:01:00.0"
# How identify() begins its answer when lspci lists no card at all; e2e.daily_full reads it (issue 143).
NO_CARD = "no card on the bus at"
# fpgas.online-docs docs/boards/acorn/overview/design.md: the fpgas.online Acorn design is `10ee:7021`, and "The board
# is named in the PCI subsystem ID: `1e24:021f` for a CLE-215+ and `1e24:0101` for a CLE-101." (e2e/docquotes.py)
DESIGN_ID = "10ee:7021"
CLE215P_SUBSYSTEM = "1e24:021f"
CLE101_SUBSYSTEM = "1e24:0101"

# -- what is typed, from load.md and its include ---------------------------------------------------------------------

IDENTIFY = f"lspci -vnn -s {SLOT} | head -2"  # load.md step 2
GPIODETECT = "sudo gpiodetect"  # gpiochip0.inc
LS_GPIOCHIP0 = "ls -l /dev/gpiochip0"  # gpiochip0.inc
DETACH = f"echo 1 | sudo tee /sys/bus/pci/devices/{SLOT}/remove"  # load.md step 3
# load.md step 6: openFPGALoader leaves three of the four JTAG pins driven (test-designs issue 120), so they are put
# back to inputs after the load, before the card is looked for again.
RELEASE_PINS = "for p in 8 9 10 11; do sudo pinctrl set $p ip pd; done"
WAIT = "sleep 1"  # load.md step 7: "Wait one second, then rescan the bus and list the card again." (e2e/docquotes.py)
RESCAN = "echo 1 | sudo tee /sys/bus/pci/rescan"  # load.md step 7
# load.md step 7's listing. It is also the detach gate's: step 3 gives no command of its own to show that the card is
# gone, and this is the page's own command that lists that one slot.
LIST = f"lspci -nn -s {SLOT}"
# NOT in the docs: the detach gate's positive check. An absence alone is not enough, because the terminal's readings
# can lose a line (tests/unit/test_acorn_gate.py), so the gate needs a token that is printed only when the card's
# sysfs entry is gone. A visitor would type `test ! -e /sys/bus/pci/devices/0001:01:00.0 && echo card-is-off-the-bus`;
# the token is split by quotes here, as WebTerminal.LEAVE_COMMAND's marker is, so that the echo of the command never
# carries it. (`ls` of the path would not do: its error repeats the path, and the terminal then takes it for the echo.)
SYSFS_ENTRY = f"/sys/bus/pci/devices/{SLOT}"
GONE_TOKEN = "card-is-off-the-bus"
ABSENT = f"test ! -e {SYSFS_ENTRY} && echo card-is-''off-the-bus"
PINS = "10:9:11:8"


def link_command(chip: int) -> str:
    """gpiochip0.inc's link: "The line below is for `gpiochip15`: put your chip's number in place of 15."

    (e2e/docquotes.py)
    """
    if chip <= 0:
        raise ValueError(f"gpiochip0 is never linked to gpiochip{chip}: that is itself, or no chip")
    return f"sudo ln -sfn /dev/gpiochip{chip} /dev/gpiochip0"


def load_command(path: str) -> str:
    """load.md step 5, with the uploaded file in the place it gives (e2e/docquotes.py).

    "Load the design into SRAM: your file with the first command, its name in place of `design.bit`, or the ready one
    with the second."
    """
    return f"openFPGALoader --cable libgpiod --pins {PINS} {path}"


# Only a plain file name: no slash, no glob, no space, nothing the shell would expand or split, and not an option.
_SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.bit")


def uploaded_path(name: str) -> str:
    """Where the page's upload button puts a file (load.md step 1; e2e/docquotes.py).

    "Upload the file with the page's upload button, which puts it in `/home/pi/Uploads/` on the host."

    Spelled from the home directory because the shared shell need not be in it. Raises ValueError for a name that
    could make the path, or a command built from it, reach any other file.
    """
    if not _SAFE_NAME.fullmatch(name):
        raise ValueError(f"refused: {name!r} is not a plain .bit file name")
    return f"~/Uploads/{name}"


def cleanup_command(name: str) -> str:
    """Delete exactly the uploaded file: one fixed path, no glob, `--` before it."""
    return f"rm -f -- {uploaded_path(name)}"


# -- the decisions ---------------------------------------------------------------------------------------------------

_ID = re.compile(r"\[([0-9a-f]{4}:[0-9a-f]{4})\]")


def _lines(output: str) -> list[str]:
    return [line.strip() for line in output.replace("\r", "").split("\n") if line.strip()]


def _lspci_lines(output: str) -> list[str]:
    """lspci's lines, with a line glued to the slot's line taken off it again at its "Subsystem:".

    The terminal reader can give two lines as one, with no break between them (issue 54; run 51582748739 read
    `lspci -vnn`'s "... Device [10ee:7021]" and "\tSubsystem: ... Device [1e24:021f]" as one line, issue 95).
    lspci writes "Subsystem:" only at the start of a line of its own, so where it stands inside one, a line began.
    """
    return [part.strip() for line in _lines(output) for part in re.split(r"(?=Subsystem:)", line) if part.strip()]


def _slot_id(output: str) -> str | None:
    """The vendor:device lspci printed for SLOT, the one [xxxx:xxxx] on its line, or None.

    The class ("[0580]") has no colon, so it is not one. None when the line holds two: lines glued some other way,
    whose IDs cannot be told apart.
    """
    for line in _lspci_lines(output):
        if line.startswith(f"{SLOT} "):
            ids = _ID.findall(line)
            return ids[0] if len(ids) == 1 else None
    return None


def identify(output: str) -> tuple[bool, str]:
    """Is the card a converted CLE-215+: the design's ID with the CLE-215+ subsystem? And what was seen.

    Anything else is not loaded: a CLE-101, which the ready design takes off the bus until a Reset (load.md step 5);
    a card on another image, which a load would not leave as found; no card; or output this does not recognise.
    """
    if not _lines(output):
        return False, f"{NO_CARD} {SLOT}: lspci printed nothing"
    device = _slot_id(output)
    subsystem = next(
        (ids[-1] for line in _lspci_lines(output) if line.startswith("Subsystem:") and (ids := _ID.findall(line))), None
    )
    shown = " | ".join(_lines(output))
    if device is None:
        return False, f"lspci did not list {SLOT}: {quoted(shown)}"
    if device != DESIGN_ID:
        return False, f"the card runs another image ({device}, not the design's {DESIGN_ID}): {quoted(shown)}"
    if subsystem is None:
        return False, f"the card shows {device} but no Subsystem line, so which card it is is unknown: {quoted(shown)}"
    if subsystem == CLE101_SUBSYSTEM:
        return False, f"a CLE-101 ({device}, subsystem {subsystem}), not a converted CLE-215+: {quoted(shown)}"
    if subsystem != CLE215P_SUBSYSTEM:
        return False, f"subsystem {subsystem}, not a CLE-215+'s {CLE215P_SUBSYSTEM}: {quoted(shown)}"
    return True, f"a converted CLE-215+: {device}, subsystem {subsystem}"


def detach_gate(listing, listing_status: int | None, absent, absent_status: int | None) -> tuple[bool, str]:
    """The gate before the loader. True only when every one of these holds, and why not when one does not:

    - `ABSENT` printed GONE_TOKEN in every reading (websocket, clipboard, screen) and exited 0: the positive pass;
    - `LIST` exited 0, printed nothing in any reading, and its uncut stream (`listing.raw`) carries no PCI ID, so no
      card line was cut away with a prompt or an echo it was glued to;
    - neither stream is empty or unread.
    `listing` and `absent` are what WebTerminal.run returned for LIST and ABSENT. A stray character stops a harmless
    run; a card line missed would reboot the host.
    """
    problems = []
    if listing_status != 0:
        problems.append(f"`{LIST}` exit status {listing_status}, not 0")
    for name in ("websocket", "clipboard", "ocr_text"):
        text = getattr(listing, name)
        if text.strip():
            problems.append(f"`{LIST}` printed {quoted(ocr.normalise(text))} in the {name} reading")
    stream = ocr.strip_ansi(listing.raw)
    if not stream.strip():
        problems.append(f"no stream was read for `{LIST}`, so a card line cannot be ruled out")
    elif ids := _ID.findall(stream):
        problems.append(f"the stream `{LIST}` produced carries PCI IDs {ids}: the card is still listed")
    if not absent.raw.strip():
        problems.append(f"no stream was read for `{ABSENT}`")
    else:
        shown, detail = absent.shows(GONE_TOKEN)
        if not shown:
            problems.append(f"`{ABSENT}` did not show {GONE_TOKEN!r} in every reading: {detail}")
    if absent_status != 0:
        problems.append(f"`{ABSENT}` exit status {absent_status}, not 0")
    if problems:
        return False, "the card cannot be shown to be off the bus: " + "; ".join(problems)
    return True, (
        f"{SYSFS_ENTRY} is gone ({GONE_TOKEN!r} in all three readings, exit status 0) and `{LIST}` lists nothing in "
        "any reading or in its stream (exit status 0)"
    )


_GPIODETECT_LINE = re.compile(r"^gpiochip(\d+) \[([^\]]*)\]")


def rp1_chip(output: str) -> int | None:
    """The number of the chip `gpiodetect` lists as `pinctrl-rp1`, the header's GPIO chip, or None.

    None too when the output names two different numbers for it (a repainted screen holding an older listing).
    """
    found = set()
    # Each of gpiodetect's lines starts "gpiochipN [": where that stands inside a line, the terminal reader glued two
    # (issue 54, as lspci's in issue 95), and a line began.
    for line in (part for whole in _lines(output) for part in re.split(r"(?=gpiochip\d+ \[)", whole)):
        match = _GPIODETECT_LINE.match(line.strip())
        if match and match.group(2) == "pinctrl-rp1":
            found.add(int(match.group(1)))
    return found.pop() if len(found) == 1 else None


# A whole `ls -l` line: the type and nine permission characters first, so the echo `ls -l /dev/gpiochip0` is not one.
_LS_ENTRY = re.compile(
    r"^(?P<kind>[cl])[rwxsStT-]{9}\S*\s.*\s/dev/gpiochip0(?: -> (?:/dev/)?gpiochip(?P<target>\d+))?$"
)


def uncut(output) -> str:
    """The whole stream WebTerminal.run saw for a command (TerminalOutput.raw), as lines, nothing cut away.

    Read where the cut readings lose a line: `ls -l /dev/gpiochip0` prints the path the command names, so the terminal
    takes its only line for the echo and cuts it. The echo and the prompt stay in this text, so only a decision that
    cannot mistake them for output may read it (gpiochip0 and rp1_chip, whose lines they never match).
    """
    return ocr.as_lines(output.raw)


def gpiochip0(output: str) -> tuple[str, int | None]:
    """What `ls -l /dev/gpiochip0` says it is: ("device", None), ("link", N), ("missing", None) or ("unknown", None).

    "unknown" too when the text shows two different answers (a repainted screen holding an older listing).
    """
    found = set()
    for line in _lines(output):
        if "No such file or directory" in line and "/dev/gpiochip0" in line:
            found.add(("missing", None))
        match = _LS_ENTRY.match(line)
        if match is None:
            continue
        if match.group("kind") == "c" and match.group("target") is None:
            found.add(("device", None))
        elif match.group("kind") == "l" and match.group("target") is not None:
            found.add(("link", int(match.group("target"))))
        else:
            found.add(("unknown", None))
    return found.pop() if len(found) == 1 else ("unknown", None)


def gpiochip0_action(gpiodetect: str, ls: str) -> tuple[str, str]:
    """gpiochip0.inc's rule: "ok" (skip the link), "link" (make it), or "stop" (do not load), and why.

    The include: skip the link if `ls -l` shows `-> gpiochipN` with N the number of `pinctrl-rp1`, or `gpiodetect`
    lists `gpiochip0` itself as `pinctrl-rp1`; if `/dev/gpiochip0` is missing or another chip, link it.
    """
    chip = rp1_chip(gpiodetect)
    kind, target = gpiochip0(ls)
    if chip is None:
        return "stop", f"gpiodetect lists no pinctrl-rp1, so the header's GPIO chip is unknown: {quoted(gpiodetect)}"
    if kind == "unknown":
        return "stop", f"could not tell what /dev/gpiochip0 is from {quoted(ls)}"
    if chip == 0:
        if kind == "device":
            return "ok", "gpiodetect lists gpiochip0 itself as pinctrl-rp1"
        return "stop", f"gpiochip0 is pinctrl-rp1 but /dev/gpiochip0 is {kind} {target}: {quoted(ls)}"
    if kind == "link" and target == chip:
        return "ok", f"/dev/gpiochip0 is a link to gpiochip{chip}, pinctrl-rp1"
    seen = {"device": "another chip's device", "link": f"a link to gpiochip{target}", "missing": "missing"}[kind]
    return "link", f"/dev/gpiochip0 is {seen}; pinctrl-rp1 is gpiochip{chip}"


def came_back(output: str) -> tuple[bool, str]:
    """After the rescan: does `lspci -nn -s SLOT` list the design's ID again?"""
    device = _slot_id(output)
    shown = " | ".join(_lines(output)) or "nothing"
    return device == DESIGN_ID, f"lspci shows {quoted(shown)}"


# -- the driver ------------------------------------------------------------------------------------------------------

# load.md step 7 waits one second (`sleep 1`, typed as the page gives it) before the rescan, and none between the rescan
# and the listing. The rescan enumerates the bus before it returns, so a card whose link is up shows at once; the
# tries repeat only the listing, and cover a link that trains a little later. They do not repeat the rescan. Five
# tries two seconds apart: ten seconds in all, short enough that a card which is not coming back is reported at once.
RESCAN_TRIES = 5
RESCAN_INTERVAL = 2.0  # seconds
LOAD_TIMEOUT = 180.0  # seconds: the same as the Arty load in e2e.journeys, as the plan gives; Phase 2 measures it

OFF_THE_BUS = (
    "the card is off the PCIe bus until a person resets it. Nothing more was done to it: no further rescan, no reset, "
    "no power cycle"
)


class CardNotEligible(Exception):
    """The card is not a converted CLE-215+, so nothing is loaded: a skip, not a failure. Nothing was changed."""


def load_through_the_terminal(
    terminal,
    evidence: EvidenceLog,
    name: str,
    *,
    upload: Callable[[], None],
    may_disrupt: Callable[[str], None],
    note_change: Callable[[float, float], None],
    wait: Callable[[float], None],
) -> None:
    """Load the file `name`, uploaded by `upload`, onto the board's Acorn: load.md's steps, with gates.

    In order:
      1. the card must be a converted CLE-215+ (`identify`), or CardNotEligible is raised and nothing is changed;
         `may_disrupt("the load")` is asked first, before anything is typed;
      2. `upload()`, which uploads the file through the page and returns only once the file was shown written just
         now; `may_disrupt(press)` (raises when the board must not be disrupted) is asked before anything is typed;
      3. gpiochip0 made the header's GPIO chip, as the include says, or stop. This comes before the detach, not after
         it as on the page: it does not touch the card, and a stop here then leaves the card on the bus;
      4. `may_disrupt("the detach")`, then the detach, and the GATE (`detach_gate`), or the loader is never typed;
      5. the load, judged by e2e.loader.loaded (exit status 0 and `done 1`), and failed too when its capture line
         shows `isc_done 0` (e2e-tests issue 132);
      6. once the loader returned to the prompt, loaded or not, the JTAG pins put back to inputs (`RELEASE_PINS`),
         its exit status read; after a failed load, the wait, one rescan and listing, recorded, then the failure;
      7. the wait (`sleep 1`), the rescan, and the listing until it shows the design's ID, RESCAN_TRIES times; then
         the pins' exit status is judged.
    A failure at any step raises (through `evidence`) and nothing later is typed but the cleanup: the uploaded file is
    deleted by its exact path whatever happened, once `upload()` has shown that this run wrote it, and a delete that
    held is told to `note_change(start, end)`, the run's own ~/Uploads change (e2e.presscheck). `wait(seconds)`
    waits between listings.
    """
    cleanup = cleanup_command(name)  # validated before anything is typed
    may_disrupt("the load")
    seen = terminal.run(IDENTIFY)
    eligible, detail = identify(seen.text)
    if not eligible:
        raise CardNotEligible(detail)
    evidence.ground_truth("the card is a converted Acorn CLE-215+", True, detail=detail)

    ours, finished = False, False
    try:
        upload()
        ours = True  # upload() returns only once the file was shown written just now, by this run
        _gpiochip0(terminal, evidence)
        _detach_load_rescan(terminal, evidence, uploaded_path(name), may_disrupt, wait)
        finished = True
    finally:
        if ours:
            started = time.monotonic()
            deleted, why = _delete(terminal, cleanup)
            if deleted:  # the run's own ~/Uploads change: from just before the `rm` to its prompt back (presscheck)
                note_change(started, time.monotonic())
        else:
            deleted, why = (
                False,
                (
                    "not deleted: the upload's checks did not show that this run wrote the file just now, so a file of "
                    "that name there may not be ours"
                ),
            )
        if finished:
            evidence.ground_truth("the uploaded file was deleted from ~/Uploads", deleted, detail=why)
        else:
            # Recorded, but the failure already on its way out is the one that is raised.
            with contextlib.suppress(AssertionError):
                evidence.ground_truth("the uploaded file was deleted from ~/Uploads", deleted, detail=why)


def _gpiochip0(terminal, evidence: EvidenceLog) -> None:
    detected = terminal.run(GPIODETECT)
    listed = terminal.run(LS_GPIOCHIP0)
    action, detail = gpiochip0_action(detected.text, uncut(listed))
    if action == "stop":
        evidence.ground_truth(
            "gpiochip0 can be made the header's GPIO chip (pinctrl-rp1)",
            False,
            detail=f"{detail}; stopped before the card was detached, so the card is still on the bus",
        )
    if action == "ok":
        evidence.ground_truth("gpiochip0 is the header's GPIO chip (pinctrl-rp1); no link needed", True, detail=detail)
        return
    chip = rp1_chip(detected.text)
    terminal.run(link_command(chip))
    again = terminal.run(LS_GPIOCHIP0)
    evidence.ground_truth(
        f"the test linked /dev/gpiochip0 to gpiochip{chip}, pinctrl-rp1, as the page says",
        gpiochip0(uncut(again)) == ("link", chip),
        detail=f"before: {detail}; after `{link_command(chip)}`, ls shows {quoted(ocr.normalise(uncut(again)))}",
    )


def _detach_load_rescan(terminal, evidence: EvidenceLog, path: str, may_disrupt, wait) -> None:
    may_disrupt("the detach")  # immediately before the one step that changes the card
    presslog.note("the Acorn load began (the card's detach)")
    try:
        terminal.run(DETACH)
    except (TerminalBusy, TerminalLost):
        raise  # raised before anything was typed: the card is untouched
    except TimeoutError as exc:
        evidence.ground_truth("the detach returned to a prompt", False, detail=f"{exc}; perhaps {OFF_THE_BUS}")
    try:
        _gated_load_and_rescan(terminal, evidence, path, wait)
    except (TerminalBusy, TerminalLost, TimeoutError) as exc:
        # After the detach a terminal that will not take a command is not a visitor to skip for: the card was taken
        # off the bus by this test, and stays off it.
        evidence.ground_truth("the terminal stayed usable after the detach", False, detail=f"{exc}; {OFF_THE_BUS}")


def _gated_load_and_rescan(terminal, evidence: EvidenceLog, path: str, wait) -> None:
    listing = terminal.run(LIST)
    listing_status, listing_read = terminal.exit_status()
    absent = terminal.run(ABSENT)
    absent_status, absent_read = terminal.exit_status()
    gone, detail = detach_gate(listing, listing_status, absent, absent_status)
    # What each exit status showed in every reading, so that a stop on an unreadable status says why (issue 98). Only
    # the words: what passes and what stops is detach_gate's alone. The outcome first, the readings after it.
    readings = f"exit status after `{LIST}`: {listing_read}; exit status after `{ABSENT}`: {absent_read}"
    evidence.ground_truth(
        "the card is off the PCIe bus before the load",
        gone,
        detail=f"{detail}; {readings}" if gone else f"{detail}; the loader was not started; {readings}",
    )

    programming = terminal.run(load_command(path), timeout=LOAD_TIMEOUT)
    status, status_detail = terminal.exit_status()
    loaded, loaded_detail = loader.loaded(programming.text, status)
    # The whole capture line (e2e-tests issue 132), read here so that the load is judged by it too. ISC_DONE low with
    # DONE high fails the load at once: no recorded load that ended so brought the card back (the record is issue
    # 132's). Only that: a line that is missing or cannot be read is judged by loader.loaded alone, as before (no
    # `done 1` read, so a failed load). The plain loads of other boards (journeys.py) keep loader.loaded alone.
    seen = loader.capture(programming.text)
    captured = loader.describe(seen)
    if loaded and seen is not None and seen.isc_done == 0:
        loaded, loaded_detail = False, f"{loaded_detail}; isc_done 0, in the loader's last capture: {captured}"
    # load.md step 6, whatever the load did: the loader drove the pins either way. A command that cannot be typed or
    # does not return is folded into what is reported, never raised over the load's own result (the load is judged
    # next, with its output); after it nothing more is typed but the cleanup.
    try:
        terminal.run(RELEASE_PINS)
        pins_status, pins_read = terminal.exit_status()
        pins_lost = None
        # The loop's exit status is that of its last `pinctrl` (pin 11); only a read-back would show all four.
        pins = f"`{RELEASE_PINS}` (load.md step 6): exit status {pins_status} ({pins_read})"
    except (TerminalBusy, TerminalLost, TimeoutError) as exc:
        pins_status, pins_lost = None, exc
        pins = f"`{RELEASE_PINS}` (load.md step 6) could not be typed or did not return ({exc}); {OFF_THE_BUS}"
    # The whole capture line, as its own record (e2e-tests issue 132): what a recurrence needs, from the log alone.
    evidence.claim(
        "openFPGALoader printed its last capture line (isc_done, isc_ena, init, done)",
        seen is not None,
        detail=captured,
    )
    failed_after = ""
    if not loaded:
        failed_after = f"; {pins}" + ("" if pins_lost else f"; {_after_a_failed_load(terminal, evidence)}")
    evidence.ground_truth(
        "openFPGALoader programmed the FPGA (`done 1`, exit status 0)",
        loaded,
        detail=f"{loaded_detail} ({status_detail}); output: {quoted(programming.text, tail=400)}{failed_after}",
    )
    if pins_lost:
        evidence.ground_truth("the terminal took the page's pins command (load.md step 6)", False, detail=pins)

    terminal.run(WAIT)
    terminal.run(RESCAN)
    shown = ""
    for attempt in range(1, RESCAN_TRIES + 1):
        listing = terminal.run(LIST)
        back, shown = came_back(listing.text)
        if back:
            on_screen, screen_detail = listing.shows(DESIGN_ID)
            evidence.ground_truth(
                f"the card came back on the PCIe bus after the rescan ({DESIGN_ID})",
                on_screen,
                detail=f"{shown} on try {attempt} of {RESCAN_TRIES}; {screen_detail}. This shows that the card is "
                "configured and back on the bus, not that the load happened: `done 1` shows that",
            )
            # Judged after the card was looked for, so that a failure here never leaves the card unlooked-for.
            evidence.ground_truth(
                "the page's command to put the JTAG pins back to inputs returned exit status 0",
                pins_status == 0,
                detail=pins,
            )
            return
        if attempt < RESCAN_TRIES:
            wait(RESCAN_INTERVAL)
    evidence.ground_truth(
        f"the card came back on the PCIe bus after the rescan ({DESIGN_ID})",
        False,
        detail=f"after {RESCAN_TRIES} tries {RESCAN_INTERVAL:.0f} s apart {shown}. The card did not come back: "
        "it is off the PCIe bus until a person resets it. Nothing else was done: no reset, no power cycle; "
        f"{pins}; the loader's last capture: {captured}",
    )


def _after_a_failed_load(terminal, evidence: EvidenceLog) -> str:
    """After a load that failed but returned to the prompt: one rescan and listing, recorded, and what they showed.

    The likeliest failures (the GPIO chip, a missing file, JTAG not answering) leave the FPGA on its flash image, and
    load.md's "Check" says that a design without PCIe shows no line after the rescan, so a rescan does no harm, and
    the card is given its chance to be left as found. Never after a timeout (the loader may still hold the line) nor
    on a busy line: WebTerminal.run refuses that, and the refusal is reported here rather than raised over the load's
    failure.
    """
    try:
        terminal.run(WAIT)  # load.md step 7, as after a load that worked
        terminal.run(RESCAN)
        listing = terminal.run(LIST)
    except (TerminalBusy, TerminalLost, TimeoutError) as exc:
        return f"the rescan after it could not be typed or did not return ({exc}); {OFF_THE_BUS}"
    back, shown = came_back(listing.text)
    with contextlib.suppress(AssertionError):  # recorded; the load's failure is what is raised
        evidence.ground_truth(
            f"after the failed load, the rescan brought the card back on the PCIe bus ({DESIGN_ID})", back, shown
        )
    if back:
        return f"after it one rescan was typed, and the card is back on the bus: {shown}"
    return f"after it one rescan was typed, and the card did not come back ({shown}): {OFF_THE_BUS}"


def _delete(terminal, command: str) -> tuple[bool, str]:
    """Type the cleanup; never raises, so that it cannot hide the failure it may run after."""
    try:
        terminal.run(command)
        status, detail = terminal.exit_status()
    except Exception as exc:  # noqa: BLE001 - reported, and the run fails on it or on what came before
        return False, f"`{command}` could not be run: {type(exc).__name__}: {exc}"
    return status == 0, f"`{command}`: exit status {status} ({detail})"
