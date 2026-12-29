"""The daily full run (issue 96): its board list, how it picks the first idle board, its workflow and its alarms."""

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from e2e import daily_full, inuse, run_alarm
from e2e.daily_full import NOT_TESTED_STEP, disruptive_results, load_boards, passed_over

ROOT = Path(__file__).parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "daily-full.yml"

IDLE = inuse.Verdict(inuse.IDLE, (), "2026-12-29 12:00:00 UTC")


class Clock:
    """A fake clock for the re-check after a Reset: time moves only when the run waits, and each wait is recorded."""

    def __init__(self):
        self.t = 0.0
        self.waits = []

    def now(self):
        return self.t

    def wait(self, seconds):
        self.waits.append(seconds)
        self.t += seconds


def decide(labels, run, in_use=lambda label: IDLE, clock=None, **kwargs):
    """daily_full.decide with a fake in-use check that reads every board idle, unless a test passes its own, and a
    fake clock."""
    clock = clock or Clock()
    return daily_full.decide(labels, run=run, in_use=in_use, wait=clock.wait, now=clock.now, **kwargs)


def test_decide_has_no_default_that_reaches_a_board():
    with pytest.raises(TypeError):
        daily_full.decide(["acorn-olive 0x0054e48664b04854"])
    with pytest.raises(TypeError):
        daily_full.decide(["acorn-olive 0x0054e48664b04854"], run=lambda label, out: (0, None))
    with pytest.raises(TypeError):
        daily_full.decide(
            ["acorn-olive 0x0054e48664b04854"], run=lambda label, out: (0, None), in_use=lambda label: IDLE
        )


# -- the list ---------------------------------------------------------------------------------------------------------


def test_the_list_is_the_coordinators_four_acorns_in_order():
    """olive and willow first, so issue 132's runs stay comparable, then linden and sycamore (issue 145)."""
    assert load_boards() == [
        "acorn-olive 0x0054e48664b04854",
        "acorn-willow 0x0054b48664b04854",
        "acorn-linden 0x0044a48664b0485c",
        "acorn-sycamore 0x0058cc8664b04854",
    ]


def test_no_board_on_the_list_is_protected():
    """The file's own rule, checked against the protected list for every row, the two new ones included."""
    from e2e.protection import load_protected

    protected = {p.label for p in load_protected().values()}
    assert protected, "the protected list is empty: the check below would prove nothing"
    for label in load_boards():
        assert label.split()[0] not in protected, label


@pytest.mark.parametrize(
    ("label", "why"),
    [
        ("acorn-holly 0x00200c8664b04854", "protected"),
        ("pi-sw2-p44", "not an Acorn"),
        ("Pi 5 1 GB c36b093f773d46b8", "not an Acorn"),
        ("tt-chip 5fc4052b3f2b54ff", "not an Acorn"),
        ("fomu-x 0x0054e48664b04854", "not an Acorn"),
        ("arty-a7 0x0054e48664b04854", "not an Acorn"),
        ("acorn-olive", "not an Acorn"),
    ],
)
def test_a_list_that_breaks_a_rule_stops_the_run(tmp_path, label, why):
    f = tmp_path / "boards.toml"
    f.write_text(f'[[board]]\nlabel = "{label}"\n')
    with pytest.raises(ValueError, match="protected" if why == "protected" else "generated label"):
        load_boards(f)


def test_an_empty_or_doubled_list_stops_the_run(tmp_path):
    f = tmp_path / "boards.toml"
    f.write_text("")
    with pytest.raises(ValueError, match="no"):
        load_boards(f)
    f.write_text('[[board]]\nlabel = "acorn-olive 0x0054e48664b04854"\n' * 2)
    with pytest.raises(ValueError, match="twice"):
        load_boards(f)


def test_nothing_names_the_other_site():
    for path in (WORKFLOW, ROOT / "e2e" / "daily_full.py", ROOT / "e2e" / "daily_boards.toml"):
        assert "ps1" not in path.read_text().lower(), path
    assert daily_full.SITE == "welland"


# -- the first idle board ---------------------------------------------------------------------------------------------

BUSY = "the board named by --boards was in use by a visitor:\n  acorn-olive: a visitor typed"


def junit(tmp_path, name, cases):
    """A pytest junit report with the given (module, outcome, message) test cases."""
    rows = []
    for module, outcome, message in cases:
        inner = {
            "passed": "",
            "failed": f'<failure message="{message}"/>',
            "skipped": f'<skipped message="{message}"/>',
        }
        rows.append(f'<testcase classname="tests.shared.{module}" name="t[chromium]">{inner[outcome]}</testcase>')
    path = tmp_path / f"{name}.xml"
    path.write_text(f'<testsuites><testsuite>{"".join(rows)}</testsuite></testsuites>')
    return path


