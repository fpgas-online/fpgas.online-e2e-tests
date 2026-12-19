"""Has the Acorn load page moved on from the copy the unit tests pin the recipe to?

Run by hand, not in unit CI (that has no network and no docs checkout):

    uv run python scripts/docs_drift.py <a checkout of fpgas-online/fpgas.online-docs>

It is read-only: it reads the pages at the checkout's origin/HEAD as last fetched (never the working tree), and
compares their console blocks with tests/unit/data/acorn-load-docs.txt. Fetch first, `git -C <checkout> fetch
origin`, to compare with the docs as they are now; it prints the commit it read. Exit status 0: no drift; 1: drift,
with a diff. With `--write` it rewrites the vendored file from origin/HEAD instead (the only file it writes); then the
recipe and tests/unit/test_acorn_docs_pin.py have to be brought to agree with it.
"""

from __future__ import annotations

import argparse
import difflib
import subprocess
import sys
from pathlib import Path

from e2e import docpins

VENDORED = Path(__file__).parents[1] / "tests" / "unit" / "data" / "acorn-load-docs.txt"
PAGES = ("docs/user/boards/acorn/load.md", "docs/boards/acorn/inc/gpiochip0.inc")
COMMAND = "uv run python scripts/docs_drift.py <docs checkout>"


def _git(docs: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(docs), *args], check=True, capture_output=True, text=True).stdout


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("docs", type=Path, help="a checkout of fpgas-online/fpgas.online-docs")
    parser.add_argument("--write", action="store_true", help="rewrite the vendored file from origin/HEAD")
    args = parser.parse_args()

    commit = _git(args.docs, "rev-parse", "origin/HEAD").strip()
    print(f"reading {docpins.DOCS_REPO} origin/HEAD as last fetched: {commit} (fetch the checkout first to be current)")
    current = {page: docpins.console_blocks(_git(args.docs, "show", f"origin/HEAD:{page}")) for page in PAGES}
    fresh = docpins.render(commit, current, COMMAND)
    if args.write:
        VENDORED.write_text(fresh)
        print(f"wrote {VENDORED} from {docpins.DOCS_REPO} {commit}")
        return 0

    vendored = docpins.read(VENDORED)
    if vendored.blocks == current:
        print(f"no drift: the console blocks at {commit} are those vendored at {vendored.commit}")
        return 0
    old = docpins.render(vendored.commit, vendored.blocks, COMMAND).splitlines(keepends=True)
    diff = difflib.unified_diff(old, fresh.splitlines(keepends=True), f"vendored {vendored.commit}", f"docs {commit}")
    sys.stdout.writelines(diff)
    print(f"DRIFT: the docs' console blocks at {commit} differ from those vendored at {vendored.commit}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
