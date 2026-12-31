"""After a Reset, an Acorn CLE-215+'s card is read once, through the run's own terminal, after the registry showed the
board's new boot checked and the board read idle; anything else types nothing (e2e-tests issue 168).

Daily full run 52864413475 passed its Reset with no reading of the card at all: only the registry's boot check stood in
for it.
"""

import datetime
from types import SimpleNamespace

import pytest

from e2e import acorn, inuse, journeys, presscheck, presslog
from e2e.board import Board
from e2e.evidence import EvidenceLog
from e2e.registrywatch import RegistryWatch, Sample
from e2e.terminal import TerminalBusy, TerminalNotOwn
from tests.unit.test_acorn_decisions import CLE101, CLE215P, SQRL_FACTORY, VENDOR_XDMA
from tests.unit.test_reset_refusal import session as session  # noqa: F401 - the Reset journey's fixture

UTC = datetime.UTC
CUT = datetime.datetime(2026, 12, 31, 0, 6, 2, tzinfo=UTC)  # the gateway's off line of daily run 52864413475
CYCLES = [SimpleNamespace(off_at="00:06:02")]
BEFORE = Sample(t=0.0, condition="operational", offered=True, check="pass",
                at=datetime.datetime(2026, 12, 31, 0, 5, 50, tzinfo=UTC),
                check_at=datetime.datetime(2026, 12, 30, 23, 46, 0, tzinfo=UTC))
VERIFYING = Sample(t=90.0, condition="checking", offered=False, check="verifying",
                   at=datetime.datetime(2026, 12, 31, 0, 7, 20, tzinfo=UTC))
BACK = Sample(t=112.0, condition="operational", offered=True, check="pass",
              at=datetime.datetime(2026, 12, 31, 0, 7, 42, tzinfo=UTC),
              check_at=datetime.datetime(2026, 12, 31, 0, 7, 40, tzinfo=UTC))
IN_USE = inuse.Verdict(state=inuse.IN_USE, why=("ssh terminal, 0 s ago",), at="2026-12-31 00:08:00")
CARD_BACK = journeys.CARD_BACK


class FakeTerminal:
    def __init__(self, log, answer="", joined=None, busy=None):
        self.log, self.answer, self.joined, self.busy = log, answer, joined, busy
        self.typed = []

    def joined_window(self):
        self.log.append("own window?")
        return self.joined

    def run(self, command, timeout=30.0, settle=1.5):
        if self.busy:
            raise self.busy
        self.typed.append(command)
        self.log.append(f"typed {command}")
        return SimpleNamespace(text=self.answer)


class FakeWatch:
    """RegistryWatch.wait_for over fixed samples, logging the wait."""

    def __init__(self, log, samples):
        self.log, self.samples = log, samples

    def wait_for(self, done, timeout):
        self.log.append("registry back?")
        return next((s for s in self.samples if done(s)), None)


@pytest.fixture
def harness(monkeypatch):
    log, said = [], []
    monkeypatch.setattr(presslog, "record", lambda what: said.append(what))

    def make(fpga_board="Acorn CLE-215+", answer=CLE215P, samples=(BEFORE, VERIFYING, BACK), joined=None, busy=None,
             refuse=None):
        def require_may_disrupt(session, press):
            log.append(f"in-use check before {press}")
            if refuse:
                raise refuse
        monkeypatch.setattr(journeys, "require_may_disrupt", require_may_disrupt)
        board = Board(hostname="pi-sw2-p44", port=44, fpga_board=fpga_board, label="acorn-test 0x1 on Pi 5 1 GB 1")
        terminal = FakeTerminal(log, answer, joined, busy)
        return SimpleNamespace(board=board, terminal=terminal), FakeWatch(log, list(samples))

    return SimpleNamespace(make=make, log=log, said=said)


def _read(harness, cycles=CYCLES, **kwargs):
    session, watch = harness.make(**kwargs)
    evidence = EvidenceLog()
    raised = None
    try:
        journeys.read_the_card_after_the_reset(session, evidence, watch, cycles)
    except AssertionError as exc:
        raised = exc
    return session.terminal.typed, evidence, raised


