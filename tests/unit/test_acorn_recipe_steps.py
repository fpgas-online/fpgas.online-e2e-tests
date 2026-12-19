"""The Acorn recipe's later steps through the fake terminal: gpiochip0, the load, the rescan and the cleanup."""

import pytest

from e2e import acorn
from tests.unit.test_acorn_decisions import GPIODETECT_NO_RP1, LS_LINK_11, LS_LINK_13
from tests.unit.test_acorn_recipe import (
    CLEANUP,
    ECHO,
    LISTED,
    LOADER,
    NOT_CONFIGURED,
    FakeTerminal,
    Recorder,
    after,
    drive,
    drive_failing,
    only_cleanup,
)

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


def test_done_0_is_a_failure_and_nothing_more_is_done_to_the_card():
    terminal = FakeTerminal(replies={LOADER: NOT_CONFIGURED})
    _, _, said = drive_failing(terminal)
    assert "done 0" in said
    assert acorn.RESCAN not in terminal.typed
    assert only_cleanup(after(terminal.typed, LOADER))
    assert terminal.typed[-2:] == [CLEANUP, ECHO]


def test_done_1_with_a_failed_exit_status_is_a_failure_too():
    terminal = FakeTerminal(statuses={LOADER: 1})
    _, _, said = drive_failing(terminal)
    assert "exit status 1" in said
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


def test_an_upload_that_raised_is_still_cleaned_up():
    class Broken(Recorder):
        def upload(self):
            raise AssertionError("[ground truth] the bitstream really landed on the Pi at the right size")

    terminal = FakeTerminal()
    _, _, said = drive_failing(terminal, Broken())
    assert "landed" in said
    assert terminal.typed == [acorn.IDENTIFY, CLEANUP, ECHO]