def runner(tmp_path, outcomes):
    """A fake run_board: each label's (exit code, cases), recording the order tried."""
    tried = []

    def run(label, out):
        tried.append(label)
        rc, cases = outcomes[label]
        return rc, junit(tmp_path, label.split()[0], cases)

    return run, tried


ALL_PASS = [("test_bitstream_upload", "passed", ""), ("test_power_cycle", "passed", ""),
            ("test_direct_ssh", "passed", "")]
ALL_BUSY = [("test_bitstream_upload", "skipped", BUSY), ("test_power_cycle", "skipped", BUSY),
            ("test_direct_ssh", "passed", "")]
OLIVE, WILLOW, LINDEN, SYCAMORE = load_boards()


def test_the_first_idle_board_decides_and_the_second_is_not_touched(tmp_path):
    run, tried = runner(tmp_path, {OLIVE: (0, ALL_PASS)})
    rc, out, _ = decide([OLIVE, WILLOW], run=run)
    assert (rc, out, tried) == (0, {"tested": "true", "board": OLIVE}, [OLIVE])


def test_a_busy_first_board_is_passed_over_and_the_second_decides(tmp_path):
    failed = [("test_bitstream_upload", "failed", "boom"), ("test_power_cycle", "passed", "")]
    run, tried = runner(tmp_path, {OLIVE: (0, ALL_BUSY), WILLOW: (1, failed)})
    rc, out, lines = decide([OLIVE, WILLOW], run=run)
    assert (rc, out["board"], tried) == (1, WILLOW, [OLIVE, WILLOW])
    assert any(line.startswith(f"{OLIVE}: a visitor was on its terminal") for line in lines)


def test_every_board_busy_is_not_tested_and_not_a_failure(tmp_path):
    run, _ = runner(tmp_path, {OLIVE: (0, ALL_BUSY), WILLOW: (0, ALL_BUSY)})
    rc, out, lines = decide([OLIVE, WILLOW], run=run)
    assert (rc, out) == (0, {"tested": "false"})
    assert "no board on the list was idle" in lines[-1]


@pytest.mark.parametrize(
    "cases",
    [
        # one disruptive test ran: the board was disrupted, so it decides
        [("test_bitstream_upload", "skipped", BUSY), ("test_power_cycle", "passed", "")],
        # skipped for another reason than a visitor
        [("test_bitstream_upload", "skipped", "not eligible"), ("test_power_cycle", "skipped", "deploy")],
    ],
)
def test_only_a_visitor_on_every_disruptive_test_passes_a_board_over(tmp_path, cases):
    path = junit(tmp_path, "x", cases)
    assert not passed_over(disruptive_results(path), 0)


def test_a_busy_board_where_another_test_failed_decides_the_day_as_a_failure(tmp_path):
    """The review of PR 103: a failure on a passed-over board was dropped, and the next board's pass hid it."""
    run, tried = runner(tmp_path, {OLIVE: (1, ALL_BUSY), WILLOW: (0, ALL_PASS)})
    assert decide([OLIVE, WILLOW], run=run)[0] == 1
    assert tried == [OLIVE]


@pytest.mark.parametrize(
    "cases",
    [
        [("test_bitstream_upload", "passed", ""), ("test_power_cycle", "skipped", BUSY)],
        [("test_bitstream_upload", "skipped", BUSY), ("test_power_cycle", "passed", "")],
        [("test_bitstream_upload", "passed", ""),
         ("test_power_cycle", "skipped", "a deploy started during the run: welland: not tested, a deploy is in")],
    ],
)
def test_one_disruptive_test_skipped_for_a_visitor_or_a_deploy_is_not_tested_and_no_next_board(tmp_path, cases):
    """The review of PR 103: such a day counted as passed, so the alarms went quiet with the Reset never run."""
    run, tried = runner(tmp_path, {OLIVE: (0, cases), WILLOW: (0, ALL_PASS)})
    rc, out, _ = decide([OLIVE, WILLOW], run=run)
    assert (rc, out, tried) == (0, {"tested": "false", "board": OLIVE}, [OLIVE])


@pytest.mark.parametrize(
    "cases",
    [
        [("test_bitstream_upload", "skipped", "acorn-olive: the card is not eligible"),
         ("test_power_cycle", "passed", "")],
        [("test_bitstream_upload", "skipped", "no bitstream"), ("test_power_cycle", "skipped", "no bitstream")],
    ],
)
def test_a_disruptive_test_skipped_for_another_reason_fails_the_day(tmp_path, cases):
    run, _ = runner(tmp_path, {OLIVE: (0, cases)})
    assert decide([OLIVE], run=run)[0] == 1


