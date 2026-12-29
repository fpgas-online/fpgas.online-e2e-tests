"""Has the agents' tool's in-use script moved on from the copy the daily run vendors (issue 145)?

e2e/data/in_use.sh is fpgas-online/fpgas.online-mcp's src/fpgas_online_mcp/data/in_use.sh, byte for byte, at the
commit e2e/inuse.py names (SOURCE_COMMIT). The rules e2e/inuse.py copies from the tool's Python (its unknown markers,
its ~/Uploads rule, its nonce form) are whole source lines of the tool's src/fpgas_online_mcp/inuse.py, listed in
inuse.TOOL_LINES. Checks, on a checkout of that repository with its history:

* the vendored file is the pinned commit's, byte for byte: else the copy was edited here, which it must never be;
* the file at `--ref` (default origin/HEAD, as last fetched; HEAD of a fresh checkout in CI) is the same: else the tool
  changed its definition, and the daily run must follow, by copying the new file in and naming its commit;
* every line of inuse.TOOL_LINES is a line of the tool's inuse.py, and its _UNKNOWN_MARKERS tuple is exactly
  inuse.TOOL_MARKERS in order, at the pinned commit and at `--ref`: else the tool changed a rule that e2e/inuse.py
  copies (issue 146). It cannot see the order of the tool's branches, or a listed line kept but no longer reached: the
  byte-for-byte check of the script still fails when the script moves, and its parser is read then.

By hand:

    uv run python scripts/inuse_drift.py <a checkout of fpgas-online/fpgas.online-mcp>

and in CI, in the `docs-drift` job of the unit and alarm workflows. Read-only: it writes nothing. Exit status 0: no
drift; 1: drift, with a diff and the commit it read. To follow the tool: copy the file from the new commit over
e2e/data/in_use.sh, set SOURCE_COMMIT to that commit, and read the tool's parser (its inuse.parse_script_output) for a
rule e2e/inuse.py does not have yet.
"""

from __future__ import annotations

import argparse
import difflib
import subprocess
import sys
from pathlib import Path

from e2e import inuse


def _git(repo: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True).stdout


def _missing_tool_lines(source: bytes) -> list[str]:
    """The lines of inuse.TOOL_LINES that are not whole lines of this copy of the tool's inuse.py."""
    lines = set(source.decode().splitlines())
    return [line for line in inuse.TOOL_LINES if line not in lines]


def _tool_markers(source: bytes) -> list[str]:
    """The lines of the tool's _UNKNOWN_MARKERS tuple, in order (a marker added there is drift too)."""
    lines = source.decode().splitlines()
    start = lines.index("_UNKNOWN_MARKERS = (") + 1
    end = lines.index(")", start)
    return lines[start:end]


def _diff(a: bytes, b: bytes, a_name: str, b_name: str) -> str:
    return "".join(difflib.unified_diff(
        a.decode().splitlines(keepends=True), b.decode().splitlines(keepends=True), a_name, b_name
    ))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("mcp", type=Path, help="a checkout of fpgas-online/fpgas.online-mcp, with its history")
    parser.add_argument("--ref", default="origin/HEAD", help="the commit to compare with (default origin/HEAD)")
    args = parser.parse_args(argv)
    vendored = inuse.SCRIPT_FILE.read_bytes()
    failed = False

    pinned = _git(args.mcp, "show", f"{inuse.SOURCE_COMMIT}:{inuse.SOURCE_PATH}")
    if pinned != vendored:
        failed = True
        print(f"{inuse.SCRIPT_FILE.name} is not {inuse.SOURCE_REPO} {inuse.SOURCE_COMMIT}'s {inuse.SOURCE_PATH}:")
        print(_diff(pinned, vendored, f"{inuse.SOURCE_COMMIT[:12]}:{inuse.SOURCE_PATH}", "e2e/data/in_use.sh"))

    commit = _git(args.mcp, "rev-parse", args.ref).decode().strip()
    print(f"read {inuse.SOURCE_REPO} at {commit} ({args.ref}); the copy is pinned to {inuse.SOURCE_COMMIT}")
    current = _git(args.mcp, "show", f"{commit}:{inuse.SOURCE_PATH}")
    if current != vendored:
        failed = True
        print(f"the tool's {inuse.SOURCE_PATH} at {commit} differs from the vendored copy:")
        print(_diff(vendored, current, "e2e/data/in_use.sh", f"{commit[:12]}:{inuse.SOURCE_PATH}"))

    for name, ref in (("pinned", inuse.SOURCE_COMMIT), (args.ref, commit)):
        source = _git(args.mcp, "show", f"{ref}:{inuse.TOOL_PATH}")
        missing = _missing_tool_lines(source)
        if missing:
            failed = True
            print(f"the tool's {inuse.TOOL_PATH} at {ref} ({name}) lacks {len(missing)} line(s) e2e/inuse.py copies:")
            print("".join(f"  {line}\n" for line in missing), end="")
        try:
            markers = _tool_markers(source)
        except ValueError:
            markers = ["(no _UNKNOWN_MARKERS = ( ... ) block)"]
        if markers != list(inuse.TOOL_MARKERS):
            failed = True
            print(f"the tool's _UNKNOWN_MARKERS at {ref} ({name}) are not e2e/inuse.py's, in order:")
            print("".join(f"  {line}\n" for line in markers), end="")

    if not failed:
        print("no drift: the vendored in-use script is the tool's, and the rules e2e/inuse.py copies are its lines, "
              "at the pinned commit and now")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
