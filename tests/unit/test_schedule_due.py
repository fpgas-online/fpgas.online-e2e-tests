"""The schedule tests a site only when no scheduled run tested it in the last 4 h 30 min (#16, #87, #121)."""

import json
import random
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from e2e import run_alarm, schedule_due
from e2e.schedule_due import (
    LOOK_BACK,
    MAX_RUNS_READ,
    MIN_GAP,
    decide,
    decide_sites,
    last_tested_by_site,
    last_tested_starts,
    slot_of,
)

UTC = timezone.utc
WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/e2e.yml"
REPLAY = Path(__file__).parent / "data" / "e2e-schedule-2026-12-26-27.json"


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
    # the 19-hour gap of issue #16 is caught at the next slot that starts
    assert decide(now, now - timedelta(hours=19))[0] is True


def test_the_workflow_has_four_slots_an_hour_and_gates_the_tests_on_the_plan():
    text = WORKFLOW.read_text()
    assert '- cron: "7,22,37,52 * * * *"' in text
    assert '"0 */2 * * *"' not in text and '"0 */6 * * *"' not in text
    # schedule_due decides first; the deploy hold (#66) passes its answer on, or makes the run not due
    assert "DUE: ${{ steps.due.outputs.due }}" in text and "due: ${{ steps.hold.outputs.due }}" in text
    assert 'run: python3 -m e2e.schedule_due >> "$GITHUB_OUTPUT"' in text
    # every job that tests is gated on the plan's answer
    assert text.count("needs.plan.outputs.due == 'true'") == 3
    assert "    needs: plan\n    if: ${{ needs.plan.outputs.due == 'true' }}" in text


def _jobs(**sites):
    """A run's jobs: unit, and each named site's job with its conclusion (a site not named has no job: held)."""
    if not sites:
        return [{"name": "unit", "conclusion": "skipped"}, {"name": "shared", "conclusion": "skipped"}]
    return [{"name": "unit", "conclusion": "success"}] + [
        {"name": f"shared ({site})", "conclusion": c} for site, c in sites.items()
    ]


def test_a_site_is_tested_when_its_own_job_ran_passed_or_failed():
    assert schedule_due.tested_sites(_jobs(welland="success", ps1="failure")) == {"welland", "ps1"}
    assert schedule_due.tested_sites(_jobs(welland="success", ps1=None)) == {"welland", "ps1"}  # under way
    assert schedule_due.tested_sites(_jobs(welland="cancelled", ps1="success")) == {
        "ps1"
    }  # cancelled waiting for its lock
    assert schedule_due.tested_sites(_jobs(ps1="success")) == {"ps1"}  # welland held by a deploy: no job of its own
    assert schedule_due.tested_sites(_jobs()) == set()  # not due


def test_each_site_has_its_own_clock():
    now = datetime(2026, 12, 27, 12, tzinfo=UTC)
    due, reason = decide_sites(now, {"welland": now - timedelta(hours=1), "ps1": now - timedelta(hours=5)})
    assert due == ["ps1"]
    assert reason.startswith("welland: not due, ") and "; ps1: due, " in reason
    assert decide_sites(now, {"welland": None, "ps1": None})[0] == ["welland", "ps1"]
    assert decide_sites(now, {"welland": now, "ps1": now})[0] == []


def test_a_held_or_cancelled_site_stays_due_and_the_other_sites_test_does_not_reset_it():
    """Issue 121's two cases: the unit job ran, the other site tested, this site did not."""
    t = datetime(2026, 12, 27, 6, tzinfo=UTC)
    for not_tested in ({"ps1": "success"}, {"welland": "cancelled", "ps1": "success"}):
        last = last_tested_by_site([(t, _jobs(**not_tested)), (t - timedelta(hours=3), _jobs(welland="success"))])
        assert last == {"welland": t - timedelta(hours=3), "ps1": t}
        assert decide_sites(t + timedelta(hours=2), last)[0] == ["welland"]  # 5 h after welland's last test


def test_a_site_whose_hold_could_not_be_read_has_its_result_and_is_not_read_again_at_every_slot():
    """Its unreadable job failed for it: that is its result, as a test's failure is (review of PR 138)."""
    unreadable = [
        {"name": "unit", "conclusion": "success"},
        {"name": "shared (welland)", "conclusion": "success"},
        {"name": schedule_due.UNREADABLE_JOB.format(site="ps1"), "conclusion": "failure"},
    ]
    assert schedule_due.tested_sites(unreadable) == {"welland", "ps1"}
    skipped = [{"name": schedule_due.UNREADABLE_JOB.format(site="ps1"), "conclusion": "skipped"}]
    assert schedule_due.tested_sites(skipped) == set()


