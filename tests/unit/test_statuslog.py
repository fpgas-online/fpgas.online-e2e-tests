import inspect
from pathlib import Path

import pytest

from e2e import journeys
from e2e.sites import SITES
from e2e.statuslog import StatusLog


class _Page:
    def __init__(self, text):
        self._text = text

    def locator(self, _selector):
        return self

    def input_value(self):
        return self._text


def _box(text):
    return StatusLog(_Page(text), 7)


# What a box reads after Reset, in the site's wording (dcws.js).
AFTER_RESET = (
    "00:33:12: socket closed.\n00:33:12: socket connected\n00:33:12: checking status: 7\n"
    "00:33:12: status: PoE off\n00:33:13: reset: PoE off then on\n"
)


def test_the_poe_state_is_the_last_word_the_box_used():
    assert _box(AFTER_RESET).poe_state() == "on"


def test_the_poe_state_reads_off_after_a_get():
    assert _box("00:33:12: status: PoE off\n").poe_state() == "off"


def test_a_box_that_never_mentioned_power_has_no_state():
    """welland: the status endpoint 500s, so the box only ever says 'checking status'."""
    box = _box("00:34:05: socket connected\n00:34:05: checking status: 37\n00:34:11: socket closed.\n")
    assert box.poe_state() == ""


def test_only_lines_the_click_added_answer_it():
    before = "00:33:12: status: PoE on\n"
    assert _box(before).poe_state(since=before) == ""
    assert _box(before + "00:33:20: status: PoE off\n").poe_state(since=before) == "off"


# What a board page's box read on 2026-10-04 after "Check PoE" on welland: the page announces the
# question, then writes the answer in the wording of fpgas.online-site pistat static/dcws.js.
SITE_STATUS = "22:33:10: socket connected\n22:33:10: checking status: 46\n22:33:11: status: PoE on\n"


def test_the_sites_current_status_wording_reads_as_on():
    assert _box(SITE_STATUS).poe_state() == "on"


def test_the_sites_current_status_wording_reads_as_off():
    assert _box("22:33:10: checking status: 46\n22:33:11: status: PoE off\n").poe_state() == "off"


def test_a_reset_report_reads_as_its_last_state():
    assert _box("22:33:11: reset: PoE off then on\n").poe_state() == "on"
    assert _box("22:33:11: reset: PoE on then off\n").poe_state() == "off"


def test_the_question_alone_and_an_error_are_not_a_state():
    """'checking status' only says it was asked; 'status failed' says it was not answered."""
    assert _box("22:33:10: checking status: 46\n").poe_state() == ""
    assert _box("22:33:10: checking status: 46\n22:33:11: status failed (500): no answer\n").poe_state() == ""


class _GrowingPage(_Page):
    """A box that gets its answer on the second look."""

    def __init__(self, texts):
        super().__init__(texts[0])
        self._texts = list(texts)

    def input_value(self):
        return self._texts.pop(0) if len(self._texts) > 1 else self._texts[0]

    def wait_for_timeout(self, _ms):
        pass


def test_waiting_for_the_state_returns_what_the_click_added():
    before = "22:30:00: socket connected\n"
    asked = before + "22:33:10: checking status: 46\n"
    page = _GrowingPage([before, asked, asked + "22:33:11: status: PoE on\n"])
    state, detail = StatusLog(page, 46).wait_for_poe_state(before, timeout=5)
    assert state == "on"
    assert "status: PoE on" in detail


def test_waiting_for_the_state_fails_loudly_when_only_the_question_appears():
    before = "22:30:00: socket connected\n"
    page = _GrowingPage([before + "22:33:10: checking status: 46\n"])
    state, detail = StatusLog(page, 46).wait_for_poe_state(before, timeout=0)
    assert state == ""
    assert "checking status: 46" in detail


@pytest.mark.parametrize(
    "line",
    [
        "status failed (500): switch says PoE off",
        "status failed (502): PoE on port unreachable",
        "status failed (404): power on",
        "kernel: usb 1-1: power off",
        "status: PoE on-line",
        "status: PoE on port 3",
        "snmp: get power on",  # the old wording is gone from the site
        "dnsmasq: reset: PoE-less lease",
    ],
)
def test_other_lines_in_the_box_are_never_a_state(line):
    assert _box(f"22:33:11: {line}\n").poe_state() == ""


def test_a_twelve_hour_time_prefix_does_not_hide_the_report():
    assert _box("10:33:11 PM: status: PoE off\n").poe_state() == "off"
    assert _box("10:33:11 PM: reset: PoE off then on").poe_state() == "on"


def test_the_reset_report_needs_both_states_and_only_counts_what_the_click_added():
    before = "22:30:00: reset: PoE off then on\n"
    page = _GrowingPage([before + "22:33:11: reset failed (500): x\n"])
    ok, _ = StatusLog(page, 46).wait_for_reset_report(before, timeout=0)
    assert not ok
    page = _GrowingPage([before + "22:33:11: reset: PoE off then on\n"])
    ok, detail = StatusLog(page, 46).wait_for_reset_report(before, timeout=0)
    assert ok and "reset: PoE off then on" in detail
    ok, _ = StatusLog(_GrowingPage([before]), 46).wait_for_reset_report(before, timeout=0)
    assert not ok


def test_the_reset_report_in_a_visitors_words_counts_and_a_refusal_does_not():
    said = ("05:33:11 UTC: reset: the power was cut and restored. The board is back in about two minutes, and the "
            "terminal and the camera then connect again by themselves.\n")
    ok, detail = StatusLog(_GrowingPage([said]), 46).wait_for_reset_report("", timeout=0)
    assert ok and "cut and restored" in detail
    for other in ("05:33:11 UTC: reset failed (503): the switch did not answer\n",
                  "05:33:11 UTC: reset: the switch did not answer\n", "05:33:11 UTC: visitor: pressed Reset\n"):
        assert not StatusLog(_GrowingPage([other]), 46).wait_for_reset_report("", timeout=0)[0]


