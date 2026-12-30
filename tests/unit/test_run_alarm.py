"""The alarm issues: one per site, one for a schedule that stopped (#33)."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from e2e import run_alarm
from e2e.run_alarm import (
    MARK,
    STALE_AFTER,
    STALE_TITLE,
    Alarm,
    last_key,
    plan,
    site_alarm,
    site_result,
    site_title,
    stale_alarm,
    untested_alarm,
)
from e2e.site import SITES

UTC = timezone.utc
ROOT = Path(__file__).resolve().parents[2]
FIXTURE = json.loads((ROOT / "fixtures/actions/e2e-runs-2026-12-17.json").read_text())


def _runs(runs):
    """Runs and a jobs_of() over them, as the module reads them from the API."""
    by_id = {r["id"]: r["jobs"] for r in runs}
    return runs, lambda run_id: by_id[run_id]


def _run(run_id, jobs, *, status="completed", event="schedule", created="2026-12-16T00:00:00Z"):
    return {
        "id": run_id,
        "event": event,
        "status": status,
        "created_at": created,
        "html_url": f"https://github.com/x/y/actions/runs/{run_id}",
        "jobs": [{"name": n, "conclusion": c} for n, c in jobs],
    }


# --- per-site results, from the runs of 16 Dec 2026 ---


def test_real_runs_welland_passed_ps1_failed():
    runs, jobs_of = _runs(FIXTURE["runs"])
    welland = site_result("welland", runs, jobs_of)
    ps1 = site_result("ps1", runs, jobs_of)
    assert welland.passed and welland.run_id == 49849452575
    assert not ps1.passed and ps1.run_id == 49849452575
    assert "shared (ps1)" in ps1.why and "failure" in ps1.why


def test_ps1_failing_does_not_keep_the_welland_issue_open():
    runs, jobs_of = _runs(FIXTURE["runs"])
    assert site_alarm("welland", site_result("welland", runs, jobs_of)).firing is False
    assert site_alarm("ps1", site_result("ps1", runs, jobs_of)).firing is True


def test_a_site_result_is_the_newest_run_that_tested_that_site():
    # Newest first: a welland-only dispatch that failed, then a run where ps1 passed.
    runs, jobs_of = _runs([
        _run(3, [("unit", "success"), ("shared (welland)", "failure")], event="workflow_dispatch"),
        _run(2, [("unit", "success"), ("shared (welland)", "success"), ("shared (ps1)", "success")]),
    ])
    assert site_result("welland", runs, jobs_of).run_id == 3
    assert site_result("ps1", runs, jobs_of).run_id == 2
    assert site_result("ps1", runs, jobs_of).passed


def test_skipped_cancelled_and_unfinished_runs_are_passed_over():
    runs, jobs_of = _runs([
        # still running: welland's job has finished, but the run has not
        _run(6, [("unit", "success"), ("shared (welland)", "success"), ("shared (ps1)", None)], status="in_progress"),
        _run(5, [("unit", None), ("shared (welland)", None)], status="queued"),
        _run(4, [("plan", "success"), ("unit", "skipped"), ("shared", "skipped")]),  # schedule_due said not due
        _run(3, [("unit", "success"), ("shared (welland)", "cancelled")]),
        _run(2, [("unit", "success"), ("shared (welland)", "failure")]),
    ])
    assert site_result("welland", runs, jobs_of).run_id == 2


@pytest.mark.parametrize(
    "jobs, conclusion",
    [
        ([("plan", "failure"), ("unit", "skipped"), ("shared", "skipped"), ("audit", "skipped")], "failure"),
        ([], "startup_failure"),  # e2e.yml did not parse: a run with no jobs
    ],
)
def test_a_run_that_broke_before_testing_fails_every_site(jobs, conclusion):
    broken = _run(2, jobs)
    broken["conclusion"] = conclusion
    good = _run(1, [("unit", "success"), ("shared (welland)", "success"), ("shared (ps1)", "success")])
    good["conclusion"] = "success"
    runs, jobs_of = _runs([broken, good])
    for site in SITES:
        result = site_result(site, runs, jobs_of)
        assert not result.passed and result.run_id == 2
        assert "before any test ran" in result.why


def test_a_one_site_run_does_not_fail_the_other_site():
    # a ps1-only dispatch that failed: the run's conclusion is failure, but welland was not in it
    ps1_only = _run(2, [("plan", "success"), ("unit", "success"), ("shared (ps1)", "failure")])
    ps1_only["conclusion"] = "failure"
    good = _run(1, [("unit", "success"), ("shared (welland)", "success")])
    good["conclusion"] = "success"
    runs, jobs_of = _runs([ps1_only, good])
    assert site_result("welland", runs, jobs_of).run_id == 1


def test_failed_unit_tests_fail_every_site():
    runs, jobs_of = _runs([
        _run(2, [("plan", "success"), ("unit", "failure"), ("shared", "skipped")]),
        _run(1, [("unit", "success"), ("shared (welland)", "success"), ("shared (ps1)", "success")]),
    ])
    for site in SITES:
        result = site_result(site, runs, jobs_of)
        assert not result.passed and result.run_id == 2
        assert "unit tests" in result.why


def test_an_audit_counts_as_testing_the_site():
    runs, jobs_of = _runs([_run(1, [("unit", "success"), ("audit (welland)", "failure")], event="workflow_dispatch")])
    assert not site_result("welland", runs, jobs_of).passed


def test_no_run_that_tested_the_site_means_no_result():
    runs, jobs_of = _runs([_run(1, [("unit", "skipped")])])
    assert site_result("welland", runs, jobs_of) is None
    assert site_alarm("welland", None).firing is None


# --- titles and bodies ---


def test_titles_name_the_site_and_the_fault():
    assert site_title("welland") == "welland: the browser test failed"
    assert site_title("ps1") == "ps1: the browser test failed"
    assert STALE_TITLE == "no scheduled browser test has started for 24 hours"


def test_the_ps1_issue_says_it_has_its_own_operator():
    runs, jobs_of = _runs(FIXTURE["runs"])
    body = site_alarm("ps1", site_result("ps1", runs, jobs_of)).body
    assert "run by its own operator" in body and "we do not act on that site" in body
    assert "own operator" not in site_alarm("welland", site_result("welland", runs, jobs_of)).body


# --- the schedule ---


def test_an_ordinary_late_schedule_is_not_an_alarm_but_a_dead_one_is():
    # 16 Dec: scheduled runs at 05:33Z and 16:42Z, 11 hours apart, as most gaps are.
    newest = _run(49727454103, [], created="2026-12-16T05:33:49Z")
    assert stale_alarm(newest, datetime(2026, 12, 16, 16, 30, tzinfo=UTC)).firing is False
    # the 34.8-hour gap, the longest from 5 Nov to 16 Dec, fires
    assert stale_alarm(newest, newest_plus(newest, hours=34.8)).firing is True


def newest_plus(run, hours):
    return datetime.fromisoformat(run["created_at"].replace("Z", "+00:00")) + timedelta(hours=hours)


def test_stale_is_strictly_older_than_24_hours():
    newest = _run(1, [], created="2026-12-16T00:00:00Z")
    start = datetime(2026, 12, 16, tzinfo=UTC)
    assert stale_alarm(newest, start + STALE_AFTER).firing is False
    assert stale_alarm(newest, start + STALE_AFTER + timedelta(seconds=1)).firing is True


def test_no_scheduled_run_at_all_fires():
    assert stale_alarm(None, datetime(2026, 12, 16, tzinfo=UTC)).firing is True


# --- what is done to the issue ---

FIRING = Alarm("t", True, "7", "body", "clear")
QUIET = Alarm("t", False, "8", "body", "passed in run 8")
UNKNOWN = Alarm("t", None, "", "", "")
ISSUE = {"number": 40, "body": "x", "state": "open"}
CLOSED = {"number": 40, "body": "x", "state": "closed"}


def test_a_firing_alarm_opens_one_issue():
    assert plan(FIRING, None, None) == [("create", "body\n\n" + MARK.format(key="7"))]


def test_an_open_issue_gets_a_comment_only_when_the_evidence_changes():
    assert plan(FIRING, ISSUE, "7") == []
    steps = plan(FIRING, ISSUE, "6")
    assert [s for s, _ in steps] == ["comment"] and MARK.format(key="7") in steps[0][1]


def test_a_quiet_alarm_closes_the_open_issue_with_the_passing_run():
    steps = plan(QUIET, ISSUE, "7")
    assert [s for s, _ in steps] == ["comment", "close"]
    assert steps[0][1].startswith("passed in run 8")


def test_an_alarm_that_fires_again_reopens_its_issue():
    steps = plan(FIRING, CLOSED, "6")
    assert [s for s, _ in steps] == ["reopen", "comment"]
    assert MARK.format(key="7") in steps[1][1]


def test_nothing_is_done_when_quiet_without_an_open_issue_or_when_nothing_is_known():
    assert plan(QUIET, None, None) == []
    assert plan(QUIET, CLOSED, "7") == []
    assert plan(UNKNOWN, ISSUE, "7") == []
    assert plan(UNKNOWN, None, None) == []


def test_a_site_failing_for_the_same_reason_gets_one_comment_a_day():
    def alarm(run_id, created, jobs=(("shared (ps1)", "failure"),)):
        return site_alarm("ps1", site_result("ps1", *_runs([_run(run_id, list(jobs), created=created)])))

    morning, evening = alarm(1, "2026-12-16T05:33:49Z"), alarm(2, "2026-12-16T16:42:11Z")
    assert morning.key == evening.key
    assert plan(evening, ISSUE, morning.key) == []
    next_day = alarm(3, "2026-12-17T05:00:00Z")
    assert [s for s, _ in plan(next_day, ISSUE, evening.key)] == ["comment"]
    other_reason = alarm(4, "2026-12-16T20:00:00Z", jobs=[("unit", "failure")])
    assert [s for s, _ in plan(other_reason, ISSUE, evening.key)] == ["comment"]


def test_the_newest_mark_is_read_back():
    texts = ["opened\n" + MARK.format(key="5"), "no mark here", "still\n" + MARK.format(key="9") + "\n"]
    assert last_key(texts) == "9"
    assert last_key(["plain"]) is None


# --- the GitHub side, with gh faked ---


@pytest.fixture
def fake_gh(monkeypatch):
    calls = []
    issues = [
        {"number": 1, "title": "welland: the browser test failed", "state": "open", "body": MARK.format(key="1")},
        {"number": 20, "title": "welland: the browser test failed", "state": "closed", "body": ""},  # newer, closed
        {"number": 2, "title": "a pull request", "state": "open", "pull_request": {}},
        {"number": 3, "title": "Old: welland: the browser test failed (before #33)", "state": "open", "body": ""},
        {"number": 4, "title": "ps1: the browser test failed", "state": "closed", "body": ""},
        {"number": 9, "title": "ps1: the browser test failed", "state": "closed", "body": ""},
        {"number": 5, "title": "ps1: the browser test failed", "state": "closed", "body": ""},
    ]

    def gh(*args, payload=None):
        calls.append((args, payload))
        path = args[-1]
        if args[0] == "--paginate" and path.endswith("/comments?per_page=100"):
            return []
        if args[0] == "--paginate":
            return issues
        if args[:2] == ("-X", "POST") and path.endswith("/issues"):
            return {"number": 99}
        return None

    monkeypatch.setattr(run_alarm, "_gh", gh)
    return calls


def test_the_issue_is_found_by_exact_title_open_first_else_the_newest_closed(fake_gh):
    issues = run_alarm.GitHub("o/r").issues()
    assert run_alarm.find_issue(issues, "welland: the browser test failed")["number"] == 1
    assert run_alarm.find_issue(issues, "a pull request") is None
    assert run_alarm.find_issue(issues, "ps1: the browser test failed")["number"] == 9
    assert run_alarm.find_issue(issues, "the browser test failed") is None
    assert [a for a, _ in fake_gh] == [("--paginate", "repos/o/r/issues?state=all&per_page=100")]


def test_apply_creates_comments_and_closes(fake_gh):
    gh = run_alarm.GitHub("o/r")
    assert gh.apply("t", None, [("create", "b")]) == "opened #99"
    assert gh.apply("t", {"number": 1}, [("comment", "c"), ("close", "")]) == "commented on #1, closed #1"
    assert gh.apply("t", {"number": 1}, [("reopen", "")]) == "reopened #1"
    posted = [(a, p) for a, p in fake_gh if a[:1] == ("-X",)]
    assert posted[0] == (("-X", "POST", "repos/o/r/issues"), {"title": "t", "body": "b"})
    assert posted[1] == (("-X", "POST", "repos/o/r/issues/1/comments"), {"body": "c"})
    assert posted[2] == (("-X", "PATCH", "repos/o/r/issues/1"), {"state": "closed", "state_reason": "completed"})
    assert posted[3] == (("-X", "PATCH", "repos/o/r/issues/1"), {"state": "open"})


def test_two_open_issues_with_one_title_fail_loud(fake_gh, monkeypatch):
    twins = [{"number": n, "title": "t", "state": "open", "body": ""} for n in (1, 2)]
    with pytest.raises(SystemExit, match="2 open issues"):
        run_alarm.find_issue(twins, "t")


# --- the workflow ---


def test_the_alarm_workflow_runs_on_its_own_cron_with_the_permissions_it_needs():
    text = (ROOT / ".github/workflows/alarm.yml").read_text()
    assert '- cron: "41 * * * *"' in text
    assert "workflow_dispatch:" in text
    for permission in ("actions: read", "contents: read", "issues: write"):
        assert permission in text
    assert "python -m e2e.run_alarm" in text
    assert "group: alarm" in text


def _workflow_name(path: Path) -> str:
    names = [line.split(":", 1)[1].strip().strip('"') for line in path.read_text().splitlines()
             if line.startswith("name:")]
    assert len(names) == 1, f"{path.name} has {len(names)} top-level name: lines"
    return names[0]


def _workflow_run_names(text: str) -> list[str]:
    """The names listed under `workflow_run:` `workflows:` in a workflow file's text."""
    block = text.split("\n  workflow_run:\n", 1)[1].split("\n    types:", 1)[0]
    lines = block.split("    workflows:\n", 1)[1].splitlines()
    return [line.strip()[2:].strip('"') for line in lines if line.strip().startswith("- ")]


