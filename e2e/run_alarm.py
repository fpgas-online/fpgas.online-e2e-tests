"""Alarm issues for the browser test: one per site, and one for a schedule that stopped (#33).

The browser test was silent twice in one week and nobody knew: four days of
failed runs, then 18 hours (15 Dec 11:10Z to 16 Dec 05:33Z) in which GitHub
started none of the two-hourly `schedule` slots (#33). This module runs from its own workflow
(`.github/workflows/alarm.yml`) on its own cron, so it does not depend on the
`schedule` of `e2e.yml` that it watches. Each hour it reads the runs of
`e2e.yml` from the Actions API and keeps three issues true:

* "<site>: the browser test failed", one per site: open while the newest run
  that tested the site failed there; closed when a run passes there again.
  A site's result is that site's own job, so one site failing neither hides
  a failure at the other nor keeps the other's issue open.
* "no scheduled browser test has started for 24 hours": open while the newest
  `schedule` run of `e2e.yml` was created more than STALE_AFTER ago (a run that
  `schedule_due` lets skip its tests still counts as a start); closed when a
  scheduled run starts again.

Only runs of `main` count. An open issue gets a comment when there is something
new to say: for a site, at most one a day per reason. Each alarm has one issue,
found by its exact title, and reopened when the alarm fires again.

What it cannot see: if GitHub stops every schedule in this repository, this
workflow stops with them and raises nothing. Only a check from outside the
repository, which needs a credential with write access here, would catch that.

usage (in the alarm workflow, with GH_TOKEN and GITHUB_REPOSITORY set):
    python -m e2e.run_alarm [--dry-run]    (--dry-run: say what it would do, change nothing)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from e2e import observed
from e2e.site import SITES

WORKFLOW = "e2e.yml"
# GitHub starts this repository's two-hourly schedule far less often: of the 99
# gaps between scheduled runs from 5 Nov to 16 Dec 2026, 82 were over 6 hours,
# 18 over 12, 7 over 18 and 2 over 24 (25.3 h and 34.8 h). An alarm that is
# nearly always open is noise, so the alarm is for a schedule that has died,
# not for one that is late: 24 hours.
STALE_AFTER = timedelta(hours=24)
# Only runs of the default branch count: a dispatch on a work branch tests that
# branch's code, not the sites.
BRANCH = "main"
# How far back to look for the newest run that tested each site.
RUNS_TO_READ = 40
# Job names per site in e2e.yml: the suite's matrix job and the audit's.
SITE_JOBS = ("shared ({site})", "audit ({site})")
UNIT_JOB = "unit"
PLAN_JOB = "plan"
# The plan job's step that cancels a run that is not due (#55): its failure is the workflow's, not a site's.
SELF_CANCEL_STEP = "Not due, so this run is cancelled"
FAILED = {"failure", "timed_out", "startup_failure"}
PASSED = {"success"}
# Marks what an issue or comment reported, so a later hour can tell whether
# there is anything new to say. For a site, the key is the day and the reason:
# a site that keeps failing for the same reason gets at most one comment a day.
MARK = "<!-- e2e-alarm key={key} -->"

STALE_TITLE = f"no scheduled browser test has started for {int(STALE_AFTER.total_seconds() // 3600)} hours"
OUTSIDE_OPERATOR = {
    "ps1": (
        "ps1.fpgas.online is run by its own operator. This issue records what the browser test sees "
        "there; we do not act on that site from here."
    ),
}


def site_title(site: str) -> str:
    return f"{site}: the browser test failed"


@dataclass(frozen=True)
class SiteResult:
    """The newest result of the browser test at one site."""

    passed: bool
    run_id: int
    run_url: str
    created_at: str
    why: str


@dataclass(frozen=True)
class Alarm:
    """What one issue should say: firing (open), quiet (closed), or None (nothing known: leave it)."""

    title: str
    firing: bool | None
    key: str
    body: str
    all_clear: str


def site_result(site: str, runs: list[dict], jobs_of) -> SiteResult | None:
    """The result of the newest finished run that tested `site`, newest first; None if none of `runs` did.

    `runs` are e2e.yml runs, newest first. `jobs_of(run_id)` gives that run's jobs.
    A run tested the site if the site's job finished as passed or failed. A run
    whose unit tests failed, or that failed before any job tested (its plan job
    failed, or it did not start), tested no site, but the suite was broken:
    that is a failure at every site, since nothing could pass there either.
    """
    names = {pattern.format(site=site) for pattern in SITE_JOBS}
    for run in runs:
        if run.get("status") != "completed":
            continue
        jobs = jobs_of(run["id"])
        for job in jobs:
            if job["name"] in names and job["conclusion"] in PASSED | FAILED:
                passed = job["conclusion"] in PASSED
                why = f"job '{job['name']}' {job['conclusion']}"
                steps = job.get("steps") or []
                if any(st.get("name") == observed.STEP and st.get("conclusion") in FAILED for st in steps):
                    why += f": {observed.MESSAGE}, every live test skipped (not a board fault; e2e.observed)"
                return SiteResult(passed, run["id"], run["html_url"], run["created_at"], why)
        unit = next((j for j in jobs if j["name"] == UNIT_JOB), None)
        if unit is not None and unit["conclusion"] in FAILED:
            why = f"the unit tests {unit['conclusion']}, so no site was tested"
            return SiteResult(False, run["id"], run["html_url"], run["created_at"], why)
        # A run that failed before anything tested: the plan job failed (every
        # other job needs it), or the workflow did not start (startup_failure,
        # no jobs). Nothing could pass, at any site.
        tested = any(j["conclusion"] in PASSED | FAILED for j in jobs if j["name"] != PLAN_JOB)
        if run.get("conclusion") in FAILED and not tested:
            why = f"the run {run['conclusion']} before any test ran"
            plan = next((j for j in jobs if j["name"] == PLAN_JOB), None)
            steps = (plan or {}).get("steps") or []
            if any(st.get("name") == SELF_CANCEL_STEP and st.get("conclusion") in FAILED for st in steps):
                why += (
                    f": a run that was not due could not cancel itself (the plan job's step "
                    f"'{SELF_CANCEL_STEP}' failed); nothing was tested, the workflow needs fixing"
                )
            return SiteResult(False, run["id"], run["html_url"], run["created_at"], why)
    return None


def site_alarm(site: str, result: SiteResult | None) -> Alarm:
    title = site_title(site)
    if result is None:
        return Alarm(title, None, "", "", "")
    note = OUTSIDE_OPERATOR.get(site)
    body = (
        f"**The browser test failed at {site}** in run {result.run_id} (created {result.created_at}): "
        f"{result.why}.\n\n{result.run_url}\n\n"
        f"This issue closes itself when a run passes at {site} again. It is kept by "
        f"`.github/workflows/alarm.yml` (#33)."
    )
    if note:
        body += f"\n\n{note}"
    clear = f"The browser test passed at {site} in run {result.run_id} (created {result.created_at}): {result.run_url}"
    key = f"{result.created_at[:10]} {result.why}"
    return Alarm(title, not result.passed, key, body, clear)


def stale_alarm(newest_schedule: dict | None, now: datetime) -> Alarm:
    """Firing when the newest scheduled e2e.yml run was created more than STALE_AFTER ago, or there is none."""
    if newest_schedule is None:
        body = (
            f"**No scheduled run of `{WORKFLOW}` was found at all.** GitHub starts none of its "
            f"`schedule` slots, so nothing tests the sites unless someone starts a run by hand."
        )
        return Alarm(STALE_TITLE, True, "none", body + _stale_footer(), "")
    created = datetime.fromisoformat(newest_schedule["created_at"].replace("Z", "+00:00"))
    age = now - created
    hours = age.total_seconds() / 3600
    body = (
        f"**No scheduled run of `{WORKFLOW}` has started for {hours:.1f} hours.** The newest one is run "
        f"{newest_schedule['id']}, created {newest_schedule['created_at']}: {newest_schedule['html_url']}\n\n"
        f"The workflow is scheduled every 2 hours. GitHub drops and delays `schedule` slots (#16, #33); "
        f"while it starts none, nothing tests the sites unless someone starts a run by hand."
        + _stale_footer()
    )
    clear = (
        f"A scheduled run started again: run {newest_schedule['id']}, created "
        f"{newest_schedule['created_at']}: {newest_schedule['html_url']}"
    )
    return Alarm(STALE_TITLE, age > STALE_AFTER, str(newest_schedule["id"]), body, clear)


def _stale_footer() -> str:
    return (
        "\n\nThis issue closes itself when a scheduled run starts again. It is kept by "
        "`.github/workflows/alarm.yml` (#33), which runs on its own cron."
    )


def plan(alarm: Alarm, issue: dict | None, last_key: str | None) -> list[tuple[str, str]]:
    """What to do to the issue with this title: the newest one, open or closed, or None if there is none.

    Steps are ("create", body), ("reopen", ""), ("comment", body) and ("close", ""). A firing
    alarm reopens the issue it closed before, so each alarm has one issue and its history.
    """
    marked = f"{alarm.body}\n\n{MARK.format(key=alarm.key)}"
    if alarm.firing is None:
        return []
    is_open = issue is not None and issue["state"] == "open"
    if alarm.firing:
        if issue is None:
            return [("create", marked)]
        if not is_open:
            return [("reopen", ""), ("comment", f"Firing again.\n\n{marked}")]
        if last_key != alarm.key:
            return [("comment", f"Still failing.\n\n{marked}")]
        return []
    if not is_open:
        return []
    return [("comment", f"{alarm.all_clear}\n\n{MARK.format(key=alarm.key)}"), ("close", "")]


def last_key(texts: list[str]) -> str | None:
    """The key of the newest alarm mark among an issue's body and comments, oldest first."""
    start, end = MARK.split("{key}")
    for text in reversed(texts):
        at = text.rfind(start)
        if at >= 0:
            rest = text[at + len(start):]
            stop = rest.find(end)
            if stop >= 0:
                return rest[:stop]
    return None


