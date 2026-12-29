"""scripts/inuse_drift.py against an fpgas.online-mcp repository made here: the vendored script, and the tool's lines
that e2e/inuse.py copies (issue 146), at the pinned commit and at `--ref`."""

import importlib.util
import subprocess
from pathlib import Path

import pytest

from e2e import inuse

ROOT = Path(__file__).parents[2]
_spec = importlib.util.spec_from_file_location("inuse_drift", ROOT / "scripts" / "inuse_drift.py")
inuse_drift = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(inuse_drift)

_REST = [line for line in inuse.TOOL_LINES if line not in inuse.TOOL_MARKERS]
TOOL = "".join(f"{line}\n" for line in (
    "import re", "_UNKNOWN_MARKERS = (", *inuse.TOOL_MARKERS, ")", *_REST, "# the rest of the tool"
))


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def _commit(repo: Path, script: bytes, tool: str, message: str) -> str:
    for path, data in ((inuse.SOURCE_PATH, script), (inuse.TOOL_PATH, tool.encode())):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_bytes(data)
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD").strip()


@pytest.fixture
def mcp(tmp_path, monkeypatch):
    repo = tmp_path / "mcp"
    repo.mkdir()
    _git(repo, "init", "-q")
    pinned = _commit(repo, inuse.SCRIPT_FILE.read_bytes(), TOOL, "as vendored")
    monkeypatch.setattr(inuse, "SOURCE_COMMIT", pinned)
    return repo


def test_the_tools_lines_at_the_pin_and_now_are_no_drift(mcp, capsys):
    assert inuse_drift.main([str(mcp), "--ref", "HEAD"]) == 0
    assert "no drift" in capsys.readouterr().out


def test_a_rule_changed_by_the_tool_now_is_drift_naming_the_line(mcp, capsys):
    changed = TOOL.replace("int(up[1]) < uploads_ignore_s", "int(up[1]) <= uploads_ignore_s")
    _commit(mcp, inuse.SCRIPT_FILE.read_bytes(), changed, "the tool's rule moved")
    assert inuse_drift.main([str(mcp), "--ref", "HEAD"]) == 1
    out = capsys.readouterr().out
    assert "(HEAD) lacks 1 line(s)" in out and "int(up[1]) < uploads_ignore_s" in out
    assert "(pinned)" not in out and "no drift" not in out


@pytest.mark.parametrize("line", inuse.TOOL_LINES)
def test_each_copied_line_missing_at_the_pin_is_drift(tmp_path, monkeypatch, capsys, line):
    repo = tmp_path / "mcp"
    repo.mkdir()
    _git(repo, "init", "-q")
    lines = TOOL.splitlines(keepends=True)
    lines.remove(f"{line}\n")
    pinned = _commit(repo, inuse.SCRIPT_FILE.read_bytes(), "".join(lines), "a line missing")
    monkeypatch.setattr(inuse, "SOURCE_COMMIT", pinned)
    assert inuse_drift.main([str(repo), "--ref", "HEAD"]) == 1
    assert "(pinned) lacks 1 line(s)" in capsys.readouterr().out


def test_a_line_only_inside_a_longer_line_is_not_there():
    """Whole lines only: a copied line that the tool has kept only as part of another line is drift."""
    assert inuse_drift._missing_tool_lines(f"x = 1  # {inuse.TOOL_LINES[6].strip()}\n".encode()) == list(
        inuse.TOOL_LINES
    )


def test_a_marker_the_tool_adds_now_is_drift(mcp, capsys):
    added = TOOL.replace("_UNKNOWN_MARKERS = (\n", '_UNKNOWN_MARKERS = (\n    re.compile(r"^new: "),\n')
    _commit(mcp, inuse.SCRIPT_FILE.read_bytes(), added, "a new marker")
    assert inuse_drift.main([str(mcp), "--ref", "HEAD"]) == 1
    out = capsys.readouterr().out
    assert "_UNKNOWN_MARKERS at" in out and "(HEAD)" in out and 're.compile(r"^new: ")' in out


def test_the_markers_in_another_order_are_drift(mcp, capsys):
    m = inuse.TOOL_MARKERS
    swapped = TOOL.replace(f"{m[0]}\n{m[1]}\n", f"{m[1]}\n{m[0]}\n")
    assert swapped != TOOL
    _commit(mcp, inuse.SCRIPT_FILE.read_bytes(), swapped, "reordered")
    assert inuse_drift.main([str(mcp), "--ref", "HEAD"]) == 1
    assert "not e2e/inuse.py's, in order" in capsys.readouterr().out
