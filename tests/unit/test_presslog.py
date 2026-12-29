"""e2e.presslog: the time of each press, printed and, when E2E_PRESS_LOG names a file, added to it (issue 146)."""

import re

from e2e import presslog

LINE = re.compile(r"^acorn-olive: Reset pressed at \d{4}-\d\d-\d\d \d\d:\d\d:\d\d UTC$")


def test_a_press_is_printed_and_added_to_the_named_file(tmp_path, monkeypatch, capsys):
    log = tmp_path / "presses.txt"
    monkeypatch.setenv(presslog.ENV, str(log))
    line = presslog.note("acorn-olive: Reset pressed")
    presslog.note("the Acorn load began (the card's detach)")
    assert LINE.match(line)
    assert log.read_text().splitlines()[0] == line and len(log.read_text().splitlines()) == 2
    assert f"[press] {line}" in capsys.readouterr().out


def test_without_the_variable_it_only_prints(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(presslog.ENV, raising=False)
    monkeypatch.chdir(tmp_path)
    presslog.note("acorn-olive: Reset pressed")
    assert list(tmp_path.iterdir()) == [] and "[press]" in capsys.readouterr().out
