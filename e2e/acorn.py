"""Loading a design onto an Acorn, as the visitor's page does it, with gates.

The commands are the visitor docs' (fpgas.online-docs `docs/user/boards/acorn/load.md` and its include
`docs/boards/acorn/inc/gpiochip0.inc`); tests/unit/test_acorn_docs_pin.py pins them to a vendored copy of those
pages' console blocks. This module holds what to type and the decisions over what came back, with no terminal in it,
so that every decision is tested on recorded output. The driver that types them is `load_through_the_terminal`.

The one thing that must never happen is a load with the card still on the PCIe bus: load.md's failure table says the
host then drops the terminal and reboots, and a reboot empties /home/pi. So the loader is typed only after `lspci`
printed nothing for the card's slot.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Callable

from e2e import loader
from e2e.evidence import EvidenceLog
from e2e.terminal import TerminalBusy, TerminalLost

SLOT = "0001:01:00.0"
# fpgas.online-docs docs/boards/acorn/overview/design.md: the fpgas.online Acorn design is `10ee:7021`, and "the board
# is named in the PCI subsystem ID: `1e24:021f` for a CLE-215+ and `1e24:0101` for a CLE-101".
DESIGN_ID = "10ee:7021"
CLE215P_SUBSYSTEM = "1e24:021f"
CLE101_SUBSYSTEM = "1e24:0101"

# -- what is typed, from load.md and its include ---------------------------------------------------------------------

IDENTIFY = f"lspci -vnn -s {SLOT} | head -2"  # load.md step 2
GPIODETECT = "sudo gpiodetect"  # gpiochip0.inc
LS_GPIOCHIP0 = "ls -l /dev/gpiochip0"  # gpiochip0.inc
DETACH = f"echo 1 | sudo tee /sys/bus/pci/devices/{SLOT}/remove"  # load.md step 3
RESCAN = "echo 1 | sudo tee /sys/bus/pci/rescan"  # load.md step 6
# load.md step 6's listing. It is also the detach gate's: step 3 says only "the card no longer shows in `lspci`", and
# this is the page's own command that lists that one slot, so every command typed is one the page gives.
LIST = f"lspci -nn -s {SLOT}"
PINS = "10:9:11:8"


def link_command(chip: int) -> str:
    """gpiochip0.inc's link, "for `gpiochip15`: put your chip's number in place of 15"."""
    if chip <= 0:
        raise ValueError(f"gpiochip0 is never linked to gpiochip{chip}: that is itself, or no chip")
    return f"sudo ln -sfn /dev/gpiochip{chip} /dev/gpiochip0"


def load_command(path: str) -> str:
    """load.md step 5, with the uploaded file "in place of `design.bit`"."""
    return f"openFPGALoader --cable libgpiod --pins {PINS} {path}"


# Only a plain file name: no slash, no glob, no space, nothing the shell would expand or split, and not an option.
_SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.bit")


def uploaded_path(name: str) -> str:
    """Where the page's upload button puts a file (load.md step 1: "into `/home/pi/Uploads/`").

    Spelled from the home directory because the shared shell need not be in it. Raises ValueError for a name that
    could make the path, or a command built from it, reach any other file.
    """
    if not _SAFE_NAME.fullmatch(name) or ".." in name:
        raise ValueError(f"refused: {name!r} is not a plain .bit file name")
    return f"~/Uploads/{name}"


def cleanup_command(name: str) -> str:
    """Delete exactly the uploaded file: one fixed path, no glob, `--` before it."""
    return f"rm -f -- {uploaded_path(name)}"


# -- the decisions ---------------------------------------------------------------------------------------------------

_ID = re.compile(r"\[([0-9a-f]{4}:[0-9a-f]{4})\]")


def _lines(output: str) -> list[str]:
    return [line.strip() for line in output.replace("\r", "").split("\n") if line.strip()]


def _slot_id(output: str) -> str | None:
    """The vendor:device lspci printed for SLOT: the last [xxxx:xxxx] on its line (the first is the class)."""
    for line in _lines(output):
        if line.startswith(f"{SLOT} "):
            ids = _ID.findall(line)
            return ids[-1] if ids else None
    return None


