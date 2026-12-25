"""The schedule tests only when no scheduled run tested in the last 4 h 30 min (#16, #87)."""

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from e2e import run_alarm, schedule_due
from e2e.schedule_due import MIN_GAP, decide, last_tested_start, slot_of

UTC = timezone.utc
WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/e2e.yml"


def test_the_slot_is_the_six_hourly_one():
    assert slot_of(datetime(2026, 10, 7, 13, 7, tzinfo=UTC)) == datetime(2026, 10, 7, 12, 0, tzinfo=UTC)
    # early by GitHub's clock drift: still the 06:00 slot (issue #16's table)
    assert slot_of(datetime(2026, 10, 7, 5, 35, tzinfo=UTC)) == datetime(2026, 10, 7, 6, 0, tzinfo=UTC)
    assert slot_of(datetime(2026, 10, 7, 18, 0, tzinfo=UTC)) == datetime(2026, 10, 7, 18, 0, tzinfo=UTC)


def test_a_run_is_due_when_nothing_tested_before():
    assert decide(datetime(2026, 10, 7, 12, tzinfo=UTC), None)[0] is True


def test_the_window_is_four_hours_thirty():
    assert MIN_GAP == timedelta(hours=4, minutes=30)


def test_a_run_4_h_29_after_the_last_test_is_turned_away_and_4_h_31_tests():
    """The coordinator's edges for issue 87."""
    now = datetime(2026, 12, 25, 12, tzinfo=UTC)
    assert decide(now, now - timedelta(hours=4, minutes=29))[0] is False
    assert decide(now, now - timedelta(hours=4, minutes=31))[0] is True


def test_a_run_skips_within_the_window_of_the_last_tested_run():
    now = datetime(2026, 10, 7, 12, tzinfo=UTC)
    assert decide(now, now - timedelta(hours=2))[0] is False
    assert decide(now, now - MIN_GAP + timedelta(minutes=1))[0] is False


def test_a_run_tests_from_the_window_on():
    now = datetime(2026, 10, 7, 12, tzinfo=UTC)
    assert decide(now, now - MIN_GAP)[0] is True
    # the 19-hour gap of issue #16 is caught at the next two-hourly start
    assert decide(now, now - timedelta(hours=19))[0] is True


def test_the_workflow_has_four_slots_an_hour_and_gates_the_tests_on_the_plan():
    text = WORKFLOW.read_text()
    assert '- cron: "7,22,37,52 * * * *"' in text
    assert '"0 */2 * * *"' not in text and '"0 */6 * * *"' not in text
    # schedule_due decides first; the deploy hold (#66) passes its answer on, or makes the run not due
    assert "DUE: ${{ steps.due.outputs.due }}" in text and "due: ${{ steps.hold.outputs.due }}" in text
    assert "run: python3 -m e2e.schedule_due >> \"$GITHUB_OUTPUT\"" in text
    # every job that tests is gated on the plan's answer
    assert text.count("needs.plan.outputs.due == 'true'") == 3
    assert "    needs: plan\n    if: ${{ needs.plan.outputs.due == 'true' }}" in text


def test_last_tested_start_skips_runs_that_did_not_test(monkeypatch):
    runs = {"workflow_runs": [
        {"id": 5, "run_started_at": "2026-10-07T12:00:00Z", "created_at": "2026-10-07T12:00:00Z"},  # this run
        {"id": 4, "run_started_at": "2026-10-07T10:00:00Z", "created_at": "2026-10-07T10:00:00Z"},  # skipped
        {"id": 3, "run_started_at": "2026-10-07T08:00:00Z", "created_at": "2026-10-07T08:00:00Z"},  # cancelled
        {"id": 2, "run_started_at": "2026-10-07T06:01:00Z", "created_at": "2026-10-07T06:01:00Z"},  # tested
    ]}
    jobs = {4: "skipped", 3: "cancelled", 2: "failure"}

    def fake_gh(path):
        if path.endswith("/runs/5"):
            return {"workflow_id": 77}
        if "/workflows/77/runs" in path:
            return runs
        run_id = int(path.split("/runs/")[1].split("/")[0])
        return {"jobs": [{"name": "plan", "conclusion": "success"}, {"name": "unit", "conclusion": jobs[run_id]}]}

    monkeypatch.setattr(schedule_due, "_gh", fake_gh)
    assert last_tested_start("o/r", 5) == datetime(2026, 10, 7, 6, 1, tzinfo=UTC)


def test_a_run_under_way_counts_as_testing(monkeypatch):
    def fake_gh(path):
        if path.endswith("/runs/9"):
            return {"workflow_id": 1}
        if "/workflows/1/runs" in path:
            return {"workflow_runs": [{"id": 8, "run_started_at": "2026-10-07T11:00:00Z", "created_at": "x"}]}
        return {"jobs": [{"name": "unit", "conclusion": None}]}

    monkeypatch.setattr(schedule_due, "_gh", fake_gh)
    assert last_tested_start("o/r", 9) == datetime(2026, 10, 7, 11, 0, tzinfo=UTC)


