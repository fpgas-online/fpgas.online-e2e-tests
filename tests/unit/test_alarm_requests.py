"""The alarm counts its own requests to GitHub's API in _gh, each page of a list counted, and says them in its report
(issue 161). Faked at subprocess.run, so the real _gh is what counts; the count must equal the requests the fake
answered, for a quiet run, a firing run and a run that writes.
"""

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from e2e import run_alarm

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = json.loads((ROOT / "fixtures/actions/e2e-runs-2026-12-17.json").read_text())
ISSUE_PAGES = [  # two pages of issues, none an alarm's: the issue list is two requests
    [{"number": 1, "title": "something else", "state": "open", "body": ""}],
    [{"number": 2, "title": "another thing", "state": "closed", "body": ""}],
]
# Two open alarm issues as well, so their comments are read (GitHub.texts, the other paginated read): ps1's in two
# pages (a firing ps1 comments on it), welland's an empty list, which --slurp gives as one empty page (welland's
# quiet result closes it).
ALARM_ISSUE_PAGES = [
    [{"number": 3, "title": "ps1: the browser test failed", "state": "open", "body": ""}, *ISSUE_PAGES[0]],
    [{"number": 4, "title": "welland: the browser test failed", "state": "open", "body": ""}, *ISSUE_PAGES[1]],
]
COMMENT_PAGES = {3: [[{"body": "first"}], [{"body": "second"}]], 4: [[]]}


def _fake_github(monkeypatch, summary=None, issue_pages=ISSUE_PAGES):
    """GitHub's API as `gh api` answers it, at subprocess.run; returns the requests it answered, as (kind, path)."""
    seen: list[tuple[str, str]] = []
    by_id = {r["id"]: r for r in FIXTURE["runs"]}
    newest_schedule = next(r for r in FIXTURE["runs"] if r["event"] == "schedule")

    def answer(path):
        if "/actions/workflows/e2e.yml/runs" in path:
            return {"workflow_runs": [newest_schedule] if "event=schedule" in path else FIXTURE["runs"]}
        if "/actions/workflows/daily-full.yml/runs" in path:
            return {"workflow_runs": []}
        if path.endswith("/actions/workflows/daily-full.yml"):
            return {"created_at": "2026-12-16T00:00:00Z"}
        if "/jobs" in path:
            return {"jobs": by_id[int(path.split("/runs/")[1].split("/")[0])]["jobs"]}
        raise AssertionError(f"a request the fake does not know: {path}")

    def run(cmd, input=None, capture_output=True, text=True):
        assert cmd[:2] == ["gh", "api"]
        args = cmd[2:]
        if args[-2:] == ["--input", "-"]:
            args = args[:-2]
        path = next(a for a in args if a.startswith("repos/"))
        if args[0] == "-X":
            seen.append(("write", path))
            out = {"number": 50} if path.endswith("/issues") else None
        elif "--paginate" in args:
            assert "--slurp" in args, "a paginated read must give its pages, so they can be counted"
            pages = issue_pages if "/issues?" in path else COMMENT_PAGES[int(path.split("/issues/")[1].split("/")[0])]
            seen.extend(("read", path) for _ in pages)
            out = pages
        else:
            seen.append(("read", path))
            out = answer(path)
        return subprocess.CompletedProcess(cmd, 0, json.dumps(out) if out is not None else "", "")

    monkeypatch.setattr(run_alarm, "subprocess", SimpleNamespace(run=run))
    monkeypatch.setattr(run_alarm, "_now", lambda: datetime(2026, 12, 16, 18, 42, tzinfo=UTC))
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    if summary is None:
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    else:
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    return seen


def _said(seen):
    reads = sum(1 for kind, _ in seen if kind == "read")
    writes = sum(1 for kind, _ in seen if kind == "write")
    return reads, writes, (f"GitHub API requests this run: {reads + writes} ({reads} reads, {writes} writes; each page "
                           "of a list counted)")


def test_a_quiet_run_counts_every_read_and_no_write(monkeypatch, capsys, tmp_path):
    seen = _fake_github(monkeypatch, summary=tmp_path / "summary.md")
    monkeypatch.setattr(run_alarm, "site_alarm",
                        lambda site, result: run_alarm.Alarm(run_alarm.site_title(site), False, "k", "body", ""))
    assert run_alarm.main([]) == 0
    out = capsys.readouterr().out
    assert "FIRING" not in out
    reads, writes, line = _said(seen)
    assert writes == 0 and reads > 0
    assert run_alarm.REQUESTS == {"read": reads, "write": 0}
    assert line in out
    assert line in (tmp_path / "summary.md").read_text()