def test_a_pass_without_both_disruptive_tests_in_the_report_fails(tmp_path):
    run, _ = runner(tmp_path, {OLIVE: (0, [("test_power_cycle", "passed", "")])})
    assert decide([OLIVE], run=run)[0] == 1


def test_a_board_whose_suite_failed_decides_with_its_exit_code(tmp_path):
    run, _ = runner(tmp_path, {OLIVE: (1, ALL_PASS)})
    assert decide([OLIVE], run=run)[:2] == (1, {"tested": "true", "board": OLIVE})


def test_a_deploy_that_skipped_every_live_test_is_not_tested_not_failed(tmp_path):
    """The delta review of PR 103: rc 6 from hold skips raised the failed alarm as "nothing observed"."""
    held = "a deploy started during the run: welland: not tested, a deploy is in progress"
    cases = [("test_bitstream_upload", "skipped", held), ("test_power_cycle", "skipped", held),
             ("test_direct_ssh", "skipped", held)]
    run, tried = runner(tmp_path, {OLIVE: (6, cases), WILLOW: (0, ALL_PASS)})
    assert decide([OLIVE, WILLOW], run=run)[:2] == (0, {"tested": "false", "board": OLIVE})
    assert tried == [OLIVE]


def test_nothing_observed_is_said_by_its_own_step(tmp_path):
    run, _ = runner(tmp_path, {OLIVE: (6, ALL_PASS)})
    assert decide([OLIVE], run=run)[:2] == (0, {"tested": "true", "board": OLIVE, "observed": "false"})


def test_a_run_that_wrote_no_report_fails_on_that_board(tmp_path):
    assert decide([OLIVE], run=lambda label, out: (3, tmp_path / "none.xml"))[0] == 3
    assert decide([OLIVE], run=lambda label, out: (0, tmp_path / "none.xml"))[0] == 1


# -- a card off the bus before the load: the Reset first, then the load (issue 143) -----------------------------------

NO_CARD = ("acorn-olive 0x0054e48664b04854 on Pi 5 1 GB c36b093f773d46b8: no card on the bus at 0001:01:00.0: "
           "lspci printed nothing")
CARD_ABSENT = [("test_bitstream_upload", "skipped", NO_CARD), ("test_power_cycle", "passed", ""),
               ("test_direct_ssh", "passed", "")]


def in_turn(tmp_path, runs):
    """A fake run_board giving each call its (exit code, cases) in turn; records (label, tests) of each call."""
    calls = []

    def run(label, out, tests=daily_full.SUITE):
        rc, cases = runs[len(calls)]
        calls.append((label, tests))
        return rc, junit(tmp_path, f"call{len(calls)}", cases)

    return run, calls


def test_a_card_present_at_the_start_is_loaded_once_in_the_suite(tmp_path):
    run, calls = in_turn(tmp_path, [(0, ALL_PASS)])
    rc, out, lines = decide([OLIVE, WILLOW], run=run)
    assert (rc, out, calls) == (0, {"tested": "true", "board": OLIVE}, [(OLIVE, daily_full.SUITE)])
    assert not any(daily_full.RESET_FIRST in line for line in lines)


def test_a_card_absent_at_the_start_is_loaded_after_the_reset_and_the_day_passes(tmp_path):
    """Run 52429374087: a visitor's design had taken the card off the bus; the day's purpose is met in one run."""
    run, calls = in_turn(tmp_path, [(0, CARD_ABSENT), (0, [("test_bitstream_upload", "passed", "")])])
    rc, out, lines = decide([OLIVE, WILLOW], run=run)
    assert (rc, out) == (0, {"tested": "true", "board": OLIVE})
    assert calls == [(OLIVE, daily_full.SUITE), (OLIVE, daily_full.UPLOAD_TEST)]
    assert any(daily_full.RESET_FIRST in line for line in lines)
    assert lines[-1] == f"{OLIVE}: the load after the Reset: exit 0; passed"


def test_a_load_that_fails_after_the_reset_fails_the_day(tmp_path):
    """A recurrence of issue 132 after a Reset-first is a failed load, said as such, not a skip."""
    failed = [("test_bitstream_upload", "failed", "isc_done 0, and no card on the bus after the load")]
    run, calls = in_turn(tmp_path, [(0, CARD_ABSENT), (1, failed)])
    rc, out, lines = decide([OLIVE, WILLOW], run=run)
    assert (rc, out, len(calls)) == (1, {"tested": "true", "board": OLIVE}, 2)
    assert "failed (isc_done 0" in lines[-1]