def _workflow_job(name):
    text = WORKFLOW.read_text()
    match = re.search(rf"^  {name}:\n(.*?)(?=^  [a-z][\w-]*:\n|\Z)", text, re.MULTILINE | re.DOTALL)
    assert match, name
    return match.group(1)


def test_the_plan_job_says_why_on_one_line(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    schedule_due.main()
    lines = capsys.readouterr().out.splitlines()
    assert "reason=workflow_dispatch run: always tests" in lines
    assert [line.split("=")[0] for line in lines] == ["due", "slot", "reason"]


def test_a_run_that_is_not_due_says_so_in_a_job_of_its_own_and_cancels_nothing():
    text = WORKFLOW.read_text()
    plan = _workflow_job("plan")
    assert "REASON: ${{ steps.due.outputs.reason }}" in plan and "reason: ${{ steps.hold.outputs.reason }}" in plan
    assert re.search(r"permissions:\n\s+actions: read\n\s+contents: read\n", plan)
    assert "actions: write" not in text and "gh run cancel" not in text
    job = _workflow_job("not-due")
    assert "    needs: plan\n" in job
    assert "    if: ${{ needs.plan.outputs.due == 'false' }}\n" in job
    assert '    name: "When not due: nothing tested"\n' in job  # no expression: listed, skipped, in every tested run
    assert '      - name: "Not due: ${{ needs.plan.outputs.reason }}"\n' in job
    assert "    permissions: {}\n" in job
    assert "REASON: ${{ needs.plan.outputs.reason }}" in job and '>> "$GITHUB_STEP_SUMMARY"' in job
    assert run_alarm.NOT_DUE_JOB == "When not due: nothing tested"


def test_a_scheduled_runs_name_says_it_tests_only_when_due():
    line = next(x for x in WORKFLOW.read_text().splitlines() if x.startswith("run-name:"))
    assert "github.event_name == 'schedule'" in line and "tests only when due" in line
    assert "When not due: nothing tested" in line
    # Quoted: unquoted, its ": " is a YAML mapping and the whole workflow stops loading,
    # which no pull-request check would show (e2e.yml runs only on schedule and dispatch).
    value = line[len("run-name: "):]
    assert value.startswith('"${{') and value.endswith('}}"') and value.count('"') == 2


def test_one_scheduled_run_at_a_time_and_dispatches_never_wait_on_it():
    """Two slots that start together cannot both test (#87): the second waits, then sees the first as tested."""
    text = WORKFLOW.read_text()
    block = text[text.index("\nconcurrency:\n"):text.index("\njobs:\n")]
    group = "group: ${{ github.event_name == 'schedule' && 'e2e-schedule' || format('e2e-run-{0}', github.run_id) }}"
    assert group in block
    assert "cancel-in-progress: false" in block


def test_the_scheduled_runs_are_read_by_time_not_by_count(monkeypatch):
    """With four slots an hour, the newest 20 runs may all be runs that did not test (#87)."""
    now = datetime(2026, 12, 25, 12, tzinfo=UTC)
    asked = []

    def fake_gh(path):
        asked.append(path)
        if path.endswith("/runs/9"):
            return {"workflow_id": 1}
        if "/workflows/1/runs" in path:
            return {"total_count": 1, "workflow_runs": [
                {"id": 8, "run_started_at": "2026-12-25T08:00:00Z", "created_at": "2026-12-25T08:00:00Z"}]}
        return {"jobs": [{"name": "unit", "conclusion": "success"}]}

    monkeypatch.setattr(schedule_due, "_gh", fake_gh)
    assert last_tested_start("o/r", 9, now) == datetime(2026, 12, 25, 8, tzinfo=UTC)
    listing = next(p for p in asked if "/workflows/1/runs" in p)
    assert "event=schedule" in listing and "created=%3E%3D2026-12-25T06:30:00Z" in listing and "per_page=100" in listing


def test_more_runs_than_one_page_stops_the_run(monkeypatch):
    def fake_gh(path):
        if path.endswith("/runs/9"):
            return {"workflow_id": 1}
        return {"total_count": 101, "workflow_runs": [
            {"id": i, "run_started_at": "2026-12-25T11:00:00Z", "created_at": "x"} for i in range(100)]}

    monkeypatch.setattr(schedule_due, "_gh", fake_gh)
    with pytest.raises(SystemExit, match="more than one page"):
        last_tested_start("o/r", 9, datetime(2026, 12, 25, 12, tzinfo=UTC))


def test_a_window_with_no_tested_run_is_due_and_says_how_far_it_looked():
    due, reason = decide(datetime(2026, 12, 25, 12, tzinfo=UTC), None)
    assert due and reason == "no scheduled run that tested started in the last 5:30:00"


def test_the_alarm_reads_a_full_page_of_runs():
    """Four slots an hour fill 40 runs in 10 hours; the alarm must still find each site's newest test (#87)."""
    assert run_alarm.RUNS_TO_READ == 100
