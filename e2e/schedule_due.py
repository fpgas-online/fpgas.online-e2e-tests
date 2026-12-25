"""Should this scheduled run test, or has a recent scheduled run already done so? (#16)

GitHub drops and delays `schedule` slots: the six-hourly cron ran about every
second slot, with gaps up to 19 hours (issue #16), and about one in five of the
two-hourly slots started (issue #87). The workflow is therefore scheduled four
times an hour, and a scheduled run tests only when no scheduled run that tested
started in the last MIN_GAP. A dropped slot costs about 15 minutes, but GitHub drops
slots in runs (#87), so more slots narrow the gaps without bounding them. A dispatched
run always tests. The workflow lets one scheduled run go at a time, so two
slots cannot both decide to test (#87).

Each run also names the six-hourly slot it serves (00, 06, 12, 18 UTC), so a
gap shows in the run summaries, not only by listing runs.

usage (in the workflow's plan job, with GH_TOKEN, GITHUB_REPOSITORY,
GITHUB_RUN_ID and GITHUB_EVENT_NAME set):
    python -m e2e.schedule_due
prints `due=true|false`, `slot=<ISO time>` and `reason=<one line>` for
$GITHUB_OUTPUT, and writes the reason to $GITHUB_STEP_SUMMARY.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

MIN_GAP = timedelta(hours=4, minutes=30)
# The scheduled runs read: those created in the last MIN_GAP and this much more, as start and creation differ.
LOOK_BACK = timedelta(hours=1)
SLOT = timedelta(hours=6)
# A job that runs only when the run tests (it is skipped otherwise).
TESTING_JOB = "unit"
# Conclusions that mean the testing job did not test. None (still queued or
# running) counts as testing: that run is under way.
NOT_TESTED = {"skipped", "cancelled"}


def slot_of(now: datetime) -> datetime:
    """The six-hourly slot (00/06/12/18 UTC) nearest this time: GitHub starts runs early as well as late."""
    day = now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return day + SLOT * round((now - day) / SLOT)


def decide(now: datetime, last_tested: datetime | None) -> tuple[bool, str]:
    """(due, reason) for a scheduled run, from when the last scheduled run that tested started."""
    if last_tested is None:
        return True, f"no scheduled run that tested started in the last {MIN_GAP + LOOK_BACK}"
    age = now - last_tested
    if age >= MIN_GAP:
        return True, f"the last scheduled run that tested started {age} ago (>= {MIN_GAP})"
    return False, f"the last scheduled run that tested started {age} ago (< {MIN_GAP}); skipping"


def _gh(path: str) -> dict:
    out = subprocess.run(["gh", "api", path], capture_output=True, text=True)
    if out.returncode != 0:
        # Fail loud: a wrong answer here either skips a due run or doubles the load.
        raise SystemExit(f"gh api {path} failed ({out.returncode}): {out.stderr.strip()}")
    return json.loads(out.stdout)


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def last_tested_start(repo: str, this_run: int, now: datetime | None = None) -> datetime | None:
    """Start of the newest earlier scheduled run whose testing job did not skip, among those created in the last
    MIN_GAP + LOOK_BACK; None if none of them did. Reading by time, not by a count of runs: with four slots an hour, a
    fixed number of runs may all be runs that did not test (#87). A page that does not hold every run of that time
    stops the run, as a wrong answer either skips a due run or doubles the load."""
    now = now or datetime.now(timezone.utc)
    since = (now - MIN_GAP - LOOK_BACK).strftime("%Y-%m-%dT%H:%M:%SZ")
    run = _gh(f"repos/{repo}/actions/runs/{this_run}")
    runs = _gh(f"repos/{repo}/actions/workflows/{run['workflow_id']}/runs?event=schedule&created=%3E%3D{since}"
               f"&per_page=100")
    if runs.get("total_count", 0) > len(runs["workflow_runs"]):
        raise SystemExit(f"{runs['total_count']} scheduled runs were created since {since}, more than one page "
                         f"({len(runs['workflow_runs'])}): the newest run that tested cannot be found for certain")
    for r in sorted(runs["workflow_runs"], key=lambda r: r["run_started_at"] or r["created_at"], reverse=True):
        if r["id"] == this_run:
            continue
        jobs = _gh(f"repos/{repo}/actions/runs/{r['id']}/jobs")["jobs"]
        if any(j["name"] == TESTING_JOB and j["conclusion"] not in NOT_TESTED for j in jobs):
            return _parse(r["run_started_at"] or r["created_at"])
    return None


def main() -> int:
    now = datetime.now(timezone.utc)
    slot = slot_of(now)
    if os.environ.get("GITHUB_EVENT_NAME") != "schedule":
        due, reason = True, f"{os.environ.get('GITHUB_EVENT_NAME') or 'manual'} run: always tests"
    else:
        due, reason = decide(now, last_tested_start(os.environ["GITHUB_REPOSITORY"], int(os.environ["GITHUB_RUN_ID"])))
    print(f"due={'true' if due else 'false'}")
    print(f"slot={slot.isoformat()}")
    # One line, for the not-due job's name and summary (#55): a run that tests nothing says why.
    print("reason=" + " ".join(reason.split()))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(f"## Schedule\n\n- slot served: **{slot:%Y-%m-%d %H:%M} UTC**\n"
                    f"- {'testing' if due else 'not testing'}: {reason}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