def identify(output: str) -> tuple[bool, str]:
    """Is the card a converted CLE-215+: the design's ID with the CLE-215+ subsystem? And what was seen.

    Anything else is not loaded: a CLE-101, which the ready design takes off the bus until a Reset (load.md step 5);
    a card on another image, which a load would not leave as found; no card; or output this does not recognise.
    """
    if not _lines(output):
        return False, f"no card on the bus at {SLOT}: lspci printed nothing"
    device = _slot_id(output)
    subsystem = next(
        (ids[-1] for line in _lines(output) if line.startswith("Subsystem:") and (ids := _ID.findall(line))), None
    )
    shown = " | ".join(_lines(output))
    if device is None:
        return False, f"lspci did not list {SLOT}: {shown!r}"
    if device != DESIGN_ID:
        return False, f"the card runs another image ({device}, not the design's {DESIGN_ID}): {shown!r}"
    if subsystem is None:
        return False, f"the card shows {device} but no Subsystem line, so which card it is is unknown: {shown!r}"
    if subsystem == CLE101_SUBSYSTEM:
        return False, f"a CLE-101 ({device}, subsystem {subsystem}), not a converted CLE-215+: {shown!r}"
    if subsystem != CLE215P_SUBSYSTEM:
        return False, f"subsystem {subsystem}, not a CLE-215+'s {CLE215P_SUBSYSTEM}: {shown!r}"
    return True, f"a converted CLE-215+: {device}, subsystem {subsystem}"


def detached(output: str) -> tuple[bool, str]:
    """The gate before the loader: True only when `lspci -nn -s SLOT` printed nothing at all.

    Any text is a reason not to load: the card's line, or anything this cannot tell from it. A stray line that is not
    the card stops a harmless run; the card's line read wrongly would reboot the host.
    """
    lines = _lines(output)
    if not lines:
        return True, f"lspci lists nothing at {SLOT}: the card is off the bus"
    if _slot_id(output) is not None or any(line.startswith(SLOT) for line in lines):
        return False, f"the card is still on the bus after the detach: {' | '.join(lines)!r}"
    return False, f"lspci printed something, so the card cannot be shown to be off the bus: {' | '.join(lines)!r}"


_GPIODETECT_LINE = re.compile(r"^gpiochip(\d+) \[([^\]]*)\]")


def rp1_chip(output: str) -> int | None:
    """The number of the chip `gpiodetect` lists as `pinctrl-rp1`, the header's GPIO chip, or None."""
    for line in _lines(output):
        match = _GPIODETECT_LINE.match(line)
        if match and match.group(2) == "pinctrl-rp1":
            return int(match.group(1))
    return None


_LS_ENTRY = re.compile(r"^(?P<kind>[cl])\S*\s.*\s/dev/gpiochip0(?: -> (?:/dev/)?gpiochip(?P<target>\d+))?$")


def gpiochip0(output: str) -> tuple[str, int | None]:
    """What `ls -l /dev/gpiochip0` says it is: ("device", None), ("link", N), ("missing", None) or ("unknown", None)."""
    lines = _lines(output)
    if any("No such file or directory" in line for line in lines):
        return "missing", None
    for line in lines:
        match = _LS_ENTRY.match(line)
        if match is None:
            continue
        if match.group("kind") == "c" and match.group("target") is None:
            return "device", None
        if match.group("kind") == "l" and match.group("target") is not None:
            return "link", int(match.group("target"))
    return "unknown", None


def gpiochip0_action(gpiodetect: str, ls: str) -> tuple[str, str]:
    """gpiochip0.inc's rule: "ok" (skip the link), "link" (make it), or "stop" (do not load), and why.

    The include: skip the link if `ls -l` shows `-> gpiochipN` with N the number of `pinctrl-rp1`, or `gpiodetect`
    lists `gpiochip0` itself as `pinctrl-rp1`; if `/dev/gpiochip0` is missing or another chip, link it.
    """
    chip = rp1_chip(gpiodetect)
    kind, target = gpiochip0(ls)
    if chip is None:
        return "stop", f"gpiodetect lists no pinctrl-rp1, so the header's GPIO chip is unknown: {gpiodetect!r}"
    if kind == "unknown":
        return "stop", f"could not tell what /dev/gpiochip0 is from {ls!r}"
    if chip == 0:
        if kind == "device":
            return "ok", "gpiodetect lists gpiochip0 itself as pinctrl-rp1"
        return "stop", f"gpiochip0 is pinctrl-rp1 but /dev/gpiochip0 is {kind} {target}: {ls!r}"
    if kind == "link" and target == chip:
        return "ok", f"/dev/gpiochip0 is a link to gpiochip{chip}, pinctrl-rp1"
    seen = {"device": "another chip's device", "link": f"a link to gpiochip{target}", "missing": "missing"}[kind]
    return "link", f"/dev/gpiochip0 is {seen}; pinctrl-rp1 is gpiochip{chip}"


def came_back(output: str) -> tuple[bool, str]:
    """After the rescan: does `lspci -nn -s SLOT` list the design's ID again?"""
    device = _slot_id(output)
    shown = " | ".join(_lines(output)) or "nothing"
    return device == DESIGN_ID, f"lspci shows {shown!r}"