def test_the_alarm_starts_when_a_run_it_reads_completes_and_the_names_are_those_files_names():
    """workflow_run matches by a workflow's name:, not its file: a rename would unhook it silently (issue 87)."""
    text = (ROOT / ".github/workflows/alarm.yml").read_text()
    watched = [ROOT / ".github/workflows" / f for f in (run_alarm.WORKFLOW, run_alarm.DAILY_WORKFLOW)]
    assert all(p.exists() for p in watched)
    assert sorted(_workflow_run_names(text)) == sorted(_workflow_name(p) for p in watched)
    assert "types: [completed]" in text and "branches: [main]" in text
    # The hourly schedule stays, for runs that never start; one group, never cancelled, for every trigger.
    assert '- cron: "41 * * * *"' in text
    assert "group: alarm" in text and "cancel-in-progress: false" in text
    # docs-drift compares what changes apart from those runs: it keeps to the schedule and dispatches.
    drift = text.split("\n  docs-drift:\n", 1)[1]
    assert "\n    if: github.event_name != 'workflow_run'\n" in drift


def test_the_name_reader_reads_what_it_is_given():
    text = 'on:\n  workflow_run:\n    workflows:\n      - "a b"\n      - c\n    types: [completed]\n'
    assert _workflow_run_names(text) == ["a b", "c"]