def test_a_card_still_absent_after_the_reset_fails_the_day(tmp_path):
    run, _ = in_turn(tmp_path, [(0, CARD_ABSENT), (daily_full.observed.EXIT_CODE,
                                                   [("test_bitstream_upload", "skipped", NO_CARD)])])
    rc, _, lines = decide([OLIVE], run=run)
    assert rc == 1
    assert "the day's purpose was not met" in lines[-1]
    assert any("the load after the Reset" in line for line in lines)


def test_a_visitor_who_comes_before_the_load_after_the_reset_makes_the_day_not_tested(tmp_path):
    run, _ = in_turn(tmp_path, [(0, CARD_ABSENT), (daily_full.observed.EXIT_CODE,
                                                   [("test_bitstream_upload", "skipped", BUSY)])])
    rc, out, _ = decide([OLIVE, WILLOW], run=run)
    assert (rc, out) == (0, {"tested": "false", "board": OLIVE})



def test_a_deploy_that_begins_before_the_load_after_the_reset_makes_the_day_not_tested(tmp_path):
    held = f"{daily_full.HELD} a deploy is in progress"
    run, calls = in_turn(tmp_path, [(0, CARD_ABSENT), (daily_full.observed.EXIT_CODE,
                                                       [("test_bitstream_upload", "skipped", held)])])
    rc, out, _ = decide([OLIVE, WILLOW], run=run)
    assert (rc, out, len(calls)) == (0, {"tested": "false", "board": OLIVE}, 2)


def test_a_load_after_the_reset_missing_from_its_report_fails_the_day(tmp_path):
    run, _ = in_turn(tmp_path, [(0, CARD_ABSENT), (0, [])])
    rc, _, lines = decide([OLIVE], run=run)
    assert rc == 1
    assert lines[-2] == f"{OLIVE}: the load after the Reset: exit 0; missing"
    assert "lacks test_bitstream_upload" in lines[-1]


def test_a_load_after_the_reset_that_wrote_no_report_fails_the_day(tmp_path):
    calls = []

    def run(label, out, tests=daily_full.SUITE):
        calls.append(tests)
        if tests == daily_full.SUITE:
            return 0, junit(tmp_path, "suite", CARD_ABSENT)
        return 3, tmp_path / "never-written.xml"

    rc, out, lines = decide([OLIVE], run=run)
    assert (rc, out, calls) == (3, {"tested": "true", "board": OLIVE}, [daily_full.SUITE, daily_full.UPLOAD_TEST])
    assert "the load after the Reset wrote no report (exit 3)" in lines[-1]

@pytest.mark.parametrize(
    ("rc", "cases"),
    [
        # the Reset failed: the day fails as it stands; no load after a Reset that did not hold
        (1, [("test_bitstream_upload", "skipped", NO_CARD), ("test_power_cycle", "failed", "no power cut")]),
        # another test failed: the day fails as it stands
        (1, [("test_bitstream_upload", "skipped", NO_CARD), ("test_power_cycle", "passed", ""),
             ("test_direct_ssh", "failed", "boom")]),
        # skipped for another reason than no card (a CLE-101): not a board a visitor used; purpose not met
        (0, [("test_bitstream_upload", "skipped", "a CLE-101 (10ee:7021, subsystem 1e24:021d)"),
             ("test_power_cycle", "passed", "")]),
    ],
)
def test_the_load_is_run_again_only_after_a_passed_reset_with_no_card_and_nothing_failed(tmp_path, rc, cases):
    run, calls = in_turn(tmp_path, [(rc, cases)])
    assert decide([OLIVE], run=run)[0] == 1
    assert calls == [(OLIVE, daily_full.SUITE)]


def test_the_reason_read_is_the_one_the_load_check_gives():
    from e2e import acorn

    assert acorn.identify("")[1].startswith(daily_full.NO_CARD)
    assert daily_full.NO_CARD in NO_CARD



# -- someone using the board: not disrupted (issue 145) ---------------------------------------------------------------

IN_USE = inuse.Verdict(inuse.IN_USE, ("tmux client, 40 s ago",), "2026-12-29 12:00:01 UTC")
UNKNOWN = inuse.Verdict(
    inuse.UNKNOWN, ("an ssh terminal whose idle time could not be read",), "2026-12-29 12:00:02 UTC"
)


def verdicts(by_label):
    """A fake check_in_use: each label's verdicts in turn (one per check), the last one repeated; records the labels
    checked."""
    asked = []

    def check(label):
        asked.append(label)
        given = by_label[label]
        if not isinstance(given, list):
            return given
        return given.pop(0) if len(given) > 1 else given[0]

    return check, asked


