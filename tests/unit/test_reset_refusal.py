"""A Reset refused before its press is a skip (or the run's own failure) with the refusal's reason, and records no
claim that needs a power cut; a Reset that was pressed keeps every claim, so missing evidence still fails it.

Daily full run 52645716661: the board read in use just before the Reset, nothing was pressed, and the two claims that
place the cut were recorded False ("the gateway's off line was not read"), which turned the skip into a failure.
"""

import contextlib
import datetime
from types import SimpleNamespace

import pytest

from e2e import inuse, journeys, presscheck
from e2e.evidence import EvidenceLog
from e2e.registrywatch import Sample
from tests.shared import test_power_cycle

CUT_CLAIMS = (
    "the registry did not offer the board from the power cut until its new boot's check passed",
    "the board list did not offer the board from the power cut until the registry offered it again",
)
OFFLINE_CLAIM = "the registry never called the board offline (attention or missing) during the Reset"
IN_USE = inuse.Verdict(state=inuse.IN_USE, why=("tmux client, 17 s ago",), at="2026-12-30 00:33:16")


class FakeWatch:
    def __init__(self, url, hostname):
        self.listings = []

    def start(self):
        pass

    def stop(self):
        at = datetime.datetime(2026, 12, 30, 0, 32, 43, tzinfo=datetime.UTC)
        return [Sample(t=0.0, condition="operational", offered=True, check="pass", at=at)]


@pytest.fixture
def session(monkeypatch):
    """A board session as far as reset_power_cycles_the_board's own lines need one; its press check is set per
    test (journeys.require_may_disrupt), and anything after the click is _power_cycle_is_told's to raise."""
    monkeypatch.setattr(journeys, "RegistryWatch", FakeWatch)
    monkeypatch.setattr(journeys, "_uptime_seconds", lambda terminal, evidence, when: 14339.17)
    monkeypatch.setattr(journeys, "player_name", lambda selector: "WHEP")
    clicks = []
    monkeypatch.setattr(journeys, "click_and_confirm", lambda page, selector: clicks.append(selector))
    board = SimpleNamespace(label="acorn-test 0x1", hostname="pi-sw2-p44", port=44)
    s = SimpleNamespace(
        board=board,
        page=SimpleNamespace(url="https://welland.fpgas.online/fpgas/"),
        camera=SimpleNamespace(check_live=lambda timeout: (True, "clock moved"), video_selector=lambda: "video"),
        terminal=SimpleNamespace(wait_for_prompt=lambda timeout: None),
        status=SimpleNamespace(text=lambda: "", wait_for_reset_report=lambda baseline, timeout: (True, "switched")),
        clicks=clicks,
    )
    return s


def _refuse(exc):
    def require_may_disrupt(session, press):
        raise exc
    return require_may_disrupt


@contextlib.contextmanager
def no_skip():
    """A skip out of the code under test fails the test: inside pytest.raises it would escape and skip it (issue 160)."""
    try:
        yield
    except pytest.skip.Exception as exc:
        pytest.fail(f"the code under test skipped where it must raise: {exc}")


def _recorded(evidence):
    return [e.description for e in evidence.entries]


def test_in_use_before_the_press_is_a_skip_with_its_reason_and_records_no_claim_that_needs_a_cut(session, monkeypatch):
    monkeypatch.setattr(journeys, "require_may_disrupt", _refuse(presscheck.InUseBeforePress("the Reset", IN_USE)))
    evidence = EvidenceLog()
    with pytest.raises(pytest.skip.Exception, match="before the Reset: in use .*tmux client, 17 s ago"):
        test_power_cycle.test_reset_button_power_cycles_the_board(lambda: session, evidence)
    assert session.clicks == []
    assert not set(CUT_CLAIMS) & set(_recorded(evidence))
    assert OFFLINE_CLAIM in _recorded(evidence)  # needs no cut: kept, and it held
    assert evidence.failures == []


def test_the_runs_own_window_refused_before_the_press_fails_with_its_reason_and_no_claim_that_needs_a_cut(
        session, monkeypatch):
    """This morning's path (daily full run 52639482375): the same finally, so the same two False claims beside it."""
    why = ("the in-use check before the Reset could not state the run's own ~/Uploads changes: the run's own ~/Uploads "
           "window is 216.6 s long, longer than the tool's 120 s; so nothing was pressed")
    monkeypatch.setattr(journeys, "require_may_disrupt", _refuse(AssertionError(why)))
    evidence = EvidenceLog()
    with pytest.raises(AssertionError, match="216.6 s long"), no_skip():
        test_power_cycle.test_reset_button_power_cycles_the_board(lambda: session, evidence)
    assert session.clicks == []
    assert not set(CUT_CLAIMS) & set(_recorded(evidence))


def test_a_reset_that_was_pressed_keeps_both_cut_claims_and_fails_them_when_the_cut_was_not_read(session, monkeypatch):
    monkeypatch.setattr(journeys, "require_may_disrupt", lambda session, press: None)

    def never_told(*args, **kwargs):
        raise TimeoutError("the gateway's power lines never came")
    monkeypatch.setattr(journeys, "_power_cycle_is_told", never_told)
    evidence = EvidenceLog()
    with pytest.raises(TimeoutError), no_skip():
        test_power_cycle.test_reset_button_power_cycles_the_board(lambda: session, evidence)
    assert session.clicks == ["#reset44"]
    failed = {e.description: e.detail for e in evidence.failures}
    for claim in CUT_CLAIMS:
        assert failed[claim] == "the gateway's off line was not read, so the cut cannot be placed"


def test_an_in_use_refusal_raised_after_the_press_was_made_still_fails_on_the_cut_claims(session, monkeypatch):
    """Whatever is raised once the click may have been made, a Reset with missing evidence is never a skip."""
    monkeypatch.setattr(journeys, "require_may_disrupt", lambda session, press: None)

    def refused_late(*args, **kwargs):
        raise presscheck.InUseBeforePress("the Reset", IN_USE)
    monkeypatch.setattr(journeys, "_power_cycle_is_told", refused_late)
    evidence = EvidenceLog()
    try:
        test_power_cycle.test_reset_button_power_cycles_the_board(lambda: session, evidence)
    except pytest.skip.Exception as exc:  # a skip out of pytest.raises would skip this test, not fail it
        pytest.fail(f"a Reset that was pressed became a skip: {exc}")
    except pytest.fail.Exception as exc:
        assert "the evidence already recorded did not hold" in str(exc)
    else:
        pytest.fail("the late refusal neither skipped nor failed")
    assert session.clicks == ["#reset44"]
    assert set(CUT_CLAIMS) <= {e.description for e in evidence.failures}


def test_a_click_that_raised_may_have_pressed_so_both_cut_claims_are_kept(session, monkeypatch):
    """The press is noted before the click: a click whose confirmation went wrong may still have cut the power."""
    monkeypatch.setattr(journeys, "require_may_disrupt", lambda session, press: None)

    def clicked_then_raised(page, selector):
        session.clicks.append(selector)
        raise TimeoutError("the page's question was not answered in time")
    monkeypatch.setattr(journeys, "click_and_confirm", clicked_then_raised)
    evidence = EvidenceLog()
    with pytest.raises(TimeoutError), no_skip():
        test_power_cycle.test_reset_button_power_cycles_the_board(lambda: session, evidence)
    assert session.clicks == ["#reset44"]
    assert set(CUT_CLAIMS) <= {e.description for e in evidence.failures}
