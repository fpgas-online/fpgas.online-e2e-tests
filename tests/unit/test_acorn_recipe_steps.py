"""The Acorn recipe's later steps through the fake terminal: gpiochip0, the load, the rescan and the cleanup."""

import pytest

from e2e import acorn
from tests.unit.test_acorn_decisions import GPIODETECT_NO_RP1, LS_LINK_11, LS_LINK_13
from tests.unit.test_acorn_recipe import (
    CLEANUP,
    ECHO,
    LISTED,
    LOADED,
    LOADER,
    NOT_CONFIGURED,
    FakeTerminal,
    Recorder,
    after,
    drive,
    drive_failing,
    only_cleanup,
)

# After a failed load that returned: its status, the pins (step 6), the wait, one rescan and listing, the cleanup.
AFTER_A_FAILED_LOAD = [ECHO, acorn.RELEASE_PINS, ECHO, acorn.WAIT, acorn.RESCAN, acorn.LIST, CLEANUP, ECHO]

# -- gpiochip0 -------------------------------------------------------------------------------------------------------


def test_gpiochip0_pointing_at_another_chip_is_linked_and_the_link_recorded():
    terminal = FakeTerminal(replies={acorn.LS_GPIOCHIP0: [LS_LINK_11, LS_LINK_13]})
    evidence, _ = drive(terminal)
    link = acorn.link_command(13)
    assert terminal.typed.index(link) < terminal.typed.index(acorn.DETACH)
    assert any(e.passed and "linked /dev/gpiochip0 to gpiochip13" in e.description for e in evidence.entries)


def test_a_link_that_did_not_take_stops_before_the_detach():
    terminal = FakeTerminal(replies={acorn.LS_GPIOCHIP0: LS_LINK_11})
    drive_failing(terminal)
    assert acorn.DETACH not in terminal.typed and LOADER not in terminal.typed
    assert terminal.typed[-2:] == [CLEANUP, ECHO]


def test_no_pinctrl_rp1_stops_before_the_card_is_touched():
    terminal = FakeTerminal(replies={acorn.GPIODETECT: GPIODETECT_NO_RP1})
    _, _, said = drive_failing(terminal)
    assert acorn.DETACH not in terminal.typed and LOADER not in terminal.typed
    assert not any(c.startswith("sudo ln") for c in terminal.typed)
    assert "pinctrl-rp1" in said
    assert terminal.typed[-2:] == [CLEANUP, ECHO]


# -- the load --------------------------------------------------------------------------------------------------------


def test_done_0_is_a_failure_after_one_rescan_that_brings_the_card_back_as_found():
    """The FPGA kept its flash image, so a rescan brings back the card it had (load.md's Check: a design without PCIe
    shows no line, and none is expected), and the card is left as found."""
    terminal = FakeTerminal(replies={LOADER: NOT_CONFIGURED})
    evidence, _, said = drive_failing(terminal)
    assert "done 0" in said
    assert "back on the bus" in said
    assert after(terminal.typed, LOADER) == AFTER_A_FAILED_LOAD
    assert any(e.passed and e.description.startswith("after the failed load") for e in evidence.entries)


def test_done_0_with_the_card_not_coming_back_says_it_is_off_the_bus_and_does_nothing_more():
    terminal = FakeTerminal(replies={LOADER: NOT_CONFIGURED, acorn.LIST: [""]})
    evidence, recorder, said = drive_failing(terminal)
    assert "did not come back" in said and "until a person resets it" in said
    assert after(terminal.typed, LOADER) == AFTER_A_FAILED_LOAD
    assert recorder.waits == []  # one listing, no retries
    assert any(not e.passed and e.description.startswith("after the failed load") for e in evidence.entries)


def test_done_1_with_a_failed_exit_status_is_a_failure_too():
    terminal = FakeTerminal(statuses={LOADER: 1})
    _, _, said = drive_failing(terminal)
    assert "exit status 1" in said
    assert terminal.typed.count(acorn.RESCAN) == 1


def test_no_rescan_on_a_busy_line_after_a_failed_load_and_the_loads_failure_is_what_is_raised():
    terminal = FakeTerminal(replies={LOADER: NOT_CONFIGURED}, busy={acorn.RESCAN})
    _, _, said = drive_failing(terminal)
    assert "done 0" in said and "could not be typed" in said
    assert acorn.RESCAN not in terminal.typed


def test_a_loader_that_never_returns_is_a_failure_and_cleanup_is_still_tried():
    terminal = FakeTerminal(hangs={LOADER}, busy={CLEANUP})  # the loader still holds the line
    evidence, _, said = drive_failing(terminal)
    assert "off the PCIe bus" in said
    assert acorn.RESCAN not in terminal.typed
    deleted = [e for e in evidence.entries if "deleted" in e.description]
    assert deleted and not deleted[0].passed  # recorded, and the load's failure is what is raised


# -- the rescan ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("tries", [1, 3])
def test_the_card_coming_back_on_a_later_try_passes(tries):
    terminal = FakeTerminal(replies={acorn.LIST: ["", *[""] * (tries - 1), LISTED]})
    evidence, recorder = drive(terminal)
    assert terminal.typed.count(acorn.LIST) == 1 + tries
    assert terminal.typed.count(acorn.RESCAN) == 1
    assert recorder.waits == [acorn.RESCAN_INTERVAL] * (tries - 1)
    assert evidence.failures == []


def test_a_card_that_never_comes_back_fails_loudly_and_nothing_else_is_done():
    terminal = FakeTerminal(replies={acorn.LIST: [""]})
    _, recorder, said = drive_failing(terminal)
    assert terminal.typed.count(acorn.LIST) == 1 + acorn.RESCAN_TRIES
    assert len(recorder.waits) == acorn.RESCAN_TRIES - 1
    assert "off the PCIe bus until a person resets it" in said
    assert "no reset" in said and "no power cycle" in said
    assert only_cleanup(after(terminal.typed, acorn.LIST))
    assert terminal.typed[-2:] == [CLEANUP, ECHO]