def test_a_firing_dry_run_counts_the_issue_lists_two_pages_and_writes_nothing(monkeypatch, capsys):
    seen = _fake_github(monkeypatch)
    assert run_alarm.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "ps1: the browser test failed: FIRING" in out
    reads, writes, line = _said(seen)
    assert writes == 0
    assert sum(1 for _, path in seen if "/issues?" in path) == 2  # one list read, in two pages: two requests
    assert run_alarm.REQUESTS == {"read": reads, "write": 0}
    assert line in out


def test_a_run_that_writes_counts_its_writes_apart_from_its_reads(monkeypatch, capsys):
    seen = _fake_github(monkeypatch)
    assert run_alarm.main([]) == 0
    out = capsys.readouterr().out
    assert "ps1: the browser test failed: FIRING; opened #50" in out
    reads, writes, line = _said(seen)
    assert writes >= 1
    assert run_alarm.REQUESTS == {"read": reads, "write": writes}
    assert line in out


def test_each_run_counts_from_zero(monkeypatch, capsys):
    seen = _fake_github(monkeypatch)
    run_alarm.main(["--dry-run"])
    first = dict(run_alarm.REQUESTS)
    seen.clear()
    run_alarm.main(["--dry-run"])
    assert run_alarm.REQUESTS == first == {"read": _said(seen)[0], "write": 0}


def test_a_failed_request_is_counted_and_still_fails_loud(monkeypatch):
    def refused(cmd, input=None, capture_output=True, text=True):
        return subprocess.CompletedProcess(cmd, 1, "", "HTTP 403: rate limit")
    monkeypatch.setattr(run_alarm, "subprocess", SimpleNamespace(run=refused))
    run_alarm.REQUESTS.update(read=0, write=0)
    with pytest.raises(SystemExit, match="HTTP 403"):
        run_alarm._gh("repos/o/r/actions/runs/1/jobs?per_page=100")
    assert run_alarm.REQUESTS == {"read": 1, "write": 0}


@pytest.mark.parametrize("answer", [{"message": "x"}, [], [{"number": 1}]])
def test_a_paginated_read_that_gives_no_list_of_pages_fails_loud(monkeypatch, answer):
    """--slurp gives an empty list as [[]] (gh 2.107.0, a real read): [] or a page that is not a list is refused."""
    def flat(cmd, input=None, capture_output=True, text=True):
        return subprocess.CompletedProcess(cmd, 0, json.dumps(answer), "")
    monkeypatch.setattr(run_alarm, "subprocess", SimpleNamespace(run=flat))
    run_alarm.REQUESTS.update(read=0, write=0)
    with pytest.raises(SystemExit, match="no list of pages"):
        run_alarm._gh("--paginate", "repos/o/r/issues?state=all&per_page=100")
    assert run_alarm.REQUESTS == {"read": 1, "write": 0}  # counted: on the issue-96 path the report still prints


def test_a_dry_run_counts_each_alarm_issues_comment_pages_an_empty_list_as_one(monkeypatch, capsys):
    seen = _fake_github(monkeypatch, issue_pages=ALARM_ISSUE_PAGES)
    assert run_alarm.main(["--dry-run"]) == 0
    reads, writes, line = _said(seen)
    assert sum(1 for _, path in seen if path.endswith("/issues/3/comments?per_page=100")) == 2
    assert sum(1 for _, path in seen if path.endswith("/issues/4/comments?per_page=100")) == 1  # [[]]: one request
    assert writes == 0
    assert run_alarm.REQUESTS == {"read": reads, "write": 0}
    assert line in capsys.readouterr().out


def test_a_run_that_comments_and_closes_counts_the_comment_reads_and_both_writes(monkeypatch, capsys):
    seen = _fake_github(monkeypatch, issue_pages=ALARM_ISSUE_PAGES)
    assert run_alarm.main([]) == 0
    out = capsys.readouterr().out
    assert "ps1: the browser test failed: FIRING; commented on #3" in out
    assert "welland: the browser test failed: quiet; " in out and "closed #4" in out
    writes_seen = [path for kind, path in seen if kind == "write"]
    assert any(path.endswith("/issues/3/comments") for path in writes_seen)
    assert any(path.endswith("/issues/4") for path in writes_seen)
    reads, writes, line = _said(seen)
    assert run_alarm.REQUESTS == {"read": reads, "write": writes}
    assert line in out
