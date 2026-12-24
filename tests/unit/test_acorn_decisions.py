"""The Acorn recipe's decisions, each over the output a real command prints.

The outputs are written as the tools print them on a Raspberry Pi 5 with an Acorn in its M.2 slot: lspci's `-vnn`
and `-nn` lines, libgpiod's `gpiodetect` lines, and `ls -l` of a character device and of a link.
"""

import pytest

from e2e import acorn
from e2e.terminal import TerminalOutput, strip_prompt_and_echo

CLE215P = (
    "0001:01:00.0 Memory controller [0580]: Xilinx Corporation Device [10ee:7021]\n"
    "\tSubsystem: Squirrels Research Labs Device [1e24:021f]"
)
CLE101 = (
    "0001:01:00.0 Memory controller [0580]: Xilinx Corporation Device [10ee:7021]\n"
    "\tSubsystem: Squirrels Research Labs Device [1e24:0101]"
)
SQRL_FACTORY = (
    "0001:01:00.0 Processing accelerators [1200]: Squirrels Research Labs Device [1e24:021f]\n"
    "\tSubsystem: Squirrels Research Labs Device [1e24:021f]"
)
VENDOR_XDMA = (
    "0001:01:00.0 Serial controller [0700]: Xilinx Corporation Device [10ee:7011]\n"
    "\tSubsystem: Xilinx Corporation Device [10ee:0007]"
)


# -- the precondition ------------------------------------------------------------------------------


def test_a_converted_cle_215p_is_eligible():
    eligible, seen = acorn.identify(CLE215P)
    assert eligible, seen
    assert "10ee:7021" in seen and "1e24:021f" in seen


@pytest.mark.parametrize(
    ("output", "said"),
    [
        (CLE101, "1e24:0101"),
        (SQRL_FACTORY, "1e24:021f"),
        (VENDOR_XDMA, "10ee:7011"),
        (CLE215P.replace("1e24:021f", "1e24:9999"), "1e24:9999"),  # the design, on a card that is neither
        ("", "no card"),
        ("lspci: Unable to load libkmod resources", "lspci: Unable"),
        # The design's ID with no Subsystem line is not proof of a CLE-215+.
        ("0001:01:00.0 Memory controller [0580]: Xilinx Corporation Device [10ee:7021]", "no Subsystem"),
    ],
)
def test_anything_else_is_not_eligible_and_says_what_was_seen(output, said):
    eligible, seen = acorn.identify(output)
    assert not eligible
    assert said in seen


def test_a_cle_101_is_named_as_such():
    _, seen = acorn.identify(CLE101)
    assert "CLE-101" in seen


def test_a_card_in_another_slot_does_not_count():
    eligible, _ = acorn.identify(CLE215P.replace("0001:01:00.0", "0000:01:00.0"))
    assert not eligible


# -- the detach gate: tests/unit/test_acorn_gate.py ----------------------------------------------------------------


# -- gpiochip0 -------------------------------------------------------------------------------------

GPIODETECT_AT_13 = (
    "gpiochip0 [gpio-brcmstb@107d508500] (32 lines)\n"
    "gpiochip1 [gpio-brcmstb@107d508520] (4 lines)\n"
    "gpiochip2 [gpio-brcmstb@107d517c00] (17 lines)\n"
    "gpiochip3 [gpio-brcmstb@107d517c20] (6 lines)\n"
    "gpiochip13 [pinctrl-rp1] (54 lines)"
)
GPIODETECT_AT_0 = (
    "gpiochip0 [pinctrl-rp1] (54 lines)\n"
    "gpiochip10 [gpio-brcmstb@107d508500] (32 lines)\n"
    "gpiochip11 [gpio-brcmstb@107d508520] (4 lines)"
)
GPIODETECT_NO_RP1 = "gpiochip0 [gpio-brcmstb@107d508500] (32 lines)\ngpiochip1 [gpio-brcmstb@107d508520] (4 lines)"

LS_DEVICE = "crw-rw---- 1 root gpio 254, 0 Dec 20 09:12 /dev/gpiochip0"
LS_LINK_13 = "lrwxrwxrwx 1 root root 15 Dec 20 09:12 /dev/gpiochip0 -> /dev/gpiochip13"
LS_LINK_13_RELATIVE = "lrwxrwxrwx 1 root root 11 Dec 20 09:12 /dev/gpiochip0 -> gpiochip13"
LS_LINK_11 = "lrwxrwxrwx 1 root root 15 Dec 20 09:12 /dev/gpiochip0 -> /dev/gpiochip11"
LS_MISSING = "ls: cannot access '/dev/gpiochip0': No such file or directory"