def test_the_unreadable_jobs_name_is_the_alarms():
    assert schedule_due.UNREADABLE_JOB == run_alarm.UNREADABLE_JOB


def test_condition_1_a_site_whose_hold_can_never_be_read_is_asked_once_per_4_h_30():
    def outcome(t, site):
        return "unreadable" if site == "ps1" else "success"

    tests = _simulate(outcome, _slots(seed=68))
    assert all(b - a >= MIN_GAP for a, b in zip(tests["ps1"], tests["ps1"][1:]))
    assert len(tests["ps1"]) == 22


def test_reading_stops_once_every_site_is_found():
    read = []

    def jobs(n, **sites):
        return lambda: read.append(n) or _jobs(**sites)

    t = datetime(2026, 12, 27, 6, tzinfo=UTC)
    runs = [
        (t, jobs(1)),
        (t - timedelta(hours=1), jobs(2, welland="success", ps1="failure")),
        (t - timedelta(hours=2), jobs(3, welland="success", ps1="success")),
    ]
    assert last_tested_by_site(runs) == {"welland": t - timedelta(hours=1), "ps1": t - timedelta(hours=1)}
    assert read == [1, 2]


def _fake_gh(runs, asked):
    """`gh api` over a list of {id, start, jobs}: this run is id 0, in workflow 1."""

    def gh(path):
        asked.append(path)
        if path.endswith("/runs/0"):
            return {"workflow_id": 1}
        if "/workflows/1/runs" in path:
            return {
                "total_count": len(runs),
                "workflow_runs": [
                    {"id": r["id"], "run_started_at": r["start"], "created_at": r["start"]} for r in runs
                ],
            }
        run_id = int(path.split("/runs/")[1].split("/")[0])
        return {"jobs": next(r["jobs"] for r in runs if r["id"] == run_id)}

    return gh


def test_the_api_cost_is_two_calls_and_one_per_run_read(monkeypatch):
    runs = [
        {"id": 0, "start": "2026-12-27T12:00:00Z", "jobs": []},
        {"id": 3, "start": "2026-12-27T11:00:00Z", "jobs": _jobs()},
        {"id": 2, "start": "2026-12-27T10:00:00Z", "jobs": _jobs(welland="success", ps1="failure")},
        {"id": 1, "start": "2026-12-27T09:00:00Z", "jobs": _jobs(welland="success", ps1="success")},
    ]
    asked = []
    monkeypatch.setattr(schedule_due, "_gh", _fake_gh(runs, asked))
    last = last_tested_starts("o/r", 0, datetime(2026, 12, 27, 12, tzinfo=UTC))
    assert last == {"welland": datetime(2026, 12, 27, 10, tzinfo=UTC), "ps1": datetime(2026, 12, 27, 10, tzinfo=UTC)}
    assert len(asked) == 4  # this run, the list, runs 3 and 2; run 1 is never read
    listing = asked[1]
    assert "event=schedule" in listing and "created=%3E%3D2026-12-27T06:30:00Z" in listing and "per_page=100" in listing


def test_the_bound_is_the_most_runs_the_cron_makes_in_the_window():
    text = WORKFLOW.read_text()
    assert '- cron: "7,22,37,52 * * * *"' in text and schedule_due.SLOTS_PER_HOUR == 4
    assert MIN_GAP + LOOK_BACK == timedelta(hours=5, minutes=30)
    assert MAX_RUNS_READ == 23  # 22 slots in 5 h 30 min, and this run


def test_a_list_longer_than_the_bound_stops_the_run_before_reading_any_jobs(monkeypatch):
    runs = [{"id": i, "start": "2026-12-27T11:00:00Z", "jobs": _jobs()} for i in range(MAX_RUNS_READ + 1)]
    asked = []
    monkeypatch.setattr(schedule_due, "_gh", _fake_gh(runs, asked))
    with pytest.raises(SystemExit, match=f"more than the cron's slots \\({MAX_RUNS_READ}\\)"):
        last_tested_starts("o/r", 0, datetime(2026, 12, 27, 12, tzinfo=UTC))
    assert len(asked) == 2