def test_a_cle_215_plus_back_on_the_bus_holds_and_is_read_once_after_the_registry_and_the_in_use_check(harness):
    typed, evidence, raised = _read(harness)
    assert raised is None
    assert typed == [acorn.IDENTIFY]
    [entry] = evidence.entries
    assert (entry.description, entry.passed) == (CARD_BACK, True)
    assert "a converted CLE-215+" in entry.detail
    assert harness.log == ["registry back?", "own window?", f"in-use check before {journeys.CARD_READ}",
                           f"typed {acorn.IDENTIFY}"]
    assert harness.said == []


@pytest.mark.parametrize(("answer", "why"), [
    ("", acorn.NO_CARD),
    (CLE101, "a CLE-101"),
    (SQRL_FACTORY, "another image"),
    (VENDOR_XDMA, "another image"),
])
def test_a_card_that_is_missing_or_not_the_design_on_a_cle_215_plus_fails_after_one_read(harness, answer, why):
    typed, evidence, raised = _read(harness, answer=answer)
    assert typed == [acorn.IDENTIFY]  # once: no second listing, whatever it showed
    assert isinstance(raised, AssertionError)
    [entry] = evidence.failures
    assert entry.description == CARD_BACK
    assert why in entry.detail
    assert "acorn.DESIGN_ID with acorn.CLE215P_SUBSYSTEM" in entry.detail
    assert f"`{acorn.IDENTIFY}` printed " in entry.detail


def test_a_board_in_use_at_the_check_is_not_read_said_and_no_claim(harness):
    typed, evidence, raised = _read(harness, refuse=presscheck.InUseBeforePress(journeys.CARD_READ, IN_USE))
    assert (typed, evidence.entries, raised) == ([], [], None)
    [line] = harness.said
    assert f"{journeys.CARD_READ}: not read at " in line
    assert "in use by a visitor before the PCIe read after the Reset: in use (checked 2026-12-31 00:08:00)" in line


def test_a_busy_shell_line_types_nothing_said_and_no_claim(harness):
    typed, evidence, raised = _read(harness, busy=TerminalBusy("the shell's line holds a command someone typed"))
    assert (typed, evidence.entries, raised) == ([], [], None)
    assert "someone typed; so the listing was not typed" in harness.said[0]


def test_a_terminal_not_in_its_own_window_fails_as_everywhere_and_types_nothing(harness):
    """After the run opened its own terminal, a window not its own means something is wrong: TerminalNotOwn (#74)."""
    session, watch = harness.make(joined="the login joined a window it did not make")
    evidence = EvidenceLog()
    with pytest.raises(TerminalNotOwn, match="before the PCIe read after the Reset, nothing typed: the login joined"):
        journeys.read_the_card_after_the_reset(session, evidence, watch, CYCLES)
    assert session.terminal.typed == [] and evidence.entries == [] and harness.said == []
    assert harness.log == ["registry back?", "own window?"]  # no in-use check either: it types its marker


@pytest.mark.parametrize("samples", [
    (BEFORE,),  # the old boot's pass, checked before the cut: not the new boot's
    (BEFORE, VERIFYING),
    (BEFORE, Sample(t=112.0, error="URLError: timed out", at=BACK.at)),
])
def test_a_registry_that_never_shows_the_new_boot_checked_fails_and_types_nothing(harness, samples):
    typed, evidence, raised = _read(harness, samples=samples)
    assert typed == []
    assert f"in-use check before {journeys.CARD_READ}" not in harness.log
    assert isinstance(raised, AssertionError)
    assert "not read: the registry did not show the board operational" in evidence.failures[0].detail
    assert "REGISTRY_BACK_WAIT" in evidence.failures[0].detail


def test_an_unread_cut_fails_and_types_nothing(harness):
    typed, evidence, raised = _read(harness, cycles=[])
    assert typed == [] and harness.log == []
    assert "the gateway's off line was not read" in evidence.failures[0].detail


