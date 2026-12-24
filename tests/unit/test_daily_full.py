"""The daily full run (issue 96): its board list, how it picks the first idle board, its workflow and its alarms."""

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from e2e import daily_full, run_alarm
from e2e.daily_full import NOT_TESTED_STEP, decide, disruptive_results, load_boards, passed_over

ROOT = Path(__file__).parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "daily-full.yml"

# -- the list ---------------------------------------------------------------------------------------------------------


def test_the_list_is_the_coordinators_two_acorns_in_order():
    assert load_boards() == ["acorn-olive 0x0054e48664b04854", "acorn-willow 0x0054b48664b04854"]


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
OLIVE, WILLOW = load_boards()


def test_the_first_idle_board_decides_and_the_second_is_not_touched(tmp_path):
    run, tried = runner(tmp_path, {OLIVE: (0, ALL_PASS)})
    rc, out, _ = decide([OLIVE, WILLOW], run=run)
    assert (rc, out, tried) == (0, {"tested": "true", "board": OLIVE}, [OLIVE])


def test_a_busy_first_board_is_passed_over_and_the_second_decides(tmp_path):
    failed = [("test_bitstream_upload", "failed", "boom"), ("test_power_cycle", "passed", "")]
    run, tried = runner(tmp_path, {OLIVE: (0, ALL_BUSY), WILLOW: (1, failed)})
    rc, out, lines = decide([OLIVE, WILLOW], run=run)
    assert (rc, out["board"], tried) == (1, WILLOW, [OLIVE, WILLOW])
    assert "a visitor was on its terminal" in lines[0]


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

        def issue(self, title):
            return None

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