@pytest.mark.parametrize(
    ("output", "chip"), [(GPIODETECT_AT_13, 13), (GPIODETECT_AT_0, 0), (GPIODETECT_NO_RP1, None), ("", None)]
)
def test_the_rp1_chip_is_read_from_gpiodetect(output, chip):
    assert acorn.rp1_chip(output) == chip


@pytest.mark.parametrize(
    ("output", "state"),
    [
        (LS_DEVICE, ("device", None)),
        (LS_LINK_13, ("link", 13)),
        (LS_LINK_13_RELATIVE, ("link", 13)),
        (LS_LINK_11, ("link", 11)),
        (LS_MISSING, ("missing", None)),
        ("something else entirely", ("unknown", None)),
    ],
)
def test_what_gpiochip0_is_is_read_from_ls(output, state):
    assert acorn.gpiochip0(output) == state


@pytest.mark.parametrize(
    ("gpiodetect", "ls", "action"),
    [
        (GPIODETECT_AT_13, LS_LINK_13, "ok"),  # the boot check already linked it
        (GPIODETECT_AT_13, LS_LINK_13_RELATIVE, "ok"),
        (GPIODETECT_AT_0, LS_DEVICE, "ok"),  # gpiochip0 is itself pinctrl-rp1
        (GPIODETECT_AT_13, LS_LINK_11, "link"),  # another chip
        (GPIODETECT_AT_13, LS_DEVICE, "link"),  # the real gpiochip0 is the brcmstb one
        (GPIODETECT_AT_13, LS_MISSING, "link"),
        (GPIODETECT_NO_RP1, LS_DEVICE, "stop"),  # no header chip at all
        (GPIODETECT_NO_RP1, LS_MISSING, "stop"),
        (GPIODETECT_AT_13, "something else entirely", "stop"),  # never guess over an unread /dev
        (GPIODETECT_AT_0, LS_LINK_11, "stop"),  # a link to gpiochip0 would point at itself
    ],
)
def test_the_gpiochip0_decision(gpiodetect, ls, action):
    decided, detail = acorn.gpiochip0_action(gpiodetect, ls)
    assert decided == action, detail
    assert detail


def test_two_different_answers_on_the_screen_are_no_answer():
    """A repaint can hold an older listing above the new one: then nothing is decided from it."""
    assert acorn.gpiochip0(f"{LS_LINK_11}\n{LS_LINK_13}") == ("unknown", None)
    assert acorn.gpiochip0(f"{LS_MISSING}\n{LS_LINK_13}") == ("unknown", None)
    assert acorn.gpiochip0(f"{LS_LINK_13}\n{LS_LINK_13}") == ("link", 13)
    assert acorn.rp1_chip(f"{GPIODETECT_AT_13}\n{GPIODETECT_AT_0}") is None


def test_the_echo_and_prompt_in_the_uncut_stream_are_not_read_as_an_answer():
    assert acorn.gpiochip0("ls -l /dev/gpiochip0\npi@acorn-sycamore:~ $") == ("unknown", None)
    assert acorn.gpiochip0(f"ls -l /dev/gpiochip0\n{LS_LINK_13}\npi@acorn-sycamore:~ $") == ("link", 13)


def test_uncut_keeps_the_line_and_the_cut_readings_keep_it_too():
    """`ls -l /dev/gpiochip0` prints the path it names. The cut readings once took that line for the echo (#54)."""
    raw = f"ls -l /dev/gpiochip0\r\n{LS_MISSING}\r\n\x1b[32mpi@acorn-sycamore\x1b[0m:~ $ "
    cut = strip_prompt_and_echo(raw, acorn.LS_GPIOCHIP0)
    assert cut == LS_MISSING
    assert acorn.gpiochip0(acorn.uncut(TerminalOutput(cut, cut, cut, raw=raw))) == ("missing", None)
    placed = f"ls -l /dev/gpiochip0\x1b[2;1H{LS_LINK_13}\x1b[3;1H\x1b[32mpi@acorn-sycamore\x1b[0m:~ $ "
    assert acorn.gpiochip0(acorn.uncut(TerminalOutput("", "", "", raw=placed))) == ("link", 13)


def test_the_link_command_is_the_includes_with_the_chips_number():
    assert acorn.link_command(13) == "sudo ln -sfn /dev/gpiochip13 /dev/gpiochip0"
    with pytest.raises(ValueError):
        acorn.link_command(0)


