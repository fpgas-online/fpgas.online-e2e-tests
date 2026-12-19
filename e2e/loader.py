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
docs/user/boards/acorn/load.md, "Check") says that only `done 1` counts.

The line is NOT printed on the PDI path of the same function (a `.pdi` file, Versal) nor by the Spartan-3 flow
(`xc3s_flow_program`); no board this repo loads takes either.
"""

from __future__ import annotations

import re

from e2e import ocr

# Whole line, so that "isc_done 1" earlier on it can never be taken for the DONE pin.
_DONE_LINE = re.compile(r"^ir: [0-9a-f]+ isc_done [01] isc_ena [01] init [01] done (?P<done>[01])$", re.MULTILINE)


def done_bit(output: str) -> int | None:
    """The DONE pin the loader reported: 1, 0, or None when the line is not in the output.

    The text is the terminal's: carriage returns and escape sequences (tmux repaints its status bar into the same
    stream) are removed first, so a line that an escape sequence cut in two is read whole. The last such line wins:
    a second load in the same output is the one that counts. A line the terminal split by a newline is not read
    (the loader printed it in one piece, so a newline inside it is not the terminal's wrapping).
    """
    cleaned = ocr.strip_ansi(output).replace("\r", "")
    found = _DONE_LINE.findall("\n".join(line.strip() for line in cleaned.split("\n")))
    return int(found[-1]) if found else None


def loaded(output: str, exit_status: int | None) -> tuple[bool, str]:
    """Did openFPGALoader configure the FPGA? True only for exit status 0 and `done 1`; the detail says which failed."""
    done = done_bit(output)
    if done is None:
        shown = "no `ir: ... done N` line in the output"
    else:
        shown = f"done {done}"
    return exit_status == 0 and done == 1, f"exit status {exit_status}; {shown}"