def test_the_reset_journey_waits_through_the_status_logs_reset_report():
    """Pins the journey to the site's wording by way of StatusLog, not a literal of its own."""
    source = "".join(inspect.getsource(f) for f in (journeys.reset_power_cycles_the_board, journeys._reset_and_boot,
                                                     journeys._power_cycle_is_told))
    assert "wait_for_reset_report" in source
    assert "set power" not in source  # the gateway's lines are read by e2e.pagestate, which says where each is from


# Issue 93: what the box added after the click in run 51582748739 (24 Dec 2026, acorn-olive 0x0054e48664b04854), as
# the test quoted it; the site was 4b19559. Addresses were already masked in the run's log.
OLIVE_BOX = (Path(__file__).parents[2] / "fixtures" / "pagestate" / "reset-olive-box-2026-12-24.txt").read_text()


def test_the_pis_ssh_coming_back_is_read_from_the_runs_own_box():
    ok, detail = StatusLog(_GrowingPage([OLIVE_BOX]), 44).wait_for_ssh_up("", timeout=0)
    assert ok, detail
    assert "12:20:29 UTC: piview: ssh-up" in detail


@pytest.mark.parametrize(
    "line",
    [
        "12:20:29 UTC: piview: ssh ssh server started.",  # the wording before site f5cd66c (12 Dec 2026)
        "12:20:29 UTC: visitor: piview: ssh-up",  # a visitor's line is not the Pi's
        "12:21:00 UTC: visitor: 12:20:29 UTC: piview: ssh-up",  # nor one that quotes the Pi's whole line
        "12:20:29 UTC: piview: ssh-upgrade",
        "12:20:29 UTC: piview: offline (connection-lost); last heard from at 12:18:31 UTC",
    ],
)
def test_other_lines_are_not_the_pis_ssh_coming_back(line):
    assert not StatusLog(_GrowingPage([line + "\n"]), 44).wait_for_ssh_up("", timeout=0)[0]


def test_an_ssh_up_from_before_the_click_does_not_count():
    before = "12:00:00 UTC: piview: ssh-up\n"
    page = _GrowingPage([before + "12:19:29 UTC: piview: offline\n"])
    ok, detail = StatusLog(page, 44).wait_for_ssh_up(before, timeout=0)
    assert not ok
    assert "fleet/src/fleet/consumer.py:52-53" in detail  # the failure names where the line comes from


def test_the_reset_journey_waits_for_the_pis_ssh_up():
    source = inspect.getsource(journeys._reset_and_boot)
    assert "wait_for_ssh_up" in source
    assert "ssh server started" not in source


def test_a_site_with_older_pages_still_reads_the_old_line():
    old = "13:33:47: piview: ssh ssh server started.\n"  # docs/audits/2026-09-14-ps1-pi9.md, before site f5cd66c
    ok, detail = StatusLog(_GrowingPage([old]), 9).wait_for_ssh_up("", timeout=0, older_site=True)
    assert ok and "ssh server started." in detail
    assert not StatusLog(_GrowingPage([old]), 9).wait_for_ssh_up("", timeout=0)[0]


def test_ssh_up_at_a_site_called_older_fails_so_that_it_is_added():
    ok, detail = StatusLog(_GrowingPage([OLIVE_BOX]), 44).wait_for_ssh_up("", timeout=0, older_site=True)
    assert not ok and "add it there" in detail


def test_the_reset_journey_chooses_the_wording_by_site():
    assert "older_site=pages_are_older(page.url)" in inspect.getsource(journeys._reset_and_boot)
    assert not journeys.pages_are_older(SITES["welland"] + "/fpgas/pi-sw2-p44/")
    assert journeys.pages_are_older(SITES["ps1"] + "/fpgas/pi9/")


@pytest.mark.parametrize(
    ("uptime", "elapsed", "booted"),
    [
        (33.5, 81.5, True),  # run 51589942593 (24 Dec 2026): "uptime 33.5s (was 2670.5s), 81.5s since the click"
        (250.8, 297.5, True),  # run 51582748739: "uptime 250.8s (was 43872.0s), 297.5s since the click"
        (2670.5, 81.5, False),  # the uptime before the press: no restart
        (81.5, 81.5, False),
        (100.0, 81.5, False),  # up to 30 s over passed before 25 Dec 2026
    ],
)
def test_the_pi_booted_since_the_press_only_when_its_uptime_is_less(uptime, elapsed, booted):
    assert journeys.booted_since_the_press(uptime, elapsed) is booted
    assert "booted_since_the_press(after, elapsed)" in inspect.getsource(journeys._reset_and_boot)



def test_the_reset_judges_the_camera_against_the_cut_and_names_a_clock_going_back():
    """Issue 104: the camera's stop and return are judged against the gateway's cut, every reading goes to one clock
    order, and that order, and the box at welland, are claims of their own."""
    source = inspect.getsource(journeys._reset_and_boot)
    assert "camera.check_stopped(timeout=120, cut=cut, order=order)" in source
    assert "camera.check_back_with_recovery(timeout=BOOT_BUDGET, cut=cut, order=order)" in source
    assert 'evidence.claim("the picture never showed a clock older than one it had already shown"' in source
    assert "box_verdict(box_seen[0] if box_seen else None, cut)" in source
    assert "site_of(page.url) in NO_PICTURE_SITES and whep_before" in source
    assert "look_for_box()" in inspect.getsource(journeys._power_cycle_is_told)
