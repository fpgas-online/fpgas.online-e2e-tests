"""e2e.presscheck: the in-use check immediately before each press (issue 146), with a fake terminal and check."""

import pytest

from e2e import daily_full, inuse, presscheck, presslog
from e2e.board import Board
from e2e.evidence import EvidenceLog
from e2e.terminal import TerminalBusy
from tests.busy import skip_for_busy_terminal

BOARD = Board("pi-sw2-p30", 30, "Acorn CLE-215+")
AT = "2026-12-30 05:00:00 UTC"


class Terminal:
    def __init__(self, log, status=0):
        self.log, self.status = log, status

    def run(self, command, timeout=30.0, settle=1.5):
        self.log.append(("typed", command))

    def exit_status(self):
        self.log.append(("typed", "echo $?"))
        return self.status, f"it printed {self.status}"


class Session:
    def __init__(self, verdict, status=0):
        self.log = []
        self.board, self.terminal = BOARD, Terminal(self.log, status)
        self.verdict = verdict

    def inuse_check(self, nonce, own):
        self.log.append(("checked", nonce, own))
        return self.verdict


@pytest.fixture(autouse=True)
def fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(presscheck, "_own", {})
    log = tmp_path / "presses.txt"
    monkeypatch.setenv(presslog.ENV, str(log))
    return log


def _nonce_typed(session):
    (typed,) = [c for k, c, *_ in session.log if k == "typed" and c.startswith("tmux set-option")]
    assert typed.startswith("tmux set-option -p @fo_self ")
    return typed.rsplit(" ", 1)[1]


IDLE = inuse.Verdict(inuse.IDLE, (), AT, (inuse.LEFT_OUT_AS_OURS,))
IN_USE = inuse.Verdict(inuse.IN_USE, ("ssh terminal, 0 s ago",), AT,
                       ("yours: nothing left out (its session has 2 clients)",))
UNKNOWN = inuse.Verdict(inuse.UNKNOWN, ("could not check commands of other logins",), AT)


def test_idle_presses_after_typing_a_fresh_nonce_and_checking_with_it(fresh):
    session = Session(IDLE)
    assert presscheck.check_before_press(session, "the Reset") is IDLE
    nonce = _nonce_typed(session)
    assert inuse.NONCE.fullmatch(nonce)
    assert session.log[-1] == ("checked", nonce, None)  # the check comes after the nonce is set, and with it
    assert [k for k, *_ in session.log] == ["typed", "typed", "checked"]
    (line,) = fresh.read_text().splitlines()
    assert line.startswith(presslog.CHECK)
    assert line.endswith(f": before the Reset: in use? {IDLE.said()} [{presscheck.NOTHING_STATED}]")


def test_each_check_types_a_new_nonce():
    nonces = set()
    for _ in range(5):
        session = Session(IDLE)
        presscheck.check_before_press(session, "the detach")
        nonces.add(_nonce_typed(session))
    assert len(nonces) == 5


@pytest.mark.parametrize("verdict", [IN_USE, UNKNOWN])
def test_in_use_or_unknown_raises_and_says_why_in_the_scripts_words(fresh, verdict):
    session = Session(verdict)
    with pytest.raises(presscheck.InUseBeforePress) as raised:
        presscheck.check_before_press(session, "the detach")
    assert raised.value.verdict is verdict and raised.value.press == "the detach"
    assert str(raised.value) == f"in use by a visitor before the detach: {verdict.said()}"
    (line,) = fresh.read_text().splitlines()
    assert f": before the detach: in use? {verdict.said()} [" in line  # logged before it raises


def test_the_refusal_says_the_scripts_why_word_for_word_and_adds_nothing():
    with pytest.raises(presscheck.InUseBeforePress) as raised:
        presscheck.check_before_press(Session(IN_USE), "the Reset")
    assert str(raised.value).endswith(": ssh terminal, 0 s ago [yours: nothing left out (its session has 2 clients)]")


@pytest.mark.parametrize("status", [1, None])
def test_a_nonce_that_could_not_be_set_fails_and_nothing_is_checked(fresh, status):
    session = Session(IDLE, status=status)
    with pytest.raises(AssertionError, match="could not mark the run's own terminal"):
        presscheck.check_before_press(session, "the Reset")
    assert not any(k == "checked" for k, *_ in session.log)
    assert not fresh.exists()


def test_the_refusal_is_neither_an_assertion_nor_a_busy_terminal():
    """acorn.py's handlers catch AssertionError and TerminalBusy on the way out; this must reach the test."""
    assert not issubclass(presscheck.InUseBeforePress, (AssertionError, TerminalBusy))