def test_a_full_window_of_runs_costs_at_most_the_bound(monkeypatch):
    """No site tested in the window: every run is read, and no more than MAX_RUNS_READ calls past the first two."""
    now = datetime(2026, 12, 27, 12, tzinfo=UTC)
    runs = [
        {"id": i, "start": (now - timedelta(minutes=15 * i)).strftime("%Y-%m-%dT%H:%M:%SZ"), "jobs": _jobs()}
        for i in range(MAX_RUNS_READ)
    ]
    asked = []
    monkeypatch.setattr(schedule_due, "_gh", _fake_gh(runs, asked))
    assert last_tested_starts("o/r", 0, now) == {"welland": None, "ps1": None}
    assert len(asked) == 2 + MAX_RUNS_READ - 1


def test_more_runs_than_one_page_stops_the_run(monkeypatch):
    def fake_gh(path):
        if path.endswith("/runs/9"):
            return {"workflow_id": 1}
        return {
            "total_count": 101,
            "workflow_runs": [
                {"id": i, "run_started_at": "2026-12-25T11:00:00Z", "created_at": "x"} for i in range(100)
            ],
        }

    monkeypatch.setattr(schedule_due, "_gh", fake_gh)
    with pytest.raises(SystemExit, match="more than one page"):
        last_tested_starts("o/r", 9, datetime(2026, 12, 25, 12, tzinfo=UTC))


# --- the gate's three conditions (#121) ---------------------------------------------------------------------------


def _simulate(outcome, slots, per_site=True):
    """Run the due rule over scheduled starts, feeding each run's jobs back as the next runs' history.

    `outcome(t, site)` says what a due site's job did: success, failure, cancelled, held (no job), or unreadable
    (its hold could not be read: no shared job, and its unreadable job fails). `per_site` False is the rule before
    #121: a run tests every site when its unit job ran in any earlier run of the window. Returns the times each site
    was contacted, counted apart from the rule: its job passed or failed (it used the board), or its hold was read and
    could not be (a request to the site, and a failed run)."""
    history: list[tuple[datetime, list[dict]]] = []
    tests: dict[str, list[datetime]] = {"welland": [], "ps1": []}
    for t in slots:
        window = [(s, j) for s, j in reversed(history) if s >= t - MIN_GAP - LOOK_BACK]
        if per_site:
            due = decide_sites(t, last_tested_by_site(window))[0]
        else:
            last = next(
                (s for s, j in window if any(x["name"] == "unit" and x["conclusion"] == "success" for x in j)), None
            )
            due = list(tests) if decide(t, last)[0] else []
        said = {site: outcome(t, site) for site in due}
        ran = {site: c for site, c in said.items() if c in ("success", "failure", "cancelled")}
        jobs = _jobs(**ran) if due else _jobs()
        jobs += [
            {"name": schedule_due.UNREADABLE_JOB.format(site=site), "conclusion": "failure"}
            for site, c in said.items()
            if c == "unreadable"
        ]
        # counted from what happened, not by the rule under test
        for site, c in said.items():
            if c in ("success", "failure", "unreadable"):
                tests[site].append(t)
        history.append((t, jobs))
    return tests


def _slots(days=4, keep=1.0, seed=0):
    rng = random.Random(seed)
    t0 = datetime(2026, 12, 20, 0, 7, tzinfo=UTC)
    return [t0 + timedelta(minutes=15 * i) for i in range(days * 96) if rng.random() < keep]


def test_condition_1_a_site_failing_at_every_start_is_tested_once_per_4_h_30_no_more_than_before():
    def outcome(t, site):
        return "failure" if site == "ps1" else "success"

    for keep in (1.0, 0.2):
        slots = _slots(keep=keep, seed=121)
        new, old = _simulate(outcome, slots), _simulate(outcome, slots, per_site=False)
        gaps = [b - a for a, b in zip(new["ps1"], new["ps1"][1:])]
        assert min(gaps) >= MIN_GAP
        assert new["ps1"] == old["ps1"]  # exactly the starts it was tested at before
        if keep == 1.0:
            assert len(new["ps1"]) == 4 * 24 * 60 // (4 * 60 + 30) + 1 == 22  # one per 4 h 30 min over four days