# -- the rescan ------------------------------------------------------------------------------------


def test_the_card_came_back_when_lspci_lists_the_design():
    back, detail = acorn.came_back("0001:01:00.0 Memory controller [0580]: Xilinx Corporation Device [10ee:7021]")
    assert back, detail


@pytest.mark.parametrize(
    "output", ["", "0001:01:00.0 Processing accelerators [1200]: Squirrels Research Labs Device [1e24:021f]"]
)
def test_the_card_did_not_come_back_otherwise(output):
    back, _ = acorn.came_back(output)
    assert not back


# -- the uploaded file and its cleanup ------------------------------------------------------------


def test_the_uploaded_path_is_exact():
    assert acorn.uploaded_path("acorn-cle-215p-sqrl_acorn.bit") == "~/Uploads/acorn-cle-215p-sqrl_acorn.bit"
    assert acorn.cleanup_command("acorn-cle-215p-sqrl_acorn.bit") == (
        "rm -f -- ~/Uploads/acorn-cle-215p-sqrl_acorn.bit"
    )


@pytest.mark.parametrize(
    "name", ["*.bit", "../x.bit", "a/../b.bit", "a b.bit", "x.bit;rm -rf ~", "", "-rf.bit", "x?.bit", "x"]
)
def test_a_name_that_could_reach_another_file_is_refused(name):
    with pytest.raises(ValueError):
        acorn.cleanup_command(name)
    with pytest.raises(ValueError):
        acorn.uploaded_path(name)


def test_the_load_command_is_the_docs_with_the_uploaded_file():
    assert acorn.load_command("~/Uploads/acorn-cle-215p-sqrl_acorn.bit") == (
        "openFPGALoader --cable libgpiod --pins 10:9:11:8 ~/Uploads/acorn-cle-215p-sqrl_acorn.bit"
    )


# -- issue 95: lspci's two lines read as one -------------------------------------------------------

# Run 51582748739 (24 Dec 2026, acorn-olive 0x0054e48664b04854): the terminal reader gave IDENTIFY's two lines as one
# (issue 54's gluing), with no break and no tab between the slot's line and its Subsystem line. Exactly as quoted:
GLUED_CLE215P = (
    "0001:01:00.0 Memory controller [0580]: Xilinx Corporation Device [10ee:7021]"
    "Subsystem: Squirrels Research Labs Device [1e24:021f]"
)


def test_the_runs_glued_listing_is_a_converted_cle_215p():
    eligible, seen = acorn.identify(GLUED_CLE215P)
    assert eligible, seen
    assert seen == "a converted CLE-215+: 10ee:7021, subsystem 1e24:021f"


def test_the_slot_id_is_the_slots_own_not_the_subsystems():
    assert acorn._slot_id(GLUED_CLE215P) == "10ee:7021"
    assert acorn.came_back(GLUED_CLE215P)[0]


@pytest.mark.parametrize(
    "output",
    [
        "0001:01:00.0 Processing accelerators [1200]: Squirrels Research Labs Device [1e24:021f]"
        "Subsystem: Squirrels Research Labs Device [1e24:021f]",  # the factory image, glued
        "0001:01:00.0 Memory controller [0580]: Xilinx Corporation Device [10ee:7021]"
        "Subsystem: Squirrels Research Labs Device [1e24:0101]",  # a CLE-101, glued
    ],
)
def test_a_glued_listing_of_another_card_is_still_refused(output):
    assert not acorn.identify(output)[0]


def test_a_slot_line_with_two_ids_before_any_subsystem_is_not_read():
    """Two lines glued some other way: which ID is the slot's cannot be told, so none is."""
    two = "0001:01:00.0 Memory controller [0580]: Xilinx Corporation Device [10ee:7021] [1e24:021f]"
    assert acorn._slot_id(two) is None
    assert not acorn.identify(two)[0]


def test_a_glued_gpiodetect_listing_still_names_the_rp1_chip():
    """The same gluing in `gpiodetect`'s answer: each of its lines starts "gpiochipN [", so a line began there."""
    glued = GPIODETECT_AT_13.replace("\n", "")
    assert acorn.rp1_chip(glued) == 13
    assert acorn.gpiochip0_action(glued, LS_LINK_13)[0] == "ok"
    assert acorn.rp1_chip(GPIODETECT_NO_RP1.replace("\n", "")) is None