def test_a_refused_identity_fails_and_types_nothing(harness):
    typed, evidence, raised = _read(harness, refuse=journeys.DisruptionRefused("refused: a protected device"))
    assert typed == []
    assert evidence.failures[0].detail == "not read: refused: a protected device"


@pytest.mark.parametrize("fpga_board", ["Acorn CLE-101", "Arty A7-35T", "Fomu", "Tiny Tapeout FPGA", ""])
def test_any_board_the_run_would_not_load_is_left_alone(harness, fpga_board):
    typed, evidence, raised = _read(harness, fpga_board=fpga_board)
    assert (typed, evidence.entries, raised, harness.log, harness.said) == ([], [], None, [], [])


@pytest.mark.parametrize(("sample", "back"), [
    (BACK, True),
    (BEFORE, False),  # its pass was set before the cut
    (VERIFYING, False),
    (Sample(t=1.0, condition="operational", offered=False, check="pass", at=BACK.at, check_at=BACK.check_at), False),
    (Sample(t=1.0, condition="checking", offered=True, check="pass", at=BACK.at, check_at=BACK.check_at), False),
    (Sample(t=1.0, condition="operational", offered=True, check="pass", at=BACK.at), False),  # no check time
    (Sample(t=1.0, error="HTTPError 502", at=BACK.at), False),
    # The boundary: the power went off somewhere in the off line's second, so a check dated within it may precede it.
    (Sample(t=1.0, condition="operational", offered=True, check="pass", at=BACK.at, check_at=CUT), False),
    (Sample(t=1.0, condition="operational", offered=True, check="pass", at=BACK.at,
            check_at=CUT + datetime.timedelta(milliseconds=999)), False),
    (Sample(t=1.0, condition="operational", offered=True, check="pass", at=BACK.at,
            check_at=CUT + datetime.timedelta(seconds=1)), True),
])
def test_back_after_is_the_new_boot_checked(sample, back):
    assert journeys.back_after(sample, CUT) is back


def test_wait_for_reads_the_watchs_own_samples_and_gives_up_at_its_timeout():
    fetched = []
    watch = RegistryWatch("https://welland.fpgas.online", "pi-sw2-p44", fetch=lambda url: fetched.append(url))
    watch.samples = [BEFORE, BACK]
    assert watch.wait_for(lambda s: s is BACK, timeout=0.0) is BACK
    assert watch.wait_for(lambda s: s is BEFORE, timeout=0.05, poll=0.01) is None  # only the newest counts
    watch.samples = []
    assert watch.wait_for(lambda s: True, timeout=0.0) is None
    assert fetched == []


def test_wait_for_returns_the_sample_it_checked_when_the_watch_appends_meanwhile():
    """The watch's thread may append between the check and the return: the sample checked is the one returned."""
    watch = RegistryWatch("https://welland.fpgas.online", "pi-sw2-p44", fetch=lambda url: None)
    watch.samples = [BEFORE, BACK]

    def done(sample):
        watch.samples.append(VERIFYING)  # what the watch's thread may do just then
        return sample is BACK
    assert watch.wait_for(done, timeout=0.0) is BACK


def test_the_reset_journey_reads_the_card_after_the_boot_and_before_the_watch_stops(session, monkeypatch):  # noqa: F811
    log = []
    monkeypatch.setattr(journeys, "require_may_disrupt", lambda session, press: None)
    monkeypatch.setattr(journeys, "_reset_and_boot", lambda *args: log.append("boot"))
    monkeypatch.setattr(journeys, "read_the_card_after_the_reset",
                        lambda session, evidence, watch, cycles: log.append(("card", watch.__class__.__name__)))
    stop = journeys.RegistryWatch.stop
    monkeypatch.setattr(journeys.RegistryWatch, "stop", lambda self: log.append("watch stopped") or stop(self))
    journeys.reset_power_cycles_the_board(session, EvidenceLog())
    assert log == ["boot", ("card", "FakeWatch"), "watch stopped"]
