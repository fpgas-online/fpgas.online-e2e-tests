"""Push a branch only if ruff and the full unit suite pass at the exact tree being pushed.

    uv run python scripts/check_then_push.py BRANCH [--wrap PREFIX...]

Run from the checkout, as its own process. A shell's `set -e` is no gate where the command line runs inside an `&&`
list, as Claude Code's Bash tool does: bash ignores errexit there, so `set -e; ruff check .; git push` pushes after
a failure (two red heads were pushed that way on 25 Dec 2026). This stops at the first failure:

1. refuses if anything is uncommitted or untracked (gitignored files aside), since the checks would see what is not
   pushed: an untracked module or conftest.py can make the suite pass on a tree that fails without it;
2. runs `uv run ruff check .` and `uv run pytest tests/unit -q -p no:playwright` (each after `--wrap`, if given, for
   a load-limiting runner);
3. refuses if HEAD or the tree changed while they ran;
4. pushes the commit it tested, by its hash, `git push origin <HEAD's hash>:refs/heads/BRANCH`, whatever the local ref
   BRANCH points at.

A `--wrap` command must run its arguments and return their exit status.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Callable, Sequence

CHECKS = (("uv", "run", "ruff", "check", "."), ("uv", "run", "pytest", "tests/unit", "-q", "-p", "no:playwright"))


def _out(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout.strip()


def check_then_push(
    branch: str,
    wrap: Sequence[str] = (),
    run: Callable[[Sequence[str]], int] = lambda cmd: subprocess.run(cmd).returncode,
    out: Callable[..., str] = _out,
) -> int:
    """0 when pushed; 1, with the reason printed, when it stopped."""
    if out("git", "status", "--porcelain", "--untracked-files=all"):
        print("STOP: there are uncommitted or untracked files, so the checks would not test what is pushed")
        return 1
    head = out("git", "rev-parse", "HEAD")
    for check in CHECKS:
        if run([*wrap, *check]) != 0:
            print(f"STOP: {' '.join(check)} failed at {head[:7]}; nothing pushed")
            return 1
    if out("git", "rev-parse", "HEAD") != head or out("git", "status", "--porcelain", "--untracked-files=all"):
        print("STOP: HEAD or the tree changed while the checks ran; nothing pushed")
        return 1
    if run(["git", "push", "origin", f"{head}:refs/heads/{branch}"]) != 0:
        print(f"STOP: the push of {head[:7]} failed")
        return 1
    print(f"pushed {head} to {branch} after ruff and the unit suite passed at it")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        usage="%(prog)s BRANCH [--wrap PREFIX...]  (--wrap last: it takes the rest)",
    )
    parser.add_argument("branch")
    parser.add_argument("--wrap", nargs=argparse.REMAINDER, default=[], help="a command to run each check under")
    args = parser.parse_args(argv)
    return check_then_push(args.branch, args.wrap)


if __name__ == "__main__":
    sys.exit(main())
