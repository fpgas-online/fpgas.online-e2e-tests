"""scripts/docs_drift.py against a docs repository made here: no drift, drift with the diff, and `--ref`."""

import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
_spec = importlib.util.spec_from_file_location("docs_drift", ROOT / "scripts" / "docs_drift.py")
docs_drift = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(docs_drift)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def _page(blocks: list[str]) -> str:
    return "".join(f"Some words.\n\n```console\n{block}\n```\n\n" for block in blocks)


def _prose(path: str, drop: str = "") -> str:
    """The sentences of e2e/docquotes.py that `path` holds, as a page's prose (all but `drop`)."""
    return "".join(f"{q.text}\n\n" for q in docs_drift.docquotes.QUOTES if q.page == path and q.text != drop)


def _commit(repo: Path, blocks: dict[str, list[str]], message: str, drop: str = "") -> str:
    pages = {q.page for q in docs_drift.docquotes.QUOTES} | set(blocks)
    for path in pages:
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(_prose(path, drop) + _page(blocks.get(path, [])))
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD").strip()


@pytest.fixture
def docs(tmp_path):
    repo = tmp_path / "docs"
    repo.mkdir()
    _git(repo, "init", "-q")
    vendored = docs_drift.docpins.read(docs_drift.VENDORED)
    same = _commit(repo, vendored.blocks, "as vendored")
    changed = dict(vendored.blocks)
    page = docs_drift.PAGES[0]
    changed[page] = [*vendored.blocks[page], "$ echo a new step"]
    _commit(repo, changed, "a new block")
    return repo, same


def test_a_docs_commit_with_the_vendored_blocks_is_no_drift(docs, capsys):
    repo, same = docs
    assert docs_drift.main([str(repo), "--ref", same]) == 0
    assert "no drift" in capsys.readouterr().out


def test_a_new_block_on_the_page_is_drift_with_the_diff(docs, capsys):
    repo, _ = docs
    assert docs_drift.main([str(repo), "--ref", "HEAD"]) == 1
    out = capsys.readouterr().out
    assert "+$ echo a new step" in out and "DRIFT:" in out


def test_a_ref_that_is_no_commit_stops_loudly(docs):
    repo, _ = docs
    with pytest.raises(subprocess.CalledProcessError):
        docs_drift.main([str(repo), "--ref", "no-such-ref"])


def test_a_page_that_no_longer_says_a_quoted_sentence_fails_and_names_it(docs, capsys):
    repo, _ = docs
    vendored = docs_drift.docpins.read(docs_drift.VENDORED)
    wait = "Wait one second, then rescan the bus and list the card again."
    reworded = _commit(repo, vendored.blocks, "step 7 reworded", drop=wait)
    assert docs_drift.main([str(repo), "--ref", reworded]) == 1
    out = capsys.readouterr().out
    assert f"QUOTE GONE: docs/user/boards/acorn/load.md at {reworded} no longer says {wait!r}" in out
    assert "no drift: the console blocks" in out  # the blocks agree: the quote alone fails it


def test_every_quote_said_is_counted(docs, capsys):
    repo, same = docs
    docs_drift.main([str(repo), "--ref", same])
    total = len(docs_drift.docquotes.QUOTES)
    assert f"quotes: {total} of {total} in e2e/docquotes.py are word for word" in capsys.readouterr().out
