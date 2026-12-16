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
    assert STALE_TITLE == "no scheduled browser test has started for 6 hours"


def test_the_ps1_issue_says_it_has_its_own_operator():
    runs, jobs_of = _runs(FIXTURE["runs"])
    body = site_alarm("ps1", site_result("ps1", runs, jobs_of)).body
    assert "run by its own operator" in body and "we do not act on that site" in body
    assert "own operator" not in site_alarm("welland", site_result("welland", runs, jobs_of)).body


# --- the schedule ---


def test_the_11_hour_gap_of_16_dec_fires_and_a_fresh_start_does_not():
    newest = _run(49727454103, [], created="2026-12-16T05:33:49Z")
    assert stale_alarm(newest, datetime(2026, 12, 16, 16, 0, tzinfo=UTC)).firing is True
    assert stale_alarm(newest, datetime(2026, 12, 16, 8, 0, tzinfo=UTC)).firing is False


def test_stale_is_strictly_older_than_six_hours():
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
ISSUE = {"number": 40, "body": "x"}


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


def test_nothing_is_done_when_quiet_without_an_issue_or_when_nothing_is_known():
    assert plan(QUIET, None, None) == []
    assert plan(UNKNOWN, ISSUE, "7") == []
    assert plan(UNKNOWN, None, None) == []


def test_the_newest_mark_is_read_back():
    texts = ["opened\n" + MARK.format(key="5"), "no mark here", "still\n" + MARK.format(key="9") + "\n"]
    assert last_key(texts) == "9"
    assert last_key(["plain"]) is None


# --- the GitHub side, with gh faked ---


@pytest.fixture
def fake_gh(monkeypatch):
    calls = []
    issues = [
        {"number": 1, "title": "welland: the browser test failed", "body": "old\n" + MARK.format(key="1")},
        {"number": 2, "title": "a pull request", "pull_request": {}},
        {"number": 3, "title": "Old: welland: the browser test failed (before #33)", "body": ""},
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


def test_open_issue_matches_the_exact_title_and_skips_pull_requests(fake_gh):
    gh = run_alarm.GitHub("o/r")
    assert gh.open_issue("welland: the browser test failed")["number"] == 1
    assert gh.open_issue("a pull request") is None
    assert gh.open_issue("ps1: the browser test failed") is None
    assert gh.open_issue("the browser test failed") is None


def test_apply_creates_comments_and_closes(fake_gh):
    gh = run_alarm.GitHub("o/r")
    assert gh.apply("t", None, [("create", "b")]) == "opened #99"
    assert gh.apply("t", {"number": 1}, [("comment", "c"), ("close", "")]) == "commented on #1, closed #1"
    posted = [(a, p) for a, p in fake_gh if a[:1] == ("-X",)]
    assert posted[0] == (("-X", "POST", "repos/o/r/issues"), {"title": "t", "body": "b"})
    assert posted[1] == (("-X", "POST", "repos/o/r/issues/1/comments"), {"body": "c"})
    assert posted[2] == (("-X", "PATCH", "repos/o/r/issues/1"), {"state": "closed", "state_reason": "completed"})


def test_two_open_issues_with_one_title_fail_loud(fake_gh, monkeypatch):
    twins = [{"number": n, "title": "t", "body": ""} for n in (1, 2)]
    monkeypatch.setattr(run_alarm, "_gh", lambda *a, payload=None: twins)
    with pytest.raises(SystemExit, match="2 open issues"):
        run_alarm.GitHub("o/r").open_issue("t")


# --- the workflow ---


def test_the_alarm_workflow_runs_on_its_own_cron_with_the_permissions_it_needs():
    text = (ROOT / ".github/workflows/alarm.yml").read_text()
    assert '- cron: "41 * * * *"' in text
    assert "workflow_dispatch:" in text
    for permission in ("actions: read", "contents: read", "issues: write"):
        assert permission in text
    assert "python -m e2e.run_alarm" in text
    assert "group: alarm" in text


def test_the_alarm_watches_the_sites_e2e_yml_tests():
    text = (ROOT / ".github/workflows/e2e.yml").read_text()
    for site in SITES:
        assert f'"{site}"' in text
    assert run_alarm.WORKFLOW == "e2e.yml"
    assert "shared:" in text and "audit:" in text and "  unit:" in text


# --- the whole run, with gh faked ---


def _fake_api(monkeypatch, writes):
    by_id = {r["id"]: r for r in FIXTURE["runs"]}
    newest_schedule = next(r for r in FIXTURE["runs"] if r["event"] == "schedule")

    def gh(*args, payload=None):
        path = args[-1]
        if args[0] == "-X":
            writes.append((args, payload))
            return {"number": 50} if path.endswith("/issues") else None
        if "/actions/workflows/e2e.yml/runs" in path:
            return {"workflow_runs": [newest_schedule] if "event=schedule" in path else FIXTURE["runs"]}
        if "/jobs" in path:
            return {"jobs": by_id[int(path.split("/runs/")[1].split("/")[0])]["jobs"]}
        if path.endswith("/comments?per_page=100"):
            return []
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
    assert "ps1: the browser test failed: FIRING; would: create" in capsys.readouterr().out


def test_a_real_run_opens_only_the_ps1_issue(monkeypatch):
    writes = []
    _fake_api(monkeypatch, writes)
    run_alarm.main([])
    opened = [(a, p["title"]) for a, p in writes]
    assert opened == [(("-X", "POST", "repos/o/r/issues"), "ps1: the browser test failed")]


def test_a_real_run_also_opens_the_schedule_issue_after_six_hours(monkeypatch):
    writes = []
    _fake_api(monkeypatch, writes)
    monkeypatch.setattr(run_alarm, "_now", lambda: datetime(2026, 12, 17, 0, 0, tzinfo=UTC))
    run_alarm.main([])
    assert sorted(p["title"] for _, p in writes) == [STALE_TITLE, "ps1: the browser test failed"]


def test_an_unknown_argument_is_refused(monkeypatch):
    with pytest.raises(SystemExit, match="usage"):
        run_alarm.main(["--dryrun"])