def test_the_alarm_watches_the_sites_e2e_yml_tests():
    text = (ROOT / ".github/workflows/e2e.yml").read_text()
    for site in SITES:
        assert f'"{site}"' in text
    assert run_alarm.WORKFLOW == "e2e.yml"
    assert "shared:" in text and "audit:" in text and "  unit:" in text


# --- the whole run, with gh faked ---


def _fake_api(monkeypatch, writes, queries=None):
    queries = [] if queries is None else queries
    by_id = {r["id"]: r for r in FIXTURE["runs"]}
    newest_schedule = next(r for r in FIXTURE["runs"] if r["event"] == "schedule")

    def gh(*args, payload=None):
        path = args[-1]
        if args[0] == "-X":
            writes.append((args, payload))
            return {"number": 50} if path.endswith("/issues") else None
        if "/actions/workflows/e2e.yml/runs" in path:
            queries.append(path)
            return {"workflow_runs": [newest_schedule] if "event=schedule" in path else FIXTURE["runs"]}
        if "/actions/workflows/daily-full.yml/runs" in path:
            queries.append(path)
            return {"workflow_runs": []}  # the daily alarms have their own tests (test_daily_full.py)
        if path.endswith("/actions/workflows/daily-full.yml"):
            return {"created_at": "2026-12-16T00:00:00Z"}  # younger than 48 hours: its untested alarm is quiet
        if "/jobs" in path:
            return {"jobs": by_id[int(path.split("/runs/")[1].split("/")[0])]["jobs"]}
        if path.endswith("/comments?per_page=100"):
            return []
        queries.append(path)
        return []  # no open issues

    monkeypatch.setattr(run_alarm, "_gh", gh)
    # Two hours after the fixture's newest scheduled run (16 Dec 16:42Z): the schedule is fresh.
    monkeypatch.setattr(run_alarm, "_now", lambda: datetime(2026, 12, 16, 18, 42, tzinfo=UTC))
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)


