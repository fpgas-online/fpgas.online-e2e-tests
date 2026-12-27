"""Which sites should this scheduled run test, and which has a recent scheduled run already tested? (#16, #121)

GitHub drops and delays `schedule` slots: the six-hourly cron ran about every
second slot, with gaps up to 19 hours (issue #16), and about one in five of the
two-hourly slots started (issue #87). The workflow is therefore scheduled four
times an hour, and a scheduled run tests a site only when no scheduled run tested
that site in the last MIN_GAP. A dropped slot costs about 15 minutes, but GitHub drops
slots in runs (#87), so more slots narrow the gaps without bounding them. A dispatched
run always tests every site. The workflow lets one scheduled run go at a time, so two
slots cannot both decide to test (#87).

Each site has its own clock (#121): a site counts as tested in a run when its own job,
`shared (<site>)`, ran there, whether it passed or failed. A site whose deploy hold could
not be read counts too: its job "When a site's deploy hold cannot be read" failed for it,
and that failure is its result, so the hold is read again, and the run fails again, only
at the next due slot, not at every slot. A site that a deploy held, or whose job was
cancelled while it waited for the site's lock, was not tested, so it stays due at the next
slot, and the other site's test does not reset its clock. A site that fails at every start
is still tested once per MIN_GAP, no more: its failure is its test.

Each run also names the six-hourly slot it serves (00, 06, 12, 18 UTC), so a
gap shows in the run summaries, not only by listing runs.

usage (in the workflow's plan job, with GH_TOKEN, GITHUB_REPOSITORY,
GITHUB_RUN_ID and GITHUB_EVENT_NAME set):
    python -m e2e.schedule_due
prints `due=true|false`, `sites=<JSON list of the due sites>`, `slot=<ISO time>` and
`reason=<one line>` for $GITHUB_OUTPUT, and writes the reasons to $GITHUB_STEP_SUMMARY.

GitHub API calls per scheduled start: two (this run, and the list of scheduled runs in the
window), then one per earlier run read, newest first, until every site's last test is found.
At most MAX_RUNS_READ runs are read: the cron's slots in the window, and this run. A list with
more (GitHub creating runs off the cron's grid) stops the run rather than reading on.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

from e2e.sites import SITES

MIN_GAP = timedelta(hours=4, minutes=30)
# The scheduled runs read: those created in the last MIN_GAP and this much more, as start and creation differ.
LOOK_BACK = timedelta(hours=1)
SLOT = timedelta(hours=6)
# e2e.yml's cron, "7,22,37,52 * * * *": four scheduled runs an hour at most.
SLOTS_PER_HOUR = 4
# The most scheduled runs the cron can create in the window read; one more is this run.
MAX_RUNS_READ = math.ceil((MIN_GAP + LOOK_BACK) / timedelta(hours=1) * SLOTS_PER_HOUR) + 1
# A site's own job in a run: the matrix job of e2e.yml's `shared`, which GitHub names "shared (<site>)".
SITE_JOB = "shared ({site})"
# The job that fails for a site whose deploy hold could not be read (e2e.yml `unreadable`, #68): that site's result
# in the run, a failure. e2e.run_alarm.UNREADABLE_JOB, copied: the plan job runs this with the runner's bare python3.
UNREADABLE_JOB = "When a site's deploy hold cannot be read: not tested ({site})"
# Conclusions that mean the site's job did not test. None (still queued or
# running) counts as testing: that run is under way.
NOT_TESTED = {"skipped", "cancelled"}


def slot_of(now: datetime) -> datetime:
    """The six-hourly slot (00/06/12/18 UTC) nearest this time: GitHub starts runs early as well as late."""
    day = now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return day + SLOT * round((now - day) / SLOT)


def decide(now: datetime, last_tested: datetime | None) -> tuple[bool, str]:
    """(due, reason) for one site, from when the last scheduled run that tested it started."""
    if last_tested is None:
        return True, f"no scheduled run that tested it started in the last {MIN_GAP + LOOK_BACK}"
    age = now - last_tested
    if age >= MIN_GAP:
        return True, f"the last scheduled run that tested it started {age} ago (>= {MIN_GAP})"
    return False, f"the last scheduled run that tested it started {age} ago (< {MIN_GAP}); skipping"


def decide_sites(now: datetime, last: dict[str, datetime | None]) -> tuple[list[str], str]:
    """(the due sites, in SITES order; one line naming each site's answer and why)."""
    answers = {site: decide(now, last.get(site)) for site in SITES}
    due = [site for site, (is_due, _) in answers.items() if is_due]
    return due, "; ".join(f"{site}: {'due' if d else 'not due'}, {why}" for site, (d, why) in answers.items())


def tested_sites(jobs: list[dict]) -> set[str]:
    """The sites a run tested: those whose own job ran there, passed or failed (or is still under way), and those
    whose hold could not be read, whose unreadable job is their result."""
    return {
        site
        for site in SITES
        for j in jobs
        if j["name"] in (SITE_JOB.format(site=site), UNREADABLE_JOB.format(site=site))
        and j["conclusion"] not in NOT_TESTED
    }


def last_tested_by_site(runs, sites=tuple(SITES)) -> dict[str, datetime | None]:
    """Each site's newest test, from (start, jobs) pairs read newest first; `jobs` may be a callable that reads them.

    Stops reading as soon as every site is found, so a caller that reads jobs lazily reads no more runs than needed."""
    last: dict[str, datetime | None] = {site: None for site in sites}
    for start, jobs in runs:
        for site in tested_sites(jobs() if callable(jobs) else jobs):
            if site in last and last[site] is None:
                last[site] = start
        if all(last.values()):
            break
    return last


def _gh(path: str) -> dict:
    out = subprocess.run(["gh", "api", path], capture_output=True, text=True)
    if out.returncode != 0:
        # Fail loud: a wrong answer here either skips a due run or doubles the load.
        raise SystemExit(f"gh api {path} failed ({out.returncode}): {out.stderr.strip()}")
    return json.loads(out.stdout)


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def last_tested_starts(repo: str, this_run: int, now: datetime | None = None) -> dict[str, datetime | None]:
    """Each site's newest test among the earlier scheduled runs created in the last MIN_GAP + LOOK_BACK; None for a
    site none of them tested. Reading by time, not by a count of runs: with four slots an hour, a fixed number of runs
    may all be runs that did not test (#87). A list longer than MAX_RUNS_READ stops the run: it holds more runs than
    the cron's slots, and a wrong answer either skips a due site or doubles the load."""
    now = now or datetime.now(timezone.utc)
    since = (now - MIN_GAP - LOOK_BACK).strftime("%Y-%m-%dT%H:%M:%SZ")
    run = _gh(f"repos/{repo}/actions/runs/{this_run}")
    runs = _gh(
        f"repos/{repo}/actions/workflows/{run['workflow_id']}/runs?event=schedule&created=%3E%3D{since}&per_page=100"
    )
    listed = runs["workflow_runs"]
    if runs.get("total_count", 0) > len(listed):
        raise SystemExit(
            f"{runs['total_count']} scheduled runs were created since {since}, more than one page "
            f"({len(listed)}): each site's newest test cannot be found for certain"
        )
    if len(listed) > MAX_RUNS_READ:
        raise SystemExit(
            f"{len(listed)} scheduled runs were created since {since}, more than the cron's slots "
            f"({MAX_RUNS_READ}): not reading a job list for each"
        )
    earlier = sorted(
        (r for r in listed if r["id"] != this_run), key=lambda r: r["run_started_at"] or r["created_at"], reverse=True
    )
    pairs = (
        (
            _parse(r["run_started_at"] or r["created_at"]),
            lambda r=r: _gh(f"repos/{repo}/actions/runs/{r['id']}/jobs?per_page=100")["jobs"],
        )
        for r in earlier
    )
    return last_tested_by_site(pairs)


def main() -> int:
    now = datetime.now(timezone.utc)
    slot = slot_of(now)
    if os.environ.get("GITHUB_EVENT_NAME") != "schedule":
        sites, reason = list(SITES), f"{os.environ.get('GITHUB_EVENT_NAME') or 'manual'} run: always tests"
    else:
        last = last_tested_starts(os.environ["GITHUB_REPOSITORY"], int(os.environ["GITHUB_RUN_ID"]), now)
        sites, reason = decide_sites(now, last)
    print(f"due={'true' if sites else 'false'}")
    print(f"sites={json.dumps(sites)}")
    print(f"slot={slot.isoformat()}")
    # One line, for the not-due job's name and summary (#55): a run that tests nothing says why.
    print("reason=" + " ".join(reason.split()))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(
                f"## Schedule\n\n- slot served: **{slot:%Y-%m-%d %H:%M} UTC**\n"
                f"- {'testing ' + ', '.join(sites) if sites else 'not testing'}\n"
                + "".join(f"- {part}\n" for part in reason.split("; "))
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