# -- the driver ------------------------------------------------------------------------------------------------------

# load.md gives no delay between the rescan and the listing. The rescan enumerates the bus before it returns, so a
# card whose link is up shows at once; the tries only cover a link that trains a little later. Five tries two seconds
# apart: ten seconds in all, short enough that a card which is not coming back is reported at once.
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
    may_disrupt: Callable[[], None],
    wait: Callable[[float], None],
) -> None:
    """Load the file `name`, uploaded by `upload`, onto the board's Acorn: load.md's steps, with gates.

    In order:
      1. the card must be a converted CLE-215+ (`identify`), or CardNotEligible is raised and nothing is changed;
      2. `may_disrupt()` (raises when the board must not be disrupted), then `upload()`, which uploads the file
         through the page and checks that it landed;
      3. gpiochip0 made the header's GPIO chip, as the include says, or stop. This comes before the detach, not after
         it as on the page: it does not touch the card, and a stop here then leaves the card on the bus;
      4. `may_disrupt()` again, the detach, and the GATE: `lspci` must list nothing at SLOT, or the loader is never
         typed;
      5. the load, judged by e2e.loader.loaded (exit status 0 and `done 1`);
      6. the rescan, and the listing until it shows the design's ID, RESCAN_TRIES times.
    A failure at any step raises (through `evidence`) and nothing later is typed but the cleanup: the uploaded file is
    deleted by its exact path whatever happened, once `upload()` has been called. `wait(seconds)` waits between
    listings.
    """
    seen = terminal.run(IDENTIFY)
    eligible, detail = identify(seen.text)
    if not eligible:
        raise CardNotEligible(detail)
    evidence.ground_truth("the card is a converted Acorn CLE-215+", True, detail=detail)

    cleanup = cleanup_command(name)  # validated before anything is uploaded
    may_disrupt()
    finished = False
    try:
        upload()
        _gpiochip0(terminal, evidence)
        _detach_load_rescan(terminal, evidence, uploaded_path(name), may_disrupt, wait)
        finished = True
    finally:
        deleted, why = _delete(terminal, cleanup)
        if finished:
            evidence.ground_truth("the uploaded file was deleted from ~/Uploads", deleted, detail=why)
        else:
            # Recorded, but the failure already on its way out is the one that is raised.
            with contextlib.suppress(AssertionError):
                evidence.ground_truth("the uploaded file was deleted from ~/Uploads", deleted, detail=why)


def _gpiochip0(terminal, evidence: EvidenceLog) -> None:
    detected = terminal.run(GPIODETECT)
    listed = terminal.run(LS_GPIOCHIP0)
    action, detail = gpiochip0_action(detected.text, listed.text)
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
        gpiochip0(again.text) == ("link", chip),
        detail=f"before: {detail}; after `{link_command(chip)}`, ls shows {again.text!r}",
    )


def _detach_load_rescan(terminal, evidence: EvidenceLog, path: str, may_disrupt, wait) -> None:
    may_disrupt()  # immediately before the one step that changes the card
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
    gate = terminal.run(LIST)
    gone, detail = detached(gate.text)
    evidence.ground_truth(
        f"the card is off the PCIe bus before the load (`{LIST}` lists nothing)",
        gone,
        detail=detail if gone else f"{detail}; the loader was not started",
    )

    programming = terminal.run(load_command(path), timeout=LOAD_TIMEOUT)
    status, status_detail = terminal.exit_status()
    loaded, loaded_detail = loader.loaded(programming.text, status)
    evidence.ground_truth(
        "openFPGALoader programmed the FPGA (`done 1`, exit status 0)",
        loaded,
        detail=f"{loaded_detail} ({status_detail}); output: {programming.text[-400:]!r}"
        + ("" if loaded else f"; {OFF_THE_BUS}"),
    )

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
            return
        if attempt < RESCAN_TRIES:
            wait(RESCAN_INTERVAL)
    evidence.ground_truth(
        f"the card came back on the PCIe bus after the rescan ({DESIGN_ID})",
        False,
        detail=f"after {RESCAN_TRIES} tries {RESCAN_INTERVAL:.0f} s apart {shown}. The card did not come back: "
        "it is off the PCIe bus until a person resets it. Nothing else was done: no reset, no power cycle",
    )


def _delete(terminal, command: str) -> tuple[bool, str]:
    """Type the cleanup; never raises, so that it cannot hide the failure it may run after."""
    try:
        terminal.run(command)
        status, detail = terminal.exit_status()
    except Exception as exc:  # noqa: BLE001 - reported, and the run fails on it or on what came before
        return False, f"`{command}` could not be run: {type(exc).__name__}: {exc}"
    return status == 0, f"`{command}`: exit status {status} ({detail})"
