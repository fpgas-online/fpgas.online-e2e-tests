"""Alarm issues for the browser test: one per site, and one for a schedule that stopped (#33).

The browser test was silent twice in one week and nobody knew: four days of
failed runs, then 18 hours (15 Dec 11:10Z to 16 Dec 05:33Z) in which GitHub
started none of the two-hourly `schedule` slots (#33). This module runs from its own workflow
(`.github/workflows/alarm.yml`) on its own cron, so it does not depend on the
`schedule` of `e2e.yml` that it watches, and also when a run it watches completes
(workflow_run, issue 87). Each time it reads the runs of
`e2e.yml` from the Actions API and keeps these issues true:

* "<site>: the browser test failed", one per site: open while the newest run
  that tested the site failed there; closed when a run passes there again.
  A site's result is that site's own job, so one site failing neither hides
  a failure at the other nor keeps the other's issue open.
* "<site>: not tested for 24 hours", one per site (#66): open while no run in the
  last 24 hours tested the site and a deploy hold kept it from being tested at
  one of them; closed when a run tests it again.
* "daily full run: failed" (issue 96): open while the newest run of `daily-full.yml` that tested failed;
  closed when one passes. A day with no idle board, or a deploy hold, is no result.
* "daily full run: not tested for 48 hours": open while no run of `daily-full.yml` created in the last 48 hours
  tested a board, however that came about: GitHub dropping its schedule (#87), a hold, busy boards. Quiet in the
  workflow's first 48 hours.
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
from e2e.daily_full import NOT_TESTED_STEP
from e2e.deploy_hold import SIMULATED, SIMULATED_UNREADABLE
from e2e.site import SITES

WORKFLOW = "e2e.yml"
# GitHub started this repository's then two-hourly schedule far less often: of the 99
# gaps between scheduled runs from 5 Nov to 16 Dec 2026, 82 were over 6 hours,
# 18 over 12, 7 over 18 and 2 over 24 (25.3 h and 34.8 h). An alarm that is
# nearly always open is noise, so the alarm is for a schedule that has died,
# not for one that is late: 24 hours.
STALE_AFTER = timedelta(hours=24)
# Only runs of the default branch count: a dispatch on a work branch tests that
# branch's code, not the sites.
BRANCH = "main"
# How far back to look for the newest run that tested each site: one page, the API's most. The schedule has four slots
# an hour, most of them not due (#87), so 40 runs could be as little as 10 hours of runs and miss a site's newest test;
# 100 is 25 hours even if GitHub started every slot.
RUNS_TO_READ = 100
# Job names per site in e2e.yml: the suite's matrix job and the audit's.
SITE_JOBS = ("shared ({site})", "audit ({site})")
UNIT_JOB = "unit"
PLAN_JOB = "plan"
# The job that runs only when a scheduled run is not due (#55). It tests nothing.
NOT_DUE_JOB = "When not due: nothing tested"
# The job that names a site a deploy held, so that the run did not test it (#66). GitHub adds the site.
HELD_JOB = "When a deploy holds a site: not tested ({site})"
HELD_PREFIX = HELD_JOB.split(" ({site})")[0]
# The job that fails for a site whose deploy hold could not be read, so the run did not test it (#68).
UNREADABLE_JOB = "When a site's deploy hold cannot be read: not tested ({site})"

# A site that no run has tested for this long, while a deploy held it at a run in that time, has its own alarm:
# a hold ends by itself, so one that keeps a site untested this long is a fault (#66).
UNTESTED_AFTER = timedelta(hours=24)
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

# The name of a dispatched run with simulate_hold_at (e2e.yml's run-name), its display_title in the API (#66).
SIMULATED_RUN = "e2e (SIMULATED deploy hold at {site})"
# The same with simulate_unreadable_hold_at (#68).
SIMULATED_UNREADABLE_RUN = "e2e (SIMULATED unreadable deploy hold at {site})"


def _site_in_name(run: dict, pattern: str) -> str | None:
    title = run.get("display_title") or ""
    prefix, suffix = pattern.split("{site}")
    if title.startswith(prefix) and title.endswith(suffix):
        return title[len(prefix):-len(suffix)] or None
    return None


def simulated_at(run: dict) -> str | None:
    """The site a dispatched run simulated a deploy hold at, from its name; None for any other run."""
    return _site_in_name(run, SIMULATED_RUN)


def simulated_unreadable_at(run: dict) -> str | None:
    """The site a dispatched run simulated an unreadable deploy hold at, from its name; None for any other run."""
    return _site_in_name(run, SIMULATED_UNREADABLE_RUN)


def unreadable_kind(job: dict, site: str, run: dict | None = None) -> tuple[str, str] | None:
    """("real" or "simulated", the step's words) when `job` is the failed unreadable-hold job of `site` (#68).

    A dispatch with simulate_unreadable_hold_at says so in the run's name and in the job's step ("<site>: SIMULATED
    unreadable ..."); either marks it, and a simulated one is no result at that site.
    """
    if job.get("name") != UNREADABLE_JOB.format(site=site) or job.get("conclusion") not in FAILED:
        return None
    steps = [st.get("name", "") for st in job.get("steps") or []]
    words = next((st for st in steps if st.startswith(f"{site}: ")), "no step named why")
    named = run is not None and simulated_unreadable_at(run) == site
    if named or words.startswith(f"{site}: {SIMULATED_UNREADABLE}"):
        return "simulated", words
    return "real", words


def held_kind(job: dict, site: str, run: dict | None = None) -> str | None:
    """"real" or "simulated" when `job` is the held job of `site` that ran, else None (#66).

    A dispatch with simulate_hold_at says so in the run's name (simulated_at) and in its held job's step
    ("<site>: SIMULATED hold, ...", e2e.deploy_hold); either marks it. That is no deploy, so the untested alarm
    does not count it.
    """
    if job.get("name") != HELD_JOB.format(site=site) or job.get("conclusion") not in PASSED | FAILED:
        return None
    if run is not None and simulated_at(run) == site:
        return "simulated"
    steps = [st.get("name", "") for st in job.get("steps") or []]
    return "simulated" if any(st.startswith(f"{site}: {SIMULATED}") for st in steps) else "real"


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
    # The site was not tested because its deploy hold could not be read (#68), not because a test failed there.
    unreadable: bool = False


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
    failed, or it did not start, or only its not-due job ran and failed, #55), tested no
    site, but the suite was broken:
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
        unread = next((k for j in jobs if (k := unreadable_kind(j, site, run))), None)
        if unread is not None and unread[0] == "real":
            return SiteResult(False, run["id"], run["html_url"], run["created_at"], unread[1], unreadable=True)
        unit = next((j for j in jobs if j["name"] == UNIT_JOB), None)
        if unit is not None and unit["conclusion"] in FAILED:
            why = f"the unit tests {unit['conclusion']}, so no site was tested"
            return SiteResult(False, run["id"], run["html_url"], run["created_at"], why)
        if unread is not None:
            # A dispatch that showed the unreadable path: no result at this site (#68). After the unit check, as for
            # a simulated hold: broken unit tests are a failure at every site, the simulated one too.
            continue
        # A run that failed before anything tested: the plan job failed (every
        # other job needs it), or the workflow did not start (startup_failure,
        # no jobs). Nothing could pass, at any site.
        tested = any(
            j["conclusion"] in PASSED | FAILED
            for j in jobs
            # An unreadable-hold job counts as run: the plan worked, and that job's failure is its own site's
            # (found above), not a failure before any test at another site (#68).
            if j["name"] not in (PLAN_JOB, NOT_DUE_JOB) and not j["name"].startswith(HELD_PREFIX)
        )
        if run.get("conclusion") in FAILED and not tested:
            if simulated_at(run) or simulated_unreadable_at(run):
                # A dispatch that simulated a hold and failed before any test: most likely the plan refused
                # the simulation (e2e.deploy_hold.BadSimulation), a wrong input, not a site's fault (#66). It
                # also passes over a real plan failure in such a run (another site's hold unreadable, or a
                # startup failure); the next scheduled run meets the same fault with no simulation, and says so.
                continue
            why = f"the run {run['conclusion']} before any test ran"
            return SiteResult(False, run["id"], run["html_url"], run["created_at"], why)
    return None


def _sentence(words: str) -> str:
    """`words` ended by one full stop, keeping a "..." that marks words cut short."""
    return words if words.endswith(".") else words + "."


def site_alarm(site: str, result: SiteResult | None) -> Alarm:
    title = site_title(site)
    if result is None:
        return Alarm(title, None, "", "", "")
    note = OUTSIDE_OPERATOR.get(site)
    if result.unreadable:
        # Not a test that failed: the site's hold address gave no hold that can be read (#68).
        head = (
            f"**{site} was not tested: its deploy hold could not be read** in run {result.run_id} "
            f"(created {result.created_at}). No test ran at {site}'s boards. {_sentence(result.why)}\n\n"
            f"A hold that cannot be read is never taken as \"not held\", so {site} is not tested until "
            f"{site}'s /fleet/deploy-hold.json answers again. This says nothing about the other site: "
            f"its own issue has its own result."
        )
    else:
        head = (
            f"**The browser test failed at {site}** in run {result.run_id} (created {result.created_at}): "
            f"{result.why}."
        )
    body = (
        f"{head}\n\n{result.run_url}\n\n"
        f"This issue closes itself when a run passes at {site} again. It is kept by "
        f"`.github/workflows/alarm.yml` (#33)."
    )
    if note:
        body += f"\n\n{note}"
    clear = f"The browser test passed at {site} in run {result.run_id} (created {result.created_at}): {result.run_url}"
    key = f"{result.created_at[:10]} {result.why}"
    return Alarm(title, not result.passed, key, body, clear)


def untested_title(site: str) -> str:
    return f"{site}: not tested for {int(UNTESTED_AFTER.total_seconds() // 3600)} hours"


def untested_alarm(site: str, runs: list[dict], jobs_of, now: datetime) -> Alarm:
    """Firing when no run created in the last UNTESTED_AFTER tested `site` and a deploy held it at one of them (#66).

    Quiet when a run in that time tested it. None (nothing to say) when none tested it and none was held there:
    a schedule that stopped is the stale alarm's, a failure the site alarm's.
    """
    title = untested_title(site)
    tested_names = {pattern.format(site=site) for pattern in SITE_JOBS}
    held_name = HELD_JOB.format(site=site)
    since = now - UNTESTED_AFTER
    held, tested = [], None
    for run in runs:
        if run.get("status") != "completed":
            continue
        jobs = jobs_of(run["id"])
        if any(j["name"] in tested_names and j["conclusion"] in PASSED | FAILED for j in jobs):
            tested = run
            break
        created = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
        if created >= since and any(held_kind(j, site, run) == "real" for j in jobs):
            held.append(run)
    footer = (
        f"\n\nThis issue closes itself when a run tests {site} again. It is kept by "
        f"`.github/workflows/alarm.yml` (#66)."
    )
    if tested is not None:
        tested_at = datetime.fromisoformat(tested["created_at"].replace("Z", "+00:00"))
        if tested_at >= since:
            clear = f"{site} was tested again in run {tested['id']} (created {tested['created_at']}): "
            clear += tested["html_url"]
            return Alarm(title, False, str(tested["id"]), "", clear)
    if not held:
        return Alarm(title, None, "", "", "")
    newest = (
        f"The newest run that tested it is run {tested['id']}, created {tested['created_at']}: {tested['html_url']}"
        if tested is not None
        else f"None of the newest {RUNS_TO_READ} runs tested it."
    )
    listed = "\n".join(f"- run {r['id']} (created {r['created_at']}): {r['html_url']}" for r in held)
    body = (
        f"**No run in the last {int(UNTESTED_AFTER.total_seconds() // 3600)} hours tested {site}, and a deploy "
        f"hold kept it from being tested in at least one of them.** {newest}\n\n"
        f"The runs in that time that the site's deploy hold kept from testing it (job \"{held_name}\"):\n\n{listed}\n\n"
        f"If these are few, GitHub's gaps between scheduled runs may account for the rest of the time (#38).\n\n"
        f"The hold ends by itself (fpgas.online-site #277): one that does not end is a stuck root update or a wrong "
        f"marker, which the fleet watchdog alarms on too. Read {site}'s /fleet/deploy-hold.json."
        + footer
    )
    if site in OUTSIDE_OPERATOR:
        body += f"\n\n{OUTSIDE_OPERATOR[site]}"
    return Alarm(title, True, f"{now:%Y-%m-%d}", body, "")


DAILY_WORKFLOW = "daily-full.yml"
DAILY_JOB = "daily full run (welland)"
DAILY_UNREADABLE_JOB = "When welland's deploy hold cannot be read: not tested"
DAILY_UNTESTED_AFTER = timedelta(hours=48)
DAILY_FAILED_TITLE = "daily full run: failed"
DAILY_UNTESTED_TITLE = f"daily full run: not tested for {int(DAILY_UNTESTED_AFTER.total_seconds() // 3600)} hours"


def daily_outcome(run: dict, jobs: list[dict]) -> tuple[str, str] | None:
    """("passed" | "failed" | "untested", why) for a finished daily-full.yml run; None while it is not finished.

    Tested means the daily job ran the suite on a board: it passed or failed, and its NOT_TESTED_STEP did not run.
    A run that failed before that job (its plan, a hold that cannot be read, a startup failure) is a failure: the
    day's run could not test.
    """
    if run.get("status") != "completed":
        return None
    daily = next((j for j in jobs if j.get("name") == DAILY_JOB), None)
    if daily is not None and daily.get("conclusion") in PASSED | FAILED:
        steps = daily.get("steps") or []
        if any(st.get("name") == NOT_TESTED_STEP and st.get("conclusion") in PASSED for st in steps):
            return "untested", "the Reset and the load did not both run (a visitor on every board, or a deploy began)"
        why = f"job '{DAILY_JOB}' {daily['conclusion']}"
        if any(st.get("name") == observed.STEP and st.get("conclusion") in FAILED for st in steps):
            why += f": {observed.MESSAGE}, every live test skipped"
        return ("passed" if daily["conclusion"] in PASSED else "failed"), why
    unread = next((j for j in jobs if j.get("name") == DAILY_UNREADABLE_JOB and j.get("conclusion") in FAILED), None)
    if unread is not None:
        return "failed", "welland's deploy hold could not be read, so nothing was tested"
    if run.get("conclusion") in FAILED:
        return "failed", f"the run {run['conclusion']} before the suite ran"
    return "untested", "a deploy held welland, or the daily job did not run"


def daily_failed_alarm(runs: list[dict], jobs_of) -> Alarm:
    """Firing while the newest daily run that tested (or could not, through a fault) failed; quiet when it passed."""
    for run in runs:
        got = daily_outcome(run, jobs_of(run["id"]))
        if got is None or got[0] == "untested":
            continue
        state, why = got
        body = (
            f"**The daily full run failed at welland** in run {run['id']} (created {run['created_at']}): {why}.\n\n"
            f"{run['html_url']}\n\nThis issue closes itself when a daily run passes. It is kept by "
            f"`.github/workflows/alarm.yml` (issue 96)."
        )
        clear = f"The daily full run passed in run {run['id']} (created {run['created_at']}): {run['html_url']}"
        return Alarm(DAILY_FAILED_TITLE, state == "failed", f"{run['created_at'][:10]} {why}", body, clear)
    return Alarm(DAILY_FAILED_TITLE, None, "", "", "")


def daily_untested_alarm(runs: list[dict], jobs_of, now: datetime, workflow_created: datetime | None) -> Alarm:
    """Firing while no daily run created in the last DAILY_UNTESTED_AFTER tested a board; None in the workflow's
    first DAILY_UNTESTED_AFTER (or when its age is unknown), so a new workflow does not fire before its first run."""
    since = now - DAILY_UNTESTED_AFTER
    if workflow_created is None or workflow_created > since:
        return Alarm(DAILY_UNTESTED_TITLE, None, "", "", "")
    hours = int(DAILY_UNTESTED_AFTER.total_seconds() // 3600)
    seen, under_way = [], False
    for run in runs:
        created = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
        if created < since:
            break  # newest first: the rest are older than the window
        got = daily_outcome(run, jobs_of(run["id"]))
        if got is None:
            under_way = True  # a run is still going: it may test, so nothing is said until it ends
            continue
        if got[0] in ("passed", "failed"):
            clear = f"A daily run tested a board again: run {run['id']} (created {run['created_at']}): "
            clear += run["html_url"]
            return Alarm(DAILY_UNTESTED_TITLE, False, str(run["id"]), "", clear)
        seen.append(f"- run {run['id']} (created {run['created_at']}): {got[1]}: {run['html_url']}")
    if under_way:
        return Alarm(DAILY_UNTESTED_TITLE, None, "", "", "")
    listed = "\n".join(seen) or "- none: GitHub started no run of the workflow in that time (#87)"
    body = (
        f"**No daily full run tested a board in the last {hours} hours.** The Reset and the Acorn load are tested "
        f"by nothing else on a schedule. The runs in that time:\n\n{listed}\n\n"
        f"This issue closes itself when a daily run tests a board. It is kept by `.github/workflows/alarm.yml` "
        f"(issue 96)."
    )
    return Alarm(DAILY_UNTESTED_TITLE, True, f"{now:%Y-%m-%d}", body, "")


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
        f"The workflow is scheduled four times an hour. GitHub drops and delays `schedule` slots (#16, #33, #87); "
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


def alarm_titles() -> list[str]:
    """Every alarm's title, in the order a run keeps them."""
    return [*map(site_title, SITES), *map(untested_title, SITES), STALE_TITLE, DAILY_FAILED_TITLE,
            DAILY_UNTESTED_TITLE]


def check_titles(titles: list[str]) -> None:
    """The issue list is read once a run, before any write: right only while no two alarms share a title."""
    shared = sorted({t for t in titles if titles.count(t) > 1})
    if shared:
        raise SystemExit(f"alarms share a title, so one would plan from a list another changed: {shared}")


def find_issue(issues: list[dict], title: str) -> dict | None:
    """The open issue with exactly this title, else the newest closed one, else None.

    The list is read once, before any alarm is kept: each alarm's title is its own (test_run_alarm), so no write
    of one alarm changes what another finds in it.
    """
    found = [i for i in issues if "pull_request" not in i and i["title"] == title]
    opened = [i for i in found if i["state"] == "open"]
    if len(opened) > 1:
        raise SystemExit(f"{len(opened)} open issues are titled {title!r}: close all but one")
    if opened:
        return opened[0]
    return max(found, key=lambda i: i["number"]) if found else None


# Requests made to GitHub's API this run, each page of a paginated read counted (as PR 156 counted them), and a
# failed call as one: the report says them, so a run's cost is read from its own log (issue 161). Only a count.
REQUESTS = {"read": 0, "write": 0}


def requests_line() -> str:
    read, write = REQUESTS["read"], REQUESTS["write"]
    return f"GitHub API requests this run: {read + write} ({read} reads, {write} writes; each page of a list counted)"


def _gh(*args: str, payload: dict | None = None) -> object:
    paginated = "--paginate" in args
    kind = "write" if "-X" in args else "read"  # every -X call here is a POST or a PATCH
    out = subprocess.run(
        ["gh", "api", *args, *(["--slurp"] if paginated else []), *(["--input", "-"] if payload is not None else [])],
        input=json.dumps(payload) if payload is not None else None,
        capture_output=True,
        text=True,
    )
    if out.returncode != 0:
        REQUESTS[kind] += 1
        # Fail loud: an alarm that cannot read or write must not look quiet.
        raise SystemExit(f"gh api {' '.join(args)} failed ({out.returncode}): {out.stderr.strip()}")
    data = json.loads(out.stdout) if out.stdout.strip() else None
    if not paginated:
        REQUESTS[kind] += 1
        return data
    # --slurp: one JSON array per page, so the pages can be counted; every list read here is a list of items
    if not isinstance(data, list) or not data or not all(isinstance(page, list) for page in data):
        REQUESTS[kind] += 1
        raise SystemExit(f"gh api {' '.join(args)} gave no list of pages: {out.stdout[:200]!r}")
    REQUESTS[kind] += len(data)
    return [item for page in data for item in page]


class GitHub:
    def __init__(self, repo: str):
        self.repo = repo

    def runs(self, event: str | None = None, per_page: int = RUNS_TO_READ, workflow: str = WORKFLOW) -> list[dict]:
        query = f"branch={BRANCH}&per_page={per_page}" + (f"&event={event}" if event else "")
        data = _gh(f"repos/{self.repo}/actions/workflows/{workflow}/runs?{query}")
        return sorted(data["workflow_runs"], key=lambda r: r["created_at"], reverse=True)

    def created(self, workflow: str) -> datetime:
        """When the workflow was added to the repository."""
        data = _gh(f"repos/{self.repo}/actions/workflows/{workflow}")
        return datetime.fromisoformat(data["created_at"].replace("Z", "+00:00"))

    def jobs(self, run_id: int) -> list[dict]:
        return _gh(f"repos/{self.repo}/actions/runs/{run_id}/jobs?per_page=100")["jobs"]

    def issues(self) -> list[dict]:
        """Every issue and pull request in the repository, open or closed: read once a run (issue 150)."""
        return _gh("--paginate", f"repos/{self.repo}/issues?state=all&per_page=100")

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
    check_titles(alarm_titles())  # before any read or write
    REQUESTS.update(read=0, write=0)
    gh = GitHub(os.environ["GITHUB_REPOSITORY"])
    now = _now()
    runs = gh.runs()
    cache: dict[int, list[dict]] = {}

    def jobs_of(run_id: int) -> list[dict]:
        if run_id not in cache:
            cache[run_id] = gh.jobs(run_id)
        return cache[run_id]

    scheduled = gh.runs(event="schedule", per_page=1)
    issues = gh.issues()
    alarms = [site_alarm(site, site_result(site, runs, jobs_of)) for site in SITES]
    alarms.extend(untested_alarm(site, runs, jobs_of, now) for site in SITES)
    alarms.append(stale_alarm(scheduled[0] if scheduled else None, now))
    check_titles([alarm.title for alarm in alarms])  # the alarms built, not only the list: before their first write
    lines = [_keep(gh, alarm, issues, dry_run) for alarm in alarms]
    # The daily full run's alarms after e2e.yml's are written, so that a fault reading daily-full.yml never keeps
    # e2e.yml's alarms from being true; it still fails this run, loud (issue 96).
    failed = ""
    try:
        daily_runs = gh.runs(per_page=10, workflow=DAILY_WORKFLOW)
        daily = [daily_failed_alarm(daily_runs, jobs_of),
                 daily_untested_alarm(daily_runs, jobs_of, now, gh.created(DAILY_WORKFLOW))]
        check_titles([alarm.title for alarm in [*alarms, *daily]])  # every alarm built: before the daily's first write
        lines += [_keep(gh, alarm, issues, dry_run) for alarm in daily]
    except SystemExit as exc:
        failed = f"the daily full run's alarms could not be kept: {exc}"
        lines.append(f"- {failed}")
    # after the alarms' lines, as its own paragraph: not an alarm, so not a "- " line
    report = "## Browser test alarms\n\n" + "\n".join(lines) + "\n\n" + requests_line() + "\n"
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(report)
    if failed:
        print(f"::error title=Daily full run alarms::{failed}", file=sys.stderr)
        return 1
    return 0


def _keep(gh: "GitHub", alarm: Alarm, issues: list[dict], dry_run: bool) -> str:
    """Open, update or close the alarm's issue (or say what would be done): one line for the report."""
    if alarm.title not in alarm_titles():
        raise SystemExit(f"an alarm not in alarm_titles(), so not checked against the others: {alarm.title!r}")
    issue = find_issue(issues, alarm.title)
    key = last_key(gh.texts(issue)) if issue else None
    state = {True: "FIRING", False: "quiet", None: "no result found"}[alarm.firing]
    steps = plan(alarm, issue, key)
    if dry_run:
        done = ", ".join(step for step, _ in steps) or "no change"
        done = f"would: {done} (issue {'#' + str(issue['number']) + ' ' + issue['state'] if issue else 'none'})"
    else:
        done = gh.apply(alarm.title, issue, steps)
    return f"- {alarm.title}: {state}; {done}"


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