def test_a_dry_run_writes_nothing(monkeypatch, capsys):
    writes = []
    _fake_api(monkeypatch, writes)
    assert run_alarm.main(["--dry-run"]) == 0
    assert writes == []
    assert "ps1: the browser test failed: FIRING; would: create (issue none)" in capsys.readouterr().out


def test_the_issue_list_is_read_once_a_run_for_all_seven_alarms(monkeypatch, capsys):
    """Issue 150: it was read once for each alarm, 14 of the run's 24 requests."""
    writes, queries = [], []
    _fake_api(monkeypatch, writes, queries)
    run_alarm.main(["--dry-run"])
    report = [line for line in capsys.readouterr().out.splitlines() if line.startswith("- ")]
    assert len(report) == 7 and queries.count("repos/o/r/issues?state=all&per_page=100") == 1


def test_the_titles_a_run_keeps_are_alarm_titles_and_all_differ(monkeypatch, capsys):
    """Taken from main()'s own report: the one issue list a run reads is right only while no two titles match."""
    _fake_api(monkeypatch, [])
    run_alarm.main(["--dry-run"])
    kept = [line[2:].rsplit(": ", 2)[0] for line in capsys.readouterr().out.splitlines() if line.startswith("- ")]
    assert kept == run_alarm.alarm_titles() and len(set(kept)) == len(kept) == 7


def test_two_alarms_with_one_title_stop_the_run_before_any_read_or_write(monkeypatch):
    calls = []
    monkeypatch.setattr(run_alarm, "_gh", lambda *a, payload=None: calls.append(a))
    monkeypatch.setattr(run_alarm, "untested_title", run_alarm.site_title)
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    with pytest.raises(SystemExit, match="alarms share a title.*welland: the browser test failed"):
        run_alarm.main(["--dry-run"])
    assert calls == []


def test_an_e2e_alarm_built_with_another_alarms_title_stops_the_run_before_any_write(monkeypatch):
    """alarm_titles() is only a promise: the alarms actually built are checked too, before the first write."""
    writes = []
    _fake_api(monkeypatch, writes)
    monkeypatch.setattr(run_alarm, "stale_alarm", lambda newest, now: run_alarm.Alarm(
        run_alarm.site_title("ps1"), True, "k", "body", ""))
    with pytest.raises(SystemExit, match="alarms share a title.*ps1: the browser test failed"):
        run_alarm.main([])
    assert writes == []


def test_a_daily_alarm_built_with_another_alarms_title_writes_no_daily_alarm_and_fails_loud(monkeypatch, capsys):
    writes = []
    _fake_api(monkeypatch, writes)
    monkeypatch.setattr(run_alarm, "daily_failed_alarm", lambda runs, jobs_of: run_alarm.Alarm(
        STALE_TITLE, True, "k", "body", ""))
    assert run_alarm.main([]) == 1
    out = capsys.readouterr().out
    assert "the daily full run's alarms could not be kept: alarms share a title" in out
    assert [p["title"] for _, p in writes] == ["ps1: the browser test failed"]  # e2e.yml's alarms only, as issue 96


def test_an_alarm_whose_title_is_not_in_alarm_titles_is_refused():
    alarm = run_alarm.Alarm("an alarm nobody listed", True, "k", "body", "")
    with pytest.raises(SystemExit, match="not in alarm_titles"):
        run_alarm._keep(None, alarm, [], dry_run=True)


def test_only_runs_of_main_are_read(monkeypatch):
    writes, queries = [], []
    _fake_api(monkeypatch, writes, queries)
    run_alarm.main(["--dry-run"])
    runs = [q for q in queries if "/actions/workflows/" in q]
    assert runs and all("branch=main" in q for q in runs)


def test_a_real_run_opens_only_the_ps1_issue(monkeypatch):
    writes = []
    _fake_api(monkeypatch, writes)
    run_alarm.main([])
    opened = [(a, p["title"]) for a, p in writes]
    assert opened == [(("-X", "POST", "repos/o/r/issues"), "ps1: the browser test failed")]


def test_a_real_run_also_opens_the_schedule_issue_after_24_hours(monkeypatch):
    writes = []
    _fake_api(monkeypatch, writes)
    monkeypatch.setattr(run_alarm, "_now", lambda: datetime(2026, 12, 17, 16, 43, tzinfo=UTC))
    run_alarm.main([])
    assert sorted(p["title"] for _, p in writes) == [STALE_TITLE, "ps1: the browser test failed"]


def test_an_unknown_argument_is_refused(monkeypatch):
    with pytest.raises(SystemExit, match="usage"):
        run_alarm.main(["--dryrun"])


def test_a_site_that_observed_nothing_fails_and_says_so_not_as_a_board_fault():
    run = _run(7, [("plan", "success"), ("unit", "success"), ("shared (welland)", "failure")])
    run["jobs"][2]["steps"] = [
        {"name": "Run the suite against welland", "conclusion": "success"},
        {"name": "Nothing observed", "conclusion": "failure"},
    ]
    runs, jobs_of = _runs([run])
    result = site_result("welland", runs, jobs_of)
    assert not result.passed
    assert result.why == (
        "job 'shared (welland)' failure: nothing observed, every live test skipped (not a board fault; e2e.observed)"
    )