def _gh(*args: str, payload: dict | None = None) -> object:
    out = subprocess.run(
        ["gh", "api", *args, *(["--input", "-"] if payload is not None else [])],
        input=json.dumps(payload) if payload is not None else None,
        capture_output=True,
        text=True,
    )
    if out.returncode != 0:
        # Fail loud: an alarm that cannot read or write must not look quiet.
        raise SystemExit(f"gh api {' '.join(args)} failed ({out.returncode}): {out.stderr.strip()}")
    return json.loads(out.stdout) if out.stdout.strip() else None


class GitHub:
    def __init__(self, repo: str):
        self.repo = repo

    def runs(self, event: str | None = None, per_page: int = RUNS_TO_READ) -> list[dict]:
        query = f"branch={BRANCH}&per_page={per_page}" + (f"&event={event}" if event else "")
        data = _gh(f"repos/{self.repo}/actions/workflows/{WORKFLOW}/runs?{query}")
        return sorted(data["workflow_runs"], key=lambda r: r["created_at"], reverse=True)

    def jobs(self, run_id: int) -> list[dict]:
        return _gh(f"repos/{self.repo}/actions/runs/{run_id}/jobs?per_page=100")["jobs"]

    def issue(self, title: str) -> dict | None:
        """The open issue with exactly this title, else the newest closed one, else None."""
        issues = _gh("--paginate", f"repos/{self.repo}/issues?state=all&per_page=100")
        found = [i for i in issues if "pull_request" not in i and i["title"] == title]
        opened = [i for i in found if i["state"] == "open"]
        if len(opened) > 1:
            raise SystemExit(f"{len(opened)} open issues are titled {title!r}: close all but one")
        if opened:
            return opened[0]
        return max(found, key=lambda i: i["number"]) if found else None

    def texts(self, issue: dict) -> list[str]:
        comments = _gh("--paginate", f"repos/{self.repo}/issues/{issue['number']}/comments?per_page=100")
        return [issue.get("body") or "", *[c.get("body") or "" for c in comments]]

    def apply(self, title: str, issue: dict | None, steps: list[tuple[str, str]]) -> str:
        done = []
        for step, body in steps:
            if step == "create":
                issue = _gh("-X", "POST", f"repos/{self.repo}/issues", payload={"title": title, "body": body})
                done.append(f"opened #{issue['number']}")
            elif step == "comment":
                _gh("-X", "POST", f"repos/{self.repo}/issues/{issue['number']}/comments", payload={"body": body})
                done.append(f"commented on #{issue['number']}")
            elif step == "reopen":
                _gh("-X", "PATCH", f"repos/{self.repo}/issues/{issue['number']}", payload={"state": "open"})
                done.append(f"reopened #{issue['number']}")
            elif step == "close":
                _gh("-X", "PATCH", f"repos/{self.repo}/issues/{issue['number']}",
                    payload={"state": "closed", "state_reason": "completed"})
                done.append(f"closed #{issue['number']}")
        return ", ".join(done) or "no change"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def main(argv: list[str]) -> int:
    dry_run = argv == ["--dry-run"]
    if argv and not dry_run:
        raise SystemExit("usage: python -m e2e.run_alarm [--dry-run]")
    gh = GitHub(os.environ["GITHUB_REPOSITORY"])
    now = _now()
    runs = gh.runs()
    cache: dict[int, list[dict]] = {}

    def jobs_of(run_id: int) -> list[dict]:
        if run_id not in cache:
            cache[run_id] = gh.jobs(run_id)
        return cache[run_id]

    scheduled = gh.runs(event="schedule", per_page=1)
    alarms = [site_alarm(site, site_result(site, runs, jobs_of)) for site in SITES]
    alarms.append(stale_alarm(scheduled[0] if scheduled else None, now))
    lines = []
    for alarm in alarms:
        issue = gh.issue(alarm.title)
        key = last_key(gh.texts(issue)) if issue else None
        state = {True: "FIRING", False: "quiet", None: "no result found"}[alarm.firing]
        steps = plan(alarm, issue, key)
        if dry_run:
            done = ", ".join(step for step, _ in steps) or "no change"
            done = f"would: {done} (issue {'#' + str(issue['number']) + ' ' + issue['state'] if issue else 'none'})"
        else:
            done = gh.apply(alarm.title, issue, steps)
        lines.append(f"- {alarm.title}: {state}; {done}")
    report = "## Browser test alarms\n\n" + "\n".join(lines) + "\n"
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(report)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
