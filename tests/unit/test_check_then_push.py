"""scripts/check_then_push.py: nothing is pushed unless ruff and the unit suite passed at the tree pushed."""

from __future__ import annotations

import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "check_then_push", Path(__file__).parents[2] / "scripts" / "check_then_push.py"
)
check_then_push = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check_then_push)


class Git:
    """git as the script sees it: a status and a HEAD that may change once the checks have run."""

    def __init__(self, status="", heads=("a" * 40, "a" * 40), status_after=""):
        self.status, self.status_after, self.heads, self.checked = status, status_after, list(heads), False

    def out(self, *args):
        if args[:2] == ("git", "status"):
            return self.status_after if self.checked else self.status
        return self.heads[1] if self.checked else self.heads[0]


def _runner(git, fail=None):
    ran = []

    def run(cmd):
        ran.append(list(cmd))
        if cmd[0] != "git":
            git.checked = True
        return 1 if fail and fail in " ".join(cmd) else 0

    return run, ran


def test_it_pushes_the_tested_commit_by_its_hash_after_both_checks_pass():
    """Review of PR 112: `br:br` pushed the local ref br, which need not be the HEAD that was tested."""
    git = Git()
    run, ran = _runner(git)
    assert check_then_push.check_then_push("br", ["fo-run"], run=run, out=git.out) == 0
    assert ran == [
        ["fo-run", *check_then_push.CHECKS[0]],
        ["fo-run", *check_then_push.CHECKS[1]],
        ["git", "push", "origin", f"{'a' * 40}:refs/heads/br"],
    ]


def test_a_failed_ruff_pushes_nothing(capsys):
    git = Git()
    run, ran = _runner(git, fail="ruff")
    assert check_then_push.check_then_push("br", run=run, out=git.out) == 1
    assert not any(cmd[0] == "git" for cmd in ran)
    assert "STOP: uv run ruff check . failed" in capsys.readouterr().out


def test_a_failed_unit_suite_pushes_nothing():
    git = Git()
    run, ran = _runner(git, fail="pytest")
    assert check_then_push.check_then_push("br", run=run, out=git.out) == 1
    assert not any(cmd[0] == "git" for cmd in ran)


def test_uncommitted_or_untracked_files_stop_it_before_any_check():
    for status in (" M e2e/camera.py", "?? tests/unit/conftest.py"):
        git = Git(status=status)
        run, ran = _runner(git)
        assert check_then_push.check_then_push("br", run=run, out=git.out) == 1
        assert ran == []


def test_it_asks_git_for_untracked_files_too():
    asked = []

    def out(*args):
        asked.append(args)
        return "a" * 40 if args[1] == "rev-parse" else ""

    check_then_push.check_then_push("br", run=lambda cmd: 0, out=out)
    # --untracked-files=all overrides a status.showUntrackedFiles=no setting (delta review of PR 112).
    assert ("git", "status", "--porcelain", "--untracked-files=all") in asked
    assert all("--untracked-files=all" in args for args in asked if args[1] == "status")


def test_a_head_or_tree_that_moved_during_the_checks_pushes_nothing():
    for git in (Git(heads=("a" * 40, "b" * 40)), Git(status_after=" M e2e/camera.py")):
        run, ran = _runner(git)
        assert check_then_push.check_then_push("br", run=run, out=git.out) == 1
        assert not any(cmd[0] == "git" for cmd in ran)