def test_a_board_in_use_is_not_run_and_the_next_idle_one_decides(tmp_path):
    check, asked = verdicts({OLIVE: IN_USE, WILLOW: UNKNOWN, LINDEN: IDLE})
    run, calls = in_turn(tmp_path, [(0, ALL_PASS)])
    rc, out, lines = decide([OLIVE, WILLOW, LINDEN, SYCAMORE], run=run, in_use=check)
    assert (rc, out) == (0, {"tested": "true", "board": LINDEN})
    assert calls == [(LINDEN, daily_full.SUITE)] and asked == [OLIVE, WILLOW, LINDEN]
    assert f"{OLIVE}: in use? in use (checked 2026-12-29 12:00:01 UTC): tmux client, 40 s ago" in lines
    assert (
        f"{WILLOW}: in use? unknown, so treated as in use (checked 2026-12-29 12:00:02 UTC): an ssh terminal "
        "whose idle time could not be read"
    ) in lines
    assert f"{OLIVE}: not disrupted: someone may be using it" in lines


def test_every_board_in_use_is_not_tested_and_not_a_failure(tmp_path):
    check, _ = verdicts(dict.fromkeys([OLIVE, WILLOW, LINDEN, SYCAMORE], IN_USE))
    run, calls = in_turn(tmp_path, [])
    rc, out, lines = decide([OLIVE, WILLOW, LINDEN, SYCAMORE], run=run, in_use=check)
    assert (rc, out, calls) == (0, {"tested": "false"}, [])
    assert lines[-1] == f"{daily_full.EVERY_BOARD_IN_USE}: nothing was disrupted"


def test_an_idle_board_with_its_card_off_the_bus_is_checked_again_before_the_load_after_the_reset(tmp_path):
    check, asked = verdicts({OLIVE: [IDLE, IDLE]})
    run, calls = in_turn(tmp_path, [(0, CARD_ABSENT), (0, [("test_bitstream_upload", "passed", "")])])
    rc, out, lines = decide([OLIVE], run=run, in_use=check)
    assert (rc, out, asked) == (0, {"tested": "true", "board": OLIVE}, [OLIVE, OLIVE])
    assert calls == [(OLIVE, daily_full.SUITE), (OLIVE, daily_full.UPLOAD_TEST)]


SSH_TERMINAL = inuse.Verdict(inuse.IN_USE, ("ssh terminal, 0 s ago",), "2026-12-29 12:00:03 UTC")


def test_after_the_reset_the_load_runs_at_the_first_check_that_reads_idle(tmp_path):
    """Run 52441363421's case: just after the Reset the board read "ssh terminal, 0 s ago"; then it reads idle."""
    clock = Clock()
    check, asked = verdicts({OLIVE: [IDLE, SSH_TERMINAL, SSH_TERMINAL, SSH_TERMINAL, IDLE]})
    run, calls = in_turn(tmp_path, [(0, CARD_ABSENT), (0, [("test_bitstream_upload", "passed", "")])])
    rc, out, lines = decide([OLIVE], run=run, in_use=check, clock=clock)
    assert (rc, out) == (0, {"tested": "true", "board": OLIVE})
    assert calls == [(OLIVE, daily_full.SUITE), (OLIVE, daily_full.UPLOAD_TEST)]
    assert len(asked) == 5 and clock.waits == [daily_full.RECHECK_EVERY_S] * 3
    checks = [line for line in lines if "in use before the load after the Reset?" in line]
    assert [c.split("? ")[1].split(")")[0] for c in checks] == ["(check 1", "(check 2", "(check 3", "(check 4"]
    assert "ssh terminal, 0 s ago" in checks[0] and checks[3].endswith("idle (checked 2026-12-29 12:00:00 UTC)")


