"""Has the Acorn load page moved on from the copy the unit tests pin the recipe to?

By hand:

    uv run python scripts/docs_drift.py <a checkout of fpgas-online/fpgas.online-docs>

and in CI, as the `docs-drift` job of the unit workflow (every pull request and push to main) and of the alarm
workflow (its scheduled runs), on a fresh checkout of the docs' default branch with `--ref HEAD`. Exit status 1 fails
that job, and the diff is in its log. The unit tests themselves stay offline: they read only the vendored copy.

It is read-only: it reads the pages at the checkout's origin/HEAD as last fetched (never the working tree; `--ref`
names another commit, such as HEAD of a fresh checkout), and
compares their console blocks with tests/unit/data/acorn-load-docs.txt. Fetch first, `git -C <checkout> fetch
origin`, to compare with the docs as they are now; it prints the commit it read. Exit status 0: no drift; 1: drift,
with a diff. With `--write` it rewrites the vendored file from origin/HEAD instead (the only file it writes); then the
recipe and tests/unit/test_acorn_docs_pin.py have to be brought to agree with it.

It also holds the few sentences the code quotes word for word (e2e/docquotes.py QUOTES) to their pages at the same
commit: a page that no longer says one is a failure too, exit status 1, naming the quote and the files that quote it.
`--write` does not touch the quotes: a quote the page no longer says is reworded or dropped by hand.
"""

from __future__ import annotations

import argparse
import difflib
import subprocess
import sys
from pathlib import Path

from e2e import docpins, docquotes

VENDORED = Path(__file__).parents[1] / "tests" / "unit" / "data" / "acorn-load-docs.txt"
PAGES = ("docs/user/boards/acorn/load.md", "docs/boards/acorn/inc/gpiochip0.inc")
COMMAND = "uv run python scripts/docs_drift.py <docs checkout>"


def _git(docs: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(docs), *args], check=True, capture_output=True, text=True).stdout


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("docs", type=Path, help="a checkout of fpgas-online/fpgas.online-docs")
    parser.add_argument("--write", action="store_true", help="rewrite the vendored file from the docs' ref")
    parser.add_argument(
        "--ref", default="origin/HEAD", help="the docs commit to read (default origin/HEAD, as last fetched)"
    )
    args = parser.parse_args(argv)

    commit = _git(args.docs, "rev-parse", "--verify", f"{args.ref}^{{commit}}").strip()
    hint = " (fetch the checkout first to be current)" if args.ref.startswith("origin/") else ""
    print(f"reading {docpins.DOCS_REPO} {args.ref}: {commit}{hint}")
    current = {page: docpins.console_blocks(_git(args.docs, "show", f"{commit}:{page}")) for page in PAGES}
    fresh = docpins.render(commit, current, COMMAND)
    if args.write:
        VENDORED.write_text(fresh)
        print(f"wrote {VENDORED} from {docpins.DOCS_REPO} {commit}")
        return 0

    gone = _quotes_gone(args.docs, commit)
    vendored = docpins.read(VENDORED)
    if vendored.blocks == current:
        print(f"no drift: the console blocks at {commit} are those vendored at {vendored.commit}")
        return 1 if gone else 0
    old = docpins.render(vendored.commit, vendored.blocks, COMMAND).splitlines(keepends=True)
    diff = difflib.unified_diff(old, fresh.splitlines(keepends=True), f"vendored {vendored.commit}", f"docs {commit}")
    sys.stdout.writelines(diff)
    print(f"DRIFT: the docs' console blocks at {commit} differ from those vendored at {vendored.commit}")
    return 1


def _quotes_gone(docs: Path, commit: str) -> list[docquotes.Quote]:
    """The quotes of QUOTES that their page at `commit` no longer says, each printed; and a line for those it says."""
    pages = {q.page for q in docquotes.QUOTES}
    texts = {page: _git(docs, "show", f"{commit}:{page}") for page in sorted(pages)}
    gone = docquotes.missing(docquotes.QUOTES, texts)
    for q in gone:
        print(f"QUOTE GONE: {q.page} at {commit} no longer says {q.text!r}, quoted in {', '.join(q.used_in)}")
    said = len(docquotes.QUOTES) - len(gone)
    print(f"quotes: {said} of {len(docquotes.QUOTES)} in e2e/docquotes.py are word for word in their pages at {commit}")
    return gone


if __name__ == "__main__":
    sys.exit(main())