def test_a_failed_suite_step_is_not_called_nothing_observed():
    run = _run(8, [("shared (welland)", "failure")])
    run["jobs"][0]["steps"] = [
        {"name": "Run the suite against welland", "conclusion": "failure"},
        {"name": "Nothing observed", "conclusion": "skipped"},
    ]
    runs, jobs_of = _runs([run])
    assert site_result("welland", runs, jobs_of).why == "job 'shared (welland)' failure"


def test_a_failed_not_due_job_is_not_a_test_so_the_run_failed_before_any_test_ran():
    name = "When not due: nothing tested"
    run = _run(9, [("plan", "success"), ("unit", "skipped"), (name, "failure"), ("shared (welland)", "skipped")])
    run["conclusion"] = "failure"
    runs, jobs_of = _runs([run])
    result = site_result("welland", runs, jobs_of)
    assert not result.passed and result.why == "the run failure before any test ran"


def test_a_not_due_run_that_succeeded_is_passed_over():
    name = "When not due: nothing tested"
    run = _run(10, [("plan", "success"), ("unit", "skipped"), (name, "success"), ("shared (welland)", "skipped")])
    run["conclusion"] = "success"
    runs, jobs_of = _runs([run])
    assert site_result("welland", runs, jobs_of) is None


# --- a site a deploy kept untested (#66) ---

HELD = "When a deploy holds a site: not tested (welland)"
NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