def test_after_the_bound_the_day_is_not_tested_with_the_last_deciding_kind(tmp_path):
    clock = Clock()
    check, asked = verdicts({OLIVE: [IDLE, SSH_TERMINAL]})
    run, calls = in_turn(tmp_path, [(0, CARD_ABSENT)])
    rc, out, lines = decide([OLIVE, WILLOW], run=run, in_use=check, clock=clock)
    assert (rc, out, calls) == (0, {"tested": "false", "board": OLIVE}, [(OLIVE, daily_full.SUITE)])
    every, bound = daily_full.RECHECK_EVERY_S, daily_full.RECHECK_FOR_S
    assert clock.waits == [every] * (bound // every) and len(asked) == 1 + bound // every + 1
    assert lines[-1].endswith(f"as the board still read in use after {bound // every + 1} checks over {bound} s "
                              "(last: ssh terminal, 0 s ago)")


def test_the_bound_is_a_time_not_a_count_when_each_check_takes_time(tmp_path):
    """Real checks take seconds: with 10 s each, every check still starts within RECHECK_FOR_S of the first, and the
    summary's count and span are the true ones (a bound by count would run 13 checks, about 520 s)."""
    clock = Clock()
    starts = []

    def check(label):
        starts.append(clock.t)
        verdict = IDLE if len(starts) == 1 else SSH_TERMINAL
        clock.t += 10
        return verdict

    run, calls = in_turn(tmp_path, [(0, CARD_ABSENT)])
    rc, out, lines = decide([OLIVE], run=run, in_use=check, clock=clock)
    rechecks = starts[1:]
    assert all(t - rechecks[0] <= daily_full.RECHECK_FOR_S for t in rechecks)
    assert len(rechecks) == 10 and rechecks[-1] - rechecks[0] == 360
    assert lines[-1].endswith("still read in use after 10 checks over 370 s (last: ssh terminal, 0 s ago)")


def test_the_summary_says_when_the_help_window_was_left_out_after_the_reset(tmp_path):
    """The first real evidence that the tool leaves the pane out on a Pi's tmux: the line beside the idle verdict."""
    left_out = inuse.Verdict(inuse.IDLE, (), "2026-12-29 12:00:04 UTC",
                             ("left out of ssh terminals: setup-pi's help window, 1 pane",))
    check, asked = verdicts({OLIVE: [IDLE, left_out]})
    run, calls = in_turn(tmp_path, [(0, CARD_ABSENT), (0, [("test_bitstream_upload", "passed", "")])])
    rc, out, lines = decide([OLIVE], run=run, in_use=check, clock=Clock())
    assert (rc, out) == (0, {"tested": "true", "board": OLIVE}) and len(asked) == 2
    assert f"{OLIVE}: in use before the load after the Reset? (check 1) idle (checked 2026-12-29 12:00:04 UTC) " \
           "[left out of ssh terminals: setup-pi's help window, 1 pane]" in lines


def test_each_recheck_is_printed_as_it_happens(tmp_path, capsys):
    check, _ = verdicts({OLIVE: [IDLE, SSH_TERMINAL, IDLE]})
    run, _ = in_turn(tmp_path, [(0, CARD_ABSENT), (0, [("test_bitstream_upload", "passed", "")])])
    decide([OLIVE], run=run, in_use=check)
    printed = capsys.readouterr().out
    assert f"[daily] {OLIVE}: in use before the load after the Reset? (check 1)" in printed
    assert f"[daily] {OLIVE}: in use before the load after the Reset? (check 2)" in printed


@pytest.mark.parametrize("kind", [IN_USE, UNKNOWN, SSH_TERMINAL])
def test_every_kind_of_in_use_is_treated_the_same_after_the_reset(tmp_path, kind):
    """No line is taken for ours: a tmux client, an unknown and an ssh terminal all hold the load the same way."""
    clock = Clock()
    check, asked = verdicts({OLIVE: [IDLE, kind]})
    run, calls = in_turn(tmp_path, [(0, CARD_ABSENT)])
    rc, out, lines = decide([OLIVE], run=run, in_use=check, clock=clock)
    assert (rc, out, calls) == (0, {"tested": "false", "board": OLIVE}, [(OLIVE, daily_full.SUITE)])
    assert len(clock.waits) == daily_full.RECHECK_FOR_S // daily_full.RECHECK_EVERY_S
    assert lines[-1].endswith(f"(last: {'; '.join(kind.why)})")


def test_someone_back_on_the_board_after_the_reset_stops_the_load_and_the_day_is_not_tested(tmp_path):
    check, _ = verdicts({OLIVE: [IDLE, IN_USE]})
    run, calls = in_turn(tmp_path, [(0, CARD_ABSENT)])
    rc, out, lines = decide([OLIVE, WILLOW], run=run, in_use=check)
    assert (rc, out, calls) == (0, {"tested": "false", "board": OLIVE}, [(OLIVE, daily_full.SUITE)])
    assert lines[-1].endswith("(last: tmux client, 40 s ago)")


def test_a_board_the_registry_cannot_place_fails_the_day_as_before(tmp_path):
    def check(label):
        raise daily_full.board_names.BoardNameError("--boards 'acorn-olive ...' matches no machine")

    rc, out, lines = decide([OLIVE, WILLOW], run=in_turn(tmp_path, [])[0], in_use=check)
    assert (rc, out) == (1, {"tested": "true", "board": OLIVE})
    assert "this board decides, as a failure" in lines[-1]


def test_a_check_that_raises_is_unknown_and_the_next_board_is_tried(tmp_path):
    def check(label):
        if label == OLIVE:
            raise ValueError("registry text was not JSON")
        return IDLE

    run, calls = in_turn(tmp_path, [(0, ALL_PASS)])
    rc, out, lines = decide([OLIVE, WILLOW], run=run, in_use=check)
    assert (rc, out, calls) == (0, {"tested": "true", "board": WILLOW}, [(WILLOW, daily_full.SUITE)])
    assert any(line.startswith(f"{OLIVE}: in use? unknown") and "(ValueError)" in line for line in lines)


def test_a_board_not_placed_again_after_the_reset_keeps_the_lines_and_is_not_tested(tmp_path):
    asked = []

    def check(label):
        asked.append(label)
        if len(asked) == 2:
            raise daily_full.board_names.BoardNameError("matches only a machine the registry marks missing")
        return IDLE

    run, calls = in_turn(tmp_path, [(0, CARD_ABSENT)])
    rc, out, lines = decide([OLIVE], run=run, in_use=check)
    assert (rc, out) == (0, {"tested": "false", "board": OLIVE})
    assert any(daily_full.RESET_FIRST in line for line in lines)
    assert "could not be placed again" in lines[-1]


def test_a_check_that_raises_after_the_reset_is_unknown_and_no_load_is_made(tmp_path):
    asked = []

    def check(label):
        asked.append(label)
        if len(asked) >= 2:
            raise OSError("ssh: connection reset")
        return IDLE

    run, calls = in_turn(tmp_path, [(0, CARD_ABSENT)])
    rc, out, lines = decide([OLIVE], run=run, in_use=check)
    assert (rc, out, calls) == (0, {"tested": "false", "board": OLIVE}, [(OLIVE, daily_full.SUITE)])
    assert lines[-1].endswith("(last: the in-use check failed (OSError))")


def test_the_presses_a_run_noted_are_in_the_summary(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def run(label, out, tests=daily_full.SUITE):
        out.mkdir(parents=True, exist_ok=True)
        (out / daily_full.PRESSES).write_text("acorn-olive: Reset pressed at 2026-12-29 12:03:44 UTC\n")
        return 0, junit(tmp_path, "presses", ALL_PASS)

    rc, _, lines = decide([OLIVE], run=run)
    assert rc == 0
    assert f"{OLIVE}: pressed: acorn-olive: Reset pressed at 2026-12-29 12:03:44 UTC" in lines


def test_check_in_use_reads_the_registry_and_runs_the_check_on_the_hostname_there(monkeypatch):
    registry = (
        '{"machines": [{"hostname": "pi-test", "label": "Pi 5 1 GB c36b093f773d46b8", "serial": "c36b093f773d46b8",'
        ' "boards": [{"label": "acorn-olive 0x0054e48664b04854"}]}]}'
    )
    asked = []
    monkeypatch.setattr(daily_full, "http_get", lambda url: asked.append(url) or registry)
    monkeypatch.setattr(daily_full.inuse, "check", lambda site, hostname, fetch: asked.append(hostname) or IDLE)
    assert daily_full.check_in_use(OLIVE) is IDLE
    assert asked == ["https://welland.fpgas.online/fleet/registry.json", "pi-test"]


def test_check_in_use_says_unknown_when_the_registry_cannot_be_read(monkeypatch):
    def fail(url):
        raise OSError("no route")

    monkeypatch.setattr(daily_full, "http_get", fail)
    verdict = daily_full.check_in_use(OLIVE)
    assert verdict.state == daily_full.inuse.UNKNOWN and "registry could not be read (OSError)" in verdict.why[0]


# -- the workflow -----------------------------------------------------------------------------------------------------


def test_the_workflow_runs_daily_at_the_quiet_hour_with_the_shared_welland_lock():
    text = WORKFLOW.read_text()
    assert 'cron: "17 18 * * *"' in text
    assert "group: e2e-welland" in text and "cancel-in-progress: false" in text
    assert "python -m e2e.daily_full" in text and "python3 -m e2e.deploy_hold" in text
    assert f'name: "{NOT_TESTED_STEP}"' in text
    assert f'name: "{run_alarm.DAILY_JOB}"' in text
    assert f'name: "{run_alarm.DAILY_UNREADABLE_JOB}"' in text
    assert not re.search(r"^\s*(- )?run:.*\$\{\{", text, re.MULTILINE)


def test_e2e_yml_is_not_touched_by_it():
    assert "daily" not in (ROOT / ".github" / "workflows" / "e2e.yml").read_text()


# -- the alarms -------------------------------------------------------------------------------------------------------

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
OLD = datetime(2026, 12, 20, tzinfo=UTC)


def run(rid, created, jobs, conclusion="success"):
    return {"id": rid, "created_at": created, "html_url": f"https://x/{rid}", "status": "completed",
            "conclusion": conclusion, "jobs": jobs}


def daily(conclusion, *steps):
    return {"name": run_alarm.DAILY_JOB, "conclusion": conclusion,
            "steps": [{"name": n, "conclusion": c} for n, c in steps]}


def jobs_of(runs):
    return lambda rid: next(r["jobs"] for r in runs if r["id"] == rid)


NOT_TESTED = (NOT_TESTED_STEP, "success")


def test_a_failed_daily_run_fires_and_a_later_pass_clears_it():
    runs = [run(2, "2026-12-30T08:00:00Z", [daily("failure")], "failure")]
    assert run_alarm.daily_failed_alarm(runs, jobs_of(runs)).firing is True
    runs.insert(0, run(3, "2026-12-30T10:00:00Z", [daily("success")]))
    assert run_alarm.daily_failed_alarm(runs, jobs_of(runs)).firing is False


def test_an_untested_day_says_nothing_about_failure():
    runs = [run(2, "2026-12-30T08:00:00Z", [daily("success", NOT_TESTED)])]
    assert run_alarm.daily_failed_alarm(runs, jobs_of(runs)).firing is None


def test_an_unreadable_hold_or_a_plan_failure_is_a_failure():
    unread = {"name": run_alarm.DAILY_UNREADABLE_JOB, "conclusion": "failure"}
    for jobs in ([unread], [{"name": "plan", "conclusion": "failure"}]):
        runs = [run(2, "2026-12-30T08:00:00Z", jobs, "failure")]
        assert run_alarm.daily_failed_alarm(runs, jobs_of(runs)).firing is True


@pytest.mark.parametrize(
    ("runs", "firing"),
    [
        ([], True),  # GitHub started none (#87): loud
        ([run(2, "2026-12-30T08:00:00Z", [daily("success", NOT_TESTED)])], True),
        ([run(2, "2026-12-30T08:00:00Z", [{"name": "When a deploy holds welland: not tested",
                                           "conclusion": "success"}])], True),
        ([run(2, "2026-12-27T08:00:00Z", [daily("success")])], True),  # tested, but 76 hours ago
        ([run(2, "2026-12-29T18:17:00Z", [daily("failure")], "failure")], False),  # a failure is tested
        ([run(2, "2026-12-30T08:00:00Z", [daily("success")])], False),
    ],
)
def test_not_tested_for_48_hours_is_loud_however_it_came_about(runs, firing):
    assert run_alarm.daily_untested_alarm(runs, jobs_of(runs), NOW, OLD).firing is firing


def test_a_run_under_way_holds_the_untested_alarm_and_old_runs_are_not_read():
    going = run(3, "2026-12-30T11:00:00Z", [])
    going["status"] = "in_progress"
    old = run(1, "2026-12-20T08:00:00Z", [daily("success")])
    read = []

    def jobs(rid):
        read.append(rid)
        return next(r["jobs"] for r in (going, old) if r["id"] == rid)

    assert run_alarm.daily_untested_alarm([going, old], jobs, NOW, OLD).firing is None
    assert 1 not in read


def test_a_fault_reading_the_daily_workflow_leaves_e2e_alarms_written_and_fails_loud(monkeypatch):
    calls = []

    class FakeGitHub:
        def __init__(self, repo):
            pass

        def runs(self, event=None, per_page=40, workflow="e2e.yml"):
            if workflow != "e2e.yml":
                raise SystemExit("gh api .../daily-full.yml/runs failed (1): HTTP 404")
            return []

        def jobs(self, run_id):
            return []

        def issues(self):
            return []  # no issues: every alarm's issue is None

        def texts(self, issue):
            return []

        def apply(self, title, issue, steps):
            calls.append(title)
            return "done"

    monkeypatch.setattr(run_alarm, "GitHub", FakeGitHub)
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert run_alarm.main([]) == 1
    assert run_alarm.STALE_TITLE in calls  # e2e.yml's alarms were kept before the fault


def test_a_new_workflow_does_not_fire_before_its_first_48_hours():
    young = datetime(2026, 12, 29, tzinfo=UTC)
    assert run_alarm.daily_untested_alarm([], jobs_of([]), NOW, young).firing is None
    assert run_alarm.daily_untested_alarm([], jobs_of([]), NOW, None).firing is None


def test_the_daily_run_uploads_in_full_and_keeps_it_three_days():
    """Issue 104: as e2e.yml's full upload; a full run is never cut to screenshots (issue 40)."""
    import re
    from pathlib import Path

    text = (Path(__file__).parents[2] / ".github/workflows/daily-full.yml").read_text()
    upload = re.search(r"- name: Upload artefacts\n((?:\s{8,}[^\n]*\n)+)", text).group(1)
    assert re.search(r"^\s+if: failure\(\) \|\| cancelled\(\)$", upload, re.MULTILINE)
    assert "path: test-results/\n" in upload
    assert re.search(r"retention-days: (\d+)", upload).group(1) == "3"
    assert "fingerprint" not in text.replace("fingerprinted", "")