def test_no_change_states_nothing_and_each_of_the_runs_changes_is_its_own_window(monkeypatch):
    monkeypatch.setattr(presscheck, "_RUN_STARTED", 50.0)
    monkeypatch.setattr(presscheck.time, "monotonic", lambda: 400.0)
    assert presscheck.own(BOARD.hostname) is None
    presscheck.note_own_change(BOARD.hostname, 100.0, 104.5)  # the upload: just before the POST to the answer
    presscheck.note_own_change(BOARD.hostname, 130.0, 131.0)  # the delete: just before the rm to its prompt back
    assert presscheck.own(BOARD.hostname) == inuse.OwnChanges(((100.0, 104.5), (130.0, 131.0)))
    assert presscheck.own("pi-sw2-p31") is None  # per board
    session = Session(IDLE)
    presscheck.check_before_press(session, "the Reset")
    assert session.log[-1][2] == inuse.OwnChanges(((100.0, 104.5), (130.0, 131.0)))  # stated to the check


def test_a_line_with_the_runs_window_adds_nothing_of_its_own(fresh, monkeypatch):
    """The window is in the check's own notes, as the tool says it; only "nothing stated" is added here."""
    monkeypatch.setattr(presscheck, "_RUN_STARTED", 50.0)
    monkeypatch.setattr(presscheck.time, "monotonic", lambda: 1000.0)  # not this machine's clock
    presscheck.note_own_change(BOARD.hostname, 100.0, 104.0)
    stated = inuse.Verdict(inuse.IDLE, (), AT, ("your upload window at the check: 150-181 s ago (±5 s)",))
    presscheck.check_before_press(Session(stated), "the Reset")
    (line,) = fresh.read_text().splitlines()
    assert line.endswith(f": before the Reset: in use? {stated.said()}")


@pytest.mark.parametrize(("changes", "why"), [
    ([(100.0, 230.0)], "longer than the tool's 120 s"),
    ([(10.0, 20.0)], "before the run began"),
    ([(100.0, 160.0), (200.0, 255.0)], "together cover 125.0 s"),
])
def test_windows_the_tool_would_refuse_fail_before_anything_is_typed(fresh, monkeypatch, changes, why):
    monkeypatch.setattr(presscheck, "_RUN_STARTED", 50.0)
    monkeypatch.setattr(presscheck.time, "monotonic", lambda: 1000.0)  # not this machine's clock: CI's is small
    for start, end in changes:
        presscheck.note_own_change(BOARD.hostname, start, end)
    session = Session(IDLE)
    with pytest.raises(AssertionError, match=f"could not state the run's own ~/Uploads changes: .*{why}"):
        presscheck.check_before_press(session, "the Reset")
    assert session.log == [] and not fresh.exists()


def test_the_busy_words_are_the_daily_runs():
    assert presscheck.BUSY == daily_full.BUSY


def test_a_refusal_skips_for_busy_and_two_are_passed_over(tmp_path):
    with pytest.raises(presscheck.InUseBeforePress) as raised:
        presscheck.check_before_press(Session(IN_USE), "the load")
    with pytest.raises(pytest.skip.Exception, match="in use by a visitor before the load"):
        skip_for_busy_terminal(EvidenceLog(), raised.value)
    results = {m: ("skipped", str(raised.value)) for m in daily_full.DISRUPTIVE}
    assert daily_full.passed_over(results, 0)


def test_a_refusal_after_evidence_that_did_not_hold_still_fails():
    evidence = EvidenceLog()
    with pytest.raises(AssertionError):
        evidence.ground_truth("the uploaded file was deleted from ~/Uploads", False, detail="x")
    with pytest.raises(presscheck.InUseBeforePress) as raised:
        presscheck.check_before_press(Session(IN_USE), "the detach")
    with pytest.raises(pytest.fail.Exception, match="evidence already recorded did not hold"):
        skip_for_busy_terminal(evidence, raised.value)


def test_the_summary_tells_a_check_from_a_press(tmp_path):
    out = tmp_path
    (out / daily_full.PRESSES).write_text(
        "checked: acorn-olive: before the Reset: in use? idle (checked x)\nacorn-olive: Reset pressed at y\n"
    )
    assert daily_full._presses("L", out) == [
        "L: checked: acorn-olive: before the Reset: in use? idle (checked x)",
        "L: pressed: acorn-olive: Reset pressed at y",
    ]