def _at(run_id, hours_ago, jobs):
    created = (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return _run(run_id, jobs, created=created)


def test_held_at_every_run_for_a_day_fires_and_lists_the_held_runs():
    runs, jobs_of = _runs([
        _at(3, 2, [("plan", "success"), (HELD, "success"), ("shared (ps1)", "success")]),
        _at(2, 9, [("plan", "success"), (HELD, "success"), ("shared (ps1)", "success")]),
        _at(1, 30, [("plan", "success"), ("shared (welland)", "success")]),
    ])
    alarm = untested_alarm("welland", runs, jobs_of, NOW)
    assert alarm.title == "welland: not tested for 24 hours" and alarm.firing
    assert "run 3 " in alarm.body and "run 2 " in alarm.body and "The newest run that tested it is run 1" in alarm.body
    assert alarm.key == "2026-12-23"  # at most one comment a day


def test_tested_within_the_day_is_quiet_even_after_holds():
    runs, jobs_of = _runs([
        _at(4, 1, [("plan", "success"), (HELD, "success")]),
        _at(3, 5, [("plan", "success"), ("shared (welland)", "failure")]),
    ])
    alarm = untested_alarm("welland", runs, jobs_of, NOW)
    assert alarm.firing is False and "run 3" in alarm.all_clear


def test_untested_with_no_hold_is_not_this_alarms_to_say():
    runs, jobs_of = _runs([_at(1, 30, [("plan", "success"), ("shared (welland)", "success")])])
    assert untested_alarm("welland", runs, jobs_of, NOW).firing is None


def test_a_hold_older_than_the_day_does_not_fire():
    runs, jobs_of = _runs([
        _at(2, 26, [("plan", "success"), (HELD, "success")]),
        _at(1, 40, [("plan", "success"), ("shared (welland)", "success")]),
    ])
    assert untested_alarm("welland", runs, jobs_of, NOW).firing is None


def test_a_failed_run_whose_only_job_that_ran_is_the_held_one_failed_before_any_test():
    run = _run(6, [("plan", "success"), ("unit", "skipped"), (HELD, "success"), ("shared (ps1)", "cancelled")])
    run["conclusion"] = "failure"
    runs, jobs_of = _runs([run])
    result = site_result("welland", runs, jobs_of)
    assert not result.passed and result.why == "the run failure before any test ran"


def test_the_held_job_name_is_the_workflows_with_the_site_github_adds():
    from e2e import run_alarm

    text = (Path(__file__).parents[2] / ".github/workflows/e2e.yml").read_text()
    assert f'    name: "{run_alarm.HELD_PREFIX}"\n' in text
    assert run_alarm.HELD_JOB == run_alarm.HELD_PREFIX + " ({site})"


def test_the_held_job_is_not_a_test_of_the_site():
    held_then_ps1_failed = _run(5, [("plan", "success"), ("unit", "success"), (HELD, "success"),
                                    ("shared (ps1)", "failure")])
    held_then_ps1_failed["conclusion"] = "failure"
    older = _run(4, [("plan", "success"), ("unit", "success"), ("shared (welland)", "success")])
    runs, jobs_of = _runs([held_then_ps1_failed, older])
    result = site_result("welland", runs, jobs_of)
    assert result.passed and result.run_id == 4


# --- a simulated hold (simulate_hold_at, #66) is no deploy: counted apart ---


def _held_job(step, conclusion="success"):
    return {"name": HELD, "conclusion": conclusion,
            "steps": [{"name": "Set up job"}, {"name": step}, {"name": "Complete job"}]}


def test_held_kind_tells_a_simulated_hold_from_a_real_one():
    from e2e.deploy_hold import simulated
    from e2e.run_alarm import held_kind

    assert held_kind(_held_job(simulated("welland").why), "welland") == "simulated"
    assert held_kind(_held_job("welland: held by the deploy marker until 14:47:20Z: not tested"), "welland") == "real"
    assert held_kind({"name": HELD, "conclusion": "success"}, "welland") == "real"  # no steps listed
    assert held_kind(_held_job(simulated("welland").why, "skipped"), "welland") is None
    assert held_kind(_held_job(simulated("welland").why), "ps1") is None  # another site's job


def test_the_runs_name_alone_marks_a_simulated_hold():
    from e2e.run_alarm import held_kind, simulated_at

    named = {"display_title": "e2e (SIMULATED deploy hold at welland)"}
    assert simulated_at(named) == "welland"
    assert simulated_at({"display_title": "e2e"}) is None and simulated_at({}) is None
    job = _held_job("welland: held by the deploy marker: not tested")  # even with a real hold's step text
    assert held_kind(job, "welland", named) == "simulated"
    assert held_kind(job, "welland", {"display_title": "e2e (SIMULATED deploy hold at ps1)"}) == "real"


def test_a_refused_simulation_is_not_a_site_failure():
    """The plan refused simulate_hold_at (e2e.deploy_hold.BadSimulation): a wrong input, no alarm anywhere."""
    refused = _run(9, [("plan", "failure"), ("unit", "skipped"), ("shared (ps1)", "skipped")],
                   event="workflow_dispatch", created="2026-12-23T00:00:00Z")
    refused |= {"conclusion": "failure", "display_title": "e2e (SIMULATED deploy hold at welland)"}
    older = _run(8, [("plan", "success"), ("shared (welland)", "success"), ("shared (ps1)", "success")])
    runs, jobs_of = _runs([refused, older])
    for site in ("welland", "ps1"):
        result = site_result(site, runs, jobs_of)
        assert result.passed and result.run_id == 8, site

    plain = dict(refused, display_title="e2e")  # the same failure in a run that simulated nothing still counts
    runs, jobs_of = _runs([plain, older])
    assert not site_result("welland", runs, jobs_of).passed


def test_a_simulated_hold_does_not_fire_the_untested_alarm():
    from e2e.deploy_hold import simulated

    run = _at(3, 2, [("plan", "success")])
    run["jobs"].append(_held_job(simulated("welland").why))
    runs, jobs_of = _runs([run, _at(1, 30, [("plan", "success"), ("shared (welland)", "success")])])
    assert untested_alarm("welland", runs, jobs_of, NOW).firing is None

    real = _at(3, 2, [("plan", "success")])
    real["jobs"].append(_held_job("welland: held by the deploy marker: not tested"))
    runs, jobs_of = _runs([real, _at(1, 30, [("plan", "success"), ("shared (welland)", "success")])])
    assert untested_alarm("welland", runs, jobs_of, NOW).firing is True


# --- the real proof run of simulate_hold_at (run 51150347978, from this PR's branch, #66) ---

SIMULATED_FIXTURE = json.loads((ROOT / "fixtures/actions/e2e-run-simulated-hold-51150347978.json").read_text())


def test_github_named_the_held_job_and_the_run_as_the_alarm_expects():
    from e2e.run_alarm import HELD_JOB, NOT_DUE_JOB, SIMULATED_RUN, held_kind, simulated_at

    run, jobs = SIMULATED_FIXTURE["run"], SIMULATED_FIXTURE["jobs"]
    assert run["display_title"] == SIMULATED_RUN.format(site="welland") and simulated_at(run) == "welland"
    names = {j["name"]: j for j in jobs}
    held = names[HELD_JOB.format(site="welland")]  # GitHub's matrix suffix, as HELD_JOB has it
    assert held["conclusion"] == "success" and names[NOT_DUE_JOB]["conclusion"] == "success"
    assert held_kind(held, "welland", run) == "simulated"
    assert held_kind(held, "welland", dict(run, display_title="e2e")) == "simulated"  # the step alone marks it
    assert {j["name"]: j["conclusion"] for j in jobs if j["conclusion"] == "skipped"}.keys() == {
        "unit", "audit", "shared"}  # nothing tested, no board read


def test_the_real_simulated_run_neither_tests_a_site_nor_fires_an_alarm():
    run = dict(SIMULATED_FIXTURE["run"], jobs=SIMULATED_FIXTURE["jobs"])
    runs, jobs_of = _runs([run])
    for site in ("welland", "ps1"):
        assert site_result(site, runs, jobs_of) is None, site
    now = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00")) + timedelta(hours=1)
    assert untested_alarm("welland", runs, jobs_of, now).firing is None


def test_a_simulating_run_still_counts_the_other_sites_failure():
    """site=both, simulate_hold_at=welland, and ps1's shared job failed: ps1 failed in this run, welland untested."""
    run = _run(10, [("plan", "success"), ("unit", "success"), (HELD, "success"), ("shared (ps1)", "failure")],
               event="workflow_dispatch", created="2026-12-23T00:00:00Z")
    run |= {"conclusion": "failure", "display_title": "e2e (SIMULATED deploy hold at welland)"}
    older = _run(8, [("plan", "success"), ("shared (welland)", "success"), ("shared (ps1)", "success")])
    runs, jobs_of = _runs([run, older])
    ps1 = site_result("ps1", runs, jobs_of)
    assert not ps1.passed and ps1.run_id == 10
    assert site_result("welland", runs, jobs_of).run_id == 8


# --- an unreadable deploy hold: a failure at that site only (#68) ---

from e2e.deploy_hold import unreadable_words  # noqa: E402
from e2e.deploy_hold import url as hold_url  # noqa: E402

UNREADABLE = "When a site's deploy hold cannot be read: not tested ({site})"


def _unreadable_job(site, step, conclusion="failure"):
    return {"name": UNREADABLE.format(site=site), "conclusion": conclusion,
            "steps": [{"name": "Set up job"}, {"name": step}, {"name": "Complete job"}]}


REAL_WHY = unreadable_words("ps1", f"{hold_url('ps1')} answered HTTP 502")


def test_a_real_unreadable_hold_is_a_failure_at_that_site_only():
    run = _run(12, [("plan", "success"), ("unit", "success"), ("shared (welland)", "success")],
               created="2026-12-23T02:00:00Z")
    run["jobs"].append(_unreadable_job("ps1", REAL_WHY))
    run["conclusion"] = "failure"
    older = _run(8, [("plan", "success"), ("shared (welland)", "failure"), ("shared (ps1)", "success")])
    runs, jobs_of = _runs([run, older])
    ps1 = site_result("ps1", runs, jobs_of)
    assert not ps1.passed and ps1.unreadable and ps1.run_id == 12 and ps1.why == REAL_WHY
    welland = site_result("welland", runs, jobs_of)
    assert welland.passed and welland.run_id == 12 and not welland.unreadable  # not the run failure


def test_every_site_unreadable_fails_each_with_its_own_reason():
    run = _run(13, [("plan", "success"), ("unit", "skipped"), ("When not due: nothing tested", "success")])
    run["jobs"] += [_unreadable_job("welland", "welland: not tested, its deploy hold could not be read: timed out"),
                    _unreadable_job("ps1", REAL_WHY)]
    run["conclusion"] = "failure"
    runs, jobs_of = _runs([run])
    assert site_result("welland", runs, jobs_of).why.endswith("could not be read: timed out")
    assert site_result("ps1", runs, jobs_of).why == REAL_WHY


def test_the_alarm_issue_says_the_hold_could_not_be_read_not_that_the_site_failed_its_test():
    run = _run(12, [("plan", "success")], created="2026-12-23T02:00:00Z")
    run["jobs"].append(_unreadable_job("ps1", REAL_WHY))
    runs, jobs_of = _runs([run])
    alarm = site_alarm("ps1", site_result("ps1", runs, jobs_of))
    assert alarm.firing is True and alarm.title == "ps1: the browser test failed"
    assert alarm.body.startswith("**ps1 was not tested: its deploy hold could not be read** in run 12 ")
    assert "No test ran at ps1's boards." in alarm.body and REAL_WHY in alarm.body
    assert "The browser test failed at ps1" not in alarm.body
    result = run_alarm.SiteResult(False, 1, "u", "2026-12-23T00:00:00Z", "job 'shared (ps1)' failure")
    failed = site_alarm("ps1", result)
    assert failed.body.startswith("**The browser test failed at ps1** in run 1")


def test_a_simulated_unreadable_hold_is_no_result_and_the_other_sites_real_result_counts():
    from e2e.deploy_hold import simulated_unreadable
    from e2e.run_alarm import SIMULATED_UNREADABLE_RUN, simulated_unreadable_at, unreadable_kind

    run = _run(14, [("plan", "success"), ("unit", "success"), ("shared (welland)", "failure")],
               event="workflow_dispatch", created="2026-12-23T03:00:00Z")
    run["jobs"].append(_unreadable_job("ps1", simulated_unreadable("ps1")))
    run |= {"conclusion": "failure", "display_title": SIMULATED_UNREADABLE_RUN.format(site="ps1")}
    older = _run(8, [("plan", "success"), ("shared (welland)", "success"), ("shared (ps1)", "success")])
    runs, jobs_of = _runs([run, older])
    assert simulated_unreadable_at(run) == "ps1"
    ps1 = site_result("ps1", runs, jobs_of)
    assert ps1.passed and ps1.run_id == 8  # the simulation is passed over, to the older real result
    welland = site_result("welland", runs, jobs_of)
    assert not welland.passed and welland.run_id == 14  # the simulating run's real failure at welland counts
    # Either mark alone makes it simulated: the run's name, or the step's words.
    job = _unreadable_job("ps1", REAL_WHY)
    assert unreadable_kind(job, "ps1", run)[0] == "simulated"
    assert unreadable_kind(_unreadable_job("ps1", simulated_unreadable("ps1")), "ps1", {"display_title": "e2e"})[0] == (
        "simulated")
    assert unreadable_kind(job, "ps1", {"display_title": "e2e"})[0] == "real"
    assert unreadable_kind(job, "welland", run) is None  # another site's job
    assert unreadable_kind(_unreadable_job("ps1", REAL_WHY, "cancelled"), "ps1") is None


def test_a_refused_unreadable_simulation_is_not_a_site_failure():
    refused = _run(15, [("plan", "failure"), ("unit", "skipped")], event="workflow_dispatch",
                   created="2026-12-23T04:00:00Z")
    refused |= {"conclusion": "failure", "display_title": "e2e (SIMULATED unreadable deploy hold at ps1)"}
    older = _run(8, [("plan", "success"), ("shared (welland)", "success"), ("shared (ps1)", "success")])
    runs, jobs_of = _runs([refused, older])
    assert site_result("welland", runs, jobs_of).run_id == 8 and site_result("ps1", runs, jobs_of).run_id == 8


def test_an_unreadable_hold_does_not_fire_the_untested_alarm():
    run = _at(3, 2, [("plan", "success")])
    run["jobs"].append(_unreadable_job("welland", "welland: not tested, its deploy hold could not be read: x"))
    runs, jobs_of = _runs([run, _at(1, 30, [("plan", "success"), ("shared (welland)", "success")])])
    assert untested_alarm("welland", runs, jobs_of, NOW).firing is None  # the site alarm says it, once


def test_an_unreadable_hold_in_a_run_for_one_site_is_nothing_at_the_other():
    """site=welland, and welland's hold could not be read: ps1 was neither tested nor failed in this run."""
    run = _run(16, [("plan", "success"), ("unit", "skipped"), ("When not due: nothing tested", "success")],
               event="workflow_dispatch", created="2026-12-23T05:00:00Z")
    run["jobs"].append(_unreadable_job("welland", "welland: not tested, its deploy hold could not be read: x"))
    run["conclusion"] = "failure"
    older = _run(8, [("plan", "success"), ("shared (welland)", "success"), ("shared (ps1)", "success")])
    runs, jobs_of = _runs([run, older])
    assert site_result("ps1", runs, jobs_of).run_id == 8
    assert site_result("welland", runs, jobs_of).run_id == 16


def test_the_unreadable_issue_claims_nothing_about_the_other_site():
    """Review of #76: "the other site was still tested" was false when both were unreadable, or unit failed."""
    run = _run(17, [("plan", "success"), ("unit", "skipped")], created="2026-12-23T06:00:00Z")
    run["jobs"] += [_unreadable_job("welland", "welland: not tested, its deploy hold could not be read: timed out."),
                    _unreadable_job("ps1", REAL_WHY)]
    runs, jobs_of = _runs([run])
    body = site_alarm("welland", site_result("welland", runs, jobs_of)).body
    assert "still tested" not in body and "This says nothing about the other site" in body
    assert "timed out.." not in body and "timed out." in body  # no double full stop


def test_a_simulated_unreadable_site_still_takes_the_runs_unit_failure_as_a_simulated_hold_does():
    from e2e.deploy_hold import simulated_unreadable

    run = _run(18, [("plan", "success"), ("unit", "failure")], event="workflow_dispatch",
               created="2026-12-23T07:00:00Z")
    run["jobs"].append(_unreadable_job("ps1", simulated_unreadable("ps1")))
    run |= {"conclusion": "failure", "display_title": "e2e (SIMULATED unreadable deploy hold at ps1)"}
    older = _run(8, [("plan", "success"), ("shared (ps1)", "success")])
    runs, jobs_of = _runs([run, older])
    ps1 = site_result("ps1", runs, jobs_of)
    assert not ps1.passed and ps1.run_id == 18 and "unit tests failure" in ps1.why


def test_an_unreadable_job_with_no_step_named_is_still_a_real_failure_at_its_site():
    from e2e.run_alarm import unreadable_kind

    job = {"name": UNREADABLE.format(site="ps1"), "conclusion": "failure", "steps": [{"name": "Set up job"}]}
    assert unreadable_kind(job, "ps1", {"display_title": "e2e"}) == ("real", "no step named why")
    runs, jobs_of = _runs([dict(_run(19, [("plan", "success")]), jobs=[job])])
    assert site_result("ps1", runs, jobs_of).unreadable


def test_a_reason_cut_short_keeps_its_ellipsis_in_the_issue():
    from e2e.deploy_hold import unreadable_words

    why = unreadable_words("ps1", "y" * 5000)
    run = _run(20, [("plan", "success")])
    run["jobs"].append(_unreadable_job("ps1", why))
    runs, jobs_of = _runs([run])
    assert why.endswith("...") and f"{why}\n\n" in site_alarm("ps1", site_result("ps1", runs, jobs_of)).body


def test_a_real_unreadable_hold_is_named_before_a_unit_failure_in_the_same_run():
    run = _run(21, [("plan", "success"), ("unit", "failure")])
    run["jobs"].append(_unreadable_job("ps1", REAL_WHY))
    runs, jobs_of = _runs([run])
    ps1 = site_result("ps1", runs, jobs_of)
    assert ps1.unreadable and ps1.why == REAL_WHY  # the cause at ps1's own address, the more specific of the two


# --- the real proof run of simulate_unreadable_hold_at (run 51181482710, from PR 76's branch, #68) ---

UNREADABLE_FIXTURE = json.loads(
    (ROOT / "fixtures/actions/e2e-run-simulated-unreadable-hold-51181482710.json").read_text())


def test_github_named_the_unreadable_job_and_the_run_as_the_alarm_expects():
    from e2e.deploy_hold import SIMULATED_UNREADABLE
    from e2e.run_alarm import SIMULATED_UNREADABLE_RUN, UNREADABLE_JOB, simulated_unreadable_at, unreadable_kind

    run, jobs = UNREADABLE_FIXTURE["run"], UNREADABLE_FIXTURE["jobs"]
    assert run["display_title"] == SIMULATED_UNREADABLE_RUN.format(site="ps1") and simulated_unreadable_at(run) == "ps1"
    assert run["conclusion"] == "failure"  # by design: ps1's simulated job failed
    names = {j["name"]: j for j in jobs}
    job = names[UNREADABLE_JOB.format(site="ps1")]  # GitHub's matrix suffix, as UNREADABLE_JOB has it
    assert job["conclusion"] == "failure"
    assert [s["name"] for s in job["steps"]][1].startswith(f"ps1: {SIMULATED_UNREADABLE}")
    kind, words = unreadable_kind(job, "ps1", run)
    assert kind == "simulated" and words.startswith("ps1: SIMULATED")
    assert unreadable_kind(job, "ps1", dict(run, display_title="e2e"))[0] == "simulated"  # the step alone marks it
    assert names["shared (welland)"]["conclusion"] == "success" and "shared (ps1)" not in names  # ps1 not tested


def test_the_real_unreadable_proof_run_is_welland_s_pass_and_nothing_at_ps1():
    """Its failed conclusion is ps1's simulated job: no failure listed at welland, no result at ps1, no alarm."""
    run = dict(UNREADABLE_FIXTURE["run"], jobs=UNREADABLE_FIXTURE["jobs"])
    runs, jobs_of = _runs([run])
    welland = site_result("welland", runs, jobs_of)
    assert welland.passed and welland.run_id == 51181482710 and welland.why == "job 'shared (welland)' success"
    assert site_alarm("welland", welland).firing is False
    assert site_result("ps1", runs, jobs_of) is None
    now = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00")) + timedelta(hours=1)
    assert untested_alarm("welland", runs, jobs_of, now).firing is False  # tested in this run: quiet
    assert untested_alarm("ps1", runs, jobs_of, now).firing is None  # the simulation is no deploy hold