# -- the cleanup -----------------------------------------------------------------------------------------------------


def test_a_cleanup_that_fails_after_a_good_load_fails_the_run():
    terminal = FakeTerminal(statuses={CLEANUP: 1})
    _, _, said = drive_failing(terminal)
    assert "deleted" in said


def test_a_file_this_run_could_not_show_it_wrote_is_never_deleted():
    """After an upload the site refused, a file of that name there may be someone else's."""

    class Broken(Recorder):
        def upload(self):
            raise AssertionError("[ground truth] the file on the Pi was written just now, not left over from before")

    terminal = FakeTerminal()
    evidence, _, said = drive_failing(terminal, Broken())
    assert "written just now" in said
    assert terminal.typed == [acorn.IDENTIFY]
    kept = [e for e in evidence.entries if "deleted" in e.description]
    assert kept and not kept[0].passed and "may not be ours" in kept[0].detail


# -- load.md steps 6 and 7: the pins and the wait ------------------------------------------------------------------


def test_the_pins_are_put_back_to_inputs_after_the_load_and_the_wait_comes_before_the_rescan():
    terminal = FakeTerminal()
    evidence, _ = drive(terminal)
    typed = terminal.typed
    assert typed.index(LOADER) < typed.index(acorn.RELEASE_PINS) < typed.index(acorn.WAIT) < typed.index(acorn.RESCAN)
    assert typed.index(acorn.WAIT) + 1 == typed.index(acorn.RESCAN)
    pins = "the page's command to put the JTAG pins back"
    assert any(e.passed and e.description.startswith(pins) for e in evidence.entries)


def test_a_pin_release_that_fails_fails_the_run_after_the_card_was_looked_for():
    terminal = FakeTerminal(statuses={acorn.RELEASE_PINS: 1})
    evidence, _, said = drive_failing(terminal)
    assert "pinctrl" in said and "exit status 1" in said
    assert acorn.RESCAN in terminal.typed and acorn.LIST in after(terminal.typed, acorn.RESCAN)
    assert any(e.passed and e.description.startswith("the card came back") for e in evidence.entries)


def test_the_pins_are_released_after_a_failed_load_too_and_said_in_its_failure():
    terminal = FakeTerminal(replies={LOADER: NOT_CONFIGURED})
    _, _, said = drive_failing(terminal)
    assert "load.md step 6" in said


def test_no_pin_release_after_a_loader_that_never_returns():
    terminal = FakeTerminal(hangs={LOADER}, busy={CLEANUP})
    drive_failing(terminal)
    assert acorn.RELEASE_PINS not in terminal.typed and acorn.WAIT not in terminal.typed


def test_a_pins_command_that_never_returns_after_a_good_load_keeps_the_loads_result_and_types_nothing_more():
    terminal = FakeTerminal(hangs={acorn.RELEASE_PINS})
    evidence, _, said = drive_failing(terminal)
    assert "did not return" in said and "until a person resets it" in said
    assert any(e.passed and e.description.startswith("openFPGALoader programmed") for e in evidence.entries)
    assert after(terminal.typed, acorn.RELEASE_PINS) == [CLEANUP, ECHO]


def test_a_pins_command_that_never_returns_after_a_failed_load_reports_the_load_and_gives_no_rescan():
    terminal = FakeTerminal(replies={LOADER: NOT_CONFIGURED}, hangs={acorn.RELEASE_PINS})
    _, _, said = drive_failing(terminal)
    assert "done 0" in said and "did not return" in said
    assert acorn.RESCAN not in terminal.typed
    assert after(terminal.typed, acorn.RELEASE_PINS) == [CLEANUP, ECHO]


# -- the loader's whole capture line (e2e-tests issue 132) -----------------------------------------------------------

# A load that printed `done 1` but ended with isc_done 0, as daily full run 52014869734 did on acorn-olive.
ISC_DONE_0 = LOADED.replace("Shift IR 35\nir: 1 isc_done 1", "Shift IR 31\nir: 1 isc_done 0")


def test_the_capture_line_is_recorded_as_its_own_claim():
    evidence, _ = drive(FakeTerminal())
    line = [e for e in evidence.entries if e.description.startswith("openFPGALoader printed its last capture line")]
    assert len(line) == 1 and line[0].passed and line[0].kind.value == "claim"
    assert line[0].detail == "`Shift IR 35`, `ir: 1 isc_done 1 isc_ena 0 init 1 done 1`"


def test_a_card_that_does_not_come_back_names_the_capture_line_and_isc_done_0():
    terminal = FakeTerminal(replies={LOADER: ISC_DONE_0, acorn.LIST: [""]})
    evidence, _, said = drive_failing(terminal)
    assert "the loader's last capture: `Shift IR 31`, `ir: 1 isc_done 0 isc_ena 0 init 1 done 1`" in said
    assert "issue 132" in said
    loaded = [e for e in evidence.entries if e.description.startswith("openFPGALoader programmed")]
    assert loaded and loaded[0].passed  # judged by done 1 and the exit status, as before: said, not judged


def test_a_load_with_no_capture_line_fails_its_claim_too():
    terminal = FakeTerminal(replies={LOADER: "Load SRAM: 100.00%\nDone"})
    evidence, _, _ = drive_failing(terminal)
    line = [e for e in evidence.entries if e.description.startswith("openFPGALoader printed its last capture line")]
    assert line and not line[0].passed and "no `ir:" in line[0].detail