def test_condition_1_under_any_sequence_of_outcomes_no_site_is_tested_twice_within_4_h_30():
    for seed in range(200):
        rng = random.Random(seed)
        choices = ["success", "failure", "cancelled", "held", "unreadable"]

        def outcome(t, site, rng=rng):
            return rng.choice(choices)

        tests = _simulate(outcome, _slots(days=3, keep=rng.choice([1.0, 0.5, 0.2]), seed=seed))
        for times in tests.values():
            assert all(b - a >= MIN_GAP for a, b in zip(times, times[1:])), seed


def _replay():
    """Each real scheduled start of 26 and 27 Dec: (start, the sites the per-site rule calls due, the sites that
    really ran, the API calls it would make), from the runs and jobs GitHub returned (scripts/schedule_fixture.py)."""
    runs = json.loads(REPLAY.read_text())["runs"]
    parse = schedule_due._parse
    rows = []
    for run in runs:
        start = parse(run["run_started_at"])
        if start.date() < datetime(2026, 12, 26).date():
            continue
        earlier = sorted(
            (
                r
                for r in runs
                if r["id"] != run["id"]
                and parse(r["run_started_at"]) < start
                and parse(r["created_at"]) >= start - MIN_GAP - LOOK_BACK
            ),
            key=lambda r: r["run_started_at"],
            reverse=True,
        )
        read = []
        pairs = ((parse(r["run_started_at"]), lambda r=r: read.append(r["id"]) or r["jobs"]) for r in earlier)
        due = decide_sites(start, last_tested_by_site(pairs))[0]
        rows.append(
            (
                run["run_started_at"],
                due,
                sorted(schedule_due.tested_sites(run["jobs"]), key=list(schedule_due.SITES).index),
                2 + len(read),
            )
        )
    return rows


def test_condition_3_the_real_starts_of_26_and_27_december_replayed():
    """No site was held or cancelled on those days (issue 87's day 2 count), so the rule must agree at every start."""
    rows = _replay()
    assert [r[0] for r in rows] == [
        "2026-12-26T03:26:18Z",
        "2026-12-26T10:31:42Z",
        "2026-12-26T16:36:38Z",
        "2026-12-26T20:23:23Z",
        "2026-12-26T23:56:06Z",
        "2026-12-27T05:24:37Z",
    ]
    for start, due, ran, calls in rows:
        assert due == ran, start
        assert 2 <= calls <= 2 + MAX_RUNS_READ
    assert [r[1] for r in rows] == [["welland", "ps1"]] * 3 + [[]] + [["welland", "ps1"]] * 2
    assert [r[3] for r in rows] == [3, 2, 2, 3, 3, 3]  # two calls, and one per earlier run in the window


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
    assert [line.split("=")[0] for line in lines] == ["due", "sites", "slot", "reason"]
    assert 'sites=["welland", "ps1"]' in lines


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
    value = line[len("run-name: ") :]
    assert value.startswith('"${{') and value.endswith('}}"') and value.count('"') == 2


def test_one_scheduled_run_at_a_time_and_dispatches_never_wait_on_it():
    """Two slots that start together cannot both test (#87): the second waits, then sees the first as tested."""
    text = WORKFLOW.read_text()
    block = text[text.index("\nconcurrency:\n") : text.index("\njobs:\n")]
    group = "group: ${{ github.event_name == 'schedule' && 'e2e-schedule' || format('e2e-run-{0}', github.run_id) }}"
    assert group in block
    assert "cancel-in-progress: false" in block


def test_a_window_with_no_tested_run_is_due_and_says_how_far_it_looked():
    due, reason = decide(datetime(2026, 12, 25, 12, tzinfo=UTC), None)
    assert due and reason == "no scheduled run that tested it started in the last 5:30:00"


def test_the_alarm_reads_a_full_page_of_runs():
    """Four slots an hour fill 40 runs in 10 hours; the alarm must still find each site's newest test (#87)."""
    assert run_alarm.RUNS_TO_READ == 100


def test_the_plan_tests_only_the_due_sites_on_a_schedule():
    plan = _workflow_job("plan")
    assert "DUE_SITES: ${{ steps.due.outputs.sites }}" in plan
    assert '*)       echo "sites=$DUE_SITES" >> "$GITHUB_OUTPUT" ;;' in plan
    # a dispatch for one site still tests that site
    assert "welland) echo 'sites=[\"welland\"]'" in plan and "ps1)     echo 'sites=[\"ps1\"]'" in plan
