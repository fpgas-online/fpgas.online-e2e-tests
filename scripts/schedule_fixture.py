"""Copy e2e.yml's scheduled runs, and each run's jobs, from GitHub into a fixture for the due rule's replay (#121).

    uv run python scripts/schedule_fixture.py SINCE UNTIL OUT.json

reads every scheduled run of e2e.yml created from SINCE to UNTIL (ISO 8601, UTC) with `gh api`, and each run's jobs,
and writes them as GitHub gave them, keeping only the fields the due rule reads: a run's id, created_at,
run_started_at and conclusion, and each job's name, conclusion and started_at. Nothing is typed by hand.
It costs one API call for the list and one per run.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO = "fpgas-online/fpgas.online-e2e-tests"


def gh(path: str) -> dict:
    return json.loads(subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True).stdout)


def main(argv: list[str]) -> int:
    since, until, out = argv
    listing = gh(f"repos/{REPO}/actions/workflows/e2e.yml/runs?event=schedule&created={since}..{until}&per_page=100")
    if listing["total_count"] > len(listing["workflow_runs"]):
        raise SystemExit(f"{listing['total_count']} runs, more than one page")
    runs = []
    for r in sorted(listing["workflow_runs"], key=lambda r: r["created_at"]):
        jobs = gh(f"repos/{REPO}/actions/runs/{r['id']}/jobs?per_page=100")
        if jobs["total_count"] > len(jobs["jobs"]):
            raise SystemExit(f"run {r['id']}: more jobs than one page")
        runs.append(
            {
                **{k: r[k] for k in ("id", "event", "created_at", "run_started_at", "conclusion")},
                "jobs": [{k: j[k] for k in ("name", "conclusion", "started_at")} for j in jobs["jobs"]],
            }
        )
    Path(out).write_text(json.dumps({"repo": REPO, "since": since, "until": until, "runs": runs}, indent=1) + "\n")
    print(f"wrote {len(runs)} scheduled runs to {out} ({1 + len(runs)} API calls)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
