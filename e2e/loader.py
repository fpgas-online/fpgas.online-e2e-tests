"""What openFPGALoader prints when a Xilinx load has finished, read as a person reads it.

Source: openFPGALoader (trabucayre/openFPGALoader, read at commit e4083690be1c), src/xilinx.cpp, `Xilinx::program_mem`
(line 974). After the JSTART sequence it reads the TAP's status and prints, with a plain `printf` (so not silenced by
`--quiet`), on stdout:

    Shift IR 35
    ir: 1 isc_done 1 isc_ena 0 init 1 done 1
    (xilinx.cpp line 1109: "ir: %x isc_done %x isc_ena %x init %x done %x")

`done` is bit 5 of the IR capture, the DONE pin: 1 only when the FPGA is configured. When it is 0 the same function
reads and prints the STAT register under it (line 1112). Nothing in that code depends on the cable: the cable is only
the `_jtag` the bits go through, so the line is printed after a load through the Arty's FTDI cable (`-b arty`) as well.
The recorded load of ps1 pi9's Arty, docs/audits/2026-09-14-ps1-pi9.md, ends with exactly that line.

The exit status is 0 whether or not DONE went high, which is why the visitor's page (fpgas.online-docs
docs/user/boards/acorn/load.md, "Check") takes `done 1` as the proof, with the card's line in step 7 for a design
with PCIe, whatever the exit status.

The line is NOT printed on the PDI path of the same function (a `.pdi` file, Versal) nor by the Spartan-3 flow
(`xc3s_flow_program`); no board this repo loads takes either.
"""

from __future__ import annotations

import re
from typing import NamedTuple

from e2e import ocr

# Whole line, so that "isc_done 1" earlier on it can never be taken for the DONE pin.
_CAPTURE_LINE = re.compile(
    r"^ir: (?P<ir>[0-9a-f]+) isc_done (?P<isc_done>[01]) isc_ena (?P<isc_ena>[01]) init (?P<init>[01]) "
    r"done (?P<done>[01])$",
    re.MULTILINE,
)
# The line the loader prints just before it: the whole IR capture, in hex (xilinx.cpp: "Shift IR %02x").
_SHIFT_IR = re.compile(r"^Shift IR (?P<value>[0-9a-f]+)$", re.MULTILINE)


class Capture(NamedTuple):
    """The loader's last capture line, as printed, with its bits and the `Shift IR` value printed before it."""

    line: str
    shift_ir: str | None
    isc_done: int
    isc_ena: int
    init: int
    done: int


def _readable(output: str) -> str:
    """The terminal's text with escape sequences and carriage returns removed, each line stripped."""
    cleaned = ocr.strip_ansi(output).replace("\r", "")
    return "\n".join(line.strip() for line in cleaned.split("\n"))


def capture(output: str) -> Capture | None:
    """The loader's last capture line in the output, or None when it is not there.

    Read as done_bit reads it (see there): the last whole line counts. `shift_ir` is the `Shift IR` value printed
    before that line, or None when none is (a terminal that lost the line loses only that part).
    """
    text = _readable(output)
    found = list(_CAPTURE_LINE.finditer(text))
    if not found:
        return None
    last = found[-1]
    before = [m for m in _SHIFT_IR.finditer(text) if m.end() <= last.start()]
    bits = {name: int(last.group(name)) for name in ("isc_done", "isc_ena", "init", "done")}
    shift_ir = before[-1].group("value") if before else None
    if shift_ir is not None and not _agrees(int(shift_ir, 16), int(last.group("ir"), 16), bits):
        # Not this line's own capture (a second load whose `Shift IR` line the terminal lost): not shown against it.
        shift_ir = None
    return Capture(
        line=last.group(0),
        shift_ir=shift_ir,
        isc_done=int(last.group("isc_done")),
        isc_ena=int(last.group("isc_ena")),
        init=int(last.group("init")),
        done=int(last.group("done")),
    )


def _agrees(value: int, ir: int, bits: dict[str, int]) -> bool:
    """Whether a `Shift IR` value is the capture the line spells out: bits 0-1 ir, 2 isc_done, 3 isc_ena, 4 init, 5 done
    (xilinx.cpp, `Xilinx::program_mem`)."""
    spelled = ir | bits["isc_done"] << 2 | bits["isc_ena"] << 3 | bits["init"] << 4 | bits["done"] << 5
    return value & 0x3F == spelled


# e2e-tests issue 132: one load ended `isc_done 0 ... done 1` (Shift IR 31) and its card stayed off the PCIe bus. The
# sentence is bounded by the record it rests on (issue 124's comment of five loads), so that a later load which shows
# isc_done 0 and brings the card back is never told the opposite by its own evidence. One case is not a rule, so this
# is said, not judged.
ISC_DONE_0 = (
    "isc_done 0 with done 1: in the record of five loads to 26 Dec 2026, every load that brought the card back had "
    "isc_done 1, and the one with isc_done 0 left it off the bus (fpgas.online-e2e-tests issue 132)"
)


def describe(seen: Capture | None) -> str:
    """The capture line as evidence: verbatim, with `Shift IR`, and what is known about isc_done 0 with done 1."""
    if seen is None:
        return "no `ir: ... done N` line in the output"
    text = (f"`Shift IR {seen.shift_ir}`, " if seen.shift_ir else "") + f"`{seen.line}`"
    if seen.done == 1 and seen.isc_done == 0:
        text += f"; {ISC_DONE_0}"
    return text


def done_bit(output: str) -> int | None:
    """The DONE pin the loader reported: 1, 0, or None when the line is not in the output.

    The text is the terminal's: carriage returns and escape sequences (tmux repaints its status bar into the same
    stream) are removed first, so a line that an escape sequence cut in two is read whole. The last such line wins:
    a second load in the same output is the one that counts. A line the terminal split by a newline is not read
    (the loader printed it in one piece, so a newline inside it is not the terminal's wrapping).
    """
    seen = capture(output)
    return seen.done if seen else None


def loaded(output: str, exit_status: int | None) -> tuple[bool, str]:
    """Did openFPGALoader configure the FPGA? True only for exit status 0 and `done 1`; the detail says which failed."""
    done = done_bit(output)
    if done is None:
        shown = "no `ir: ... done N` line in the output"
    else:
        shown = f"done {done}"
    return exit_status == 0 and done == 1, f"exit status {exit_status}; {shown}"
