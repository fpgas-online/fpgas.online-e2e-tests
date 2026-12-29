"""upload_programs_the_board with the browser, terminal and camera faked: an Arty as before, an Acorn by its recipe."""

import pytest

from e2e import acorn, journeys, presscheck, releasefixtures
from e2e.board import Board
from e2e.evidence import EvidenceLog
from tests.unit.test_acorn_decisions import CLE101
from tests.unit.test_acorn_recipe import CLEANUP, ECHO, LOADER, FakeTerminal

NOW, WRITTEN = "1789358522", "1789358510"
ARTY = Board("pi-sw1-p2", 2, "Digilent Arty A7-35T")
ACORN = Board("acorn-sycamore", 37, "Acorn CLE-215+")
FIXTURE = releasefixtures.RELEASE_FIXTURES[("acorn", "cle-215p")]
ACORN_REMOTE = f"~/Uploads/{FIXTURE.asset}"
ARTY_LOADED = "Shift IR 35\nir: 1 isc_done 1 isc_ena 0 init 1 done 1"


class Page:
    def __init__(self, log):
        self.log = log

    def set_input_files(self, selector, path):
        self.log.append(("upload", path))

    def locator(self, selector):
        class Found:
            def count(self):
                return 1

        return Found()

    def click(self, selector):
        self.log.append(("click", selector))

    def inner_text(self, selector):
        return "Uploaded: the file"

    def wait_for_timeout(self, ms):
        self.log.append(("wait", ms))


class Terminal(FakeTerminal):
    def __init__(self, log, **kwargs):
        super().__init__(**kwargs)
        self.log = log

    def run(self, command, timeout=30.0, settle=1.5):
        out = super().run(command, timeout, settle)
        self.log.append(command)
        return out

    def reset(self):
        pass

    def wait_for_prompt(self, timeout=60.0):
        pass


class Camera:
    def check_live_with_recovery(self, timeout):
        return True, "live"

    def shot_with_selector(self):
        return b"before", "#video"

    def wait_for_change(self, before, selector, threshold, timeout):
        return True, "changed"

    def keeps_changing(self, threshold):
        return True, "still changing"


class Session:
    def __init__(self, board, terminal, page, refusal=""):
        self.board, self.terminal, self.page, self.camera = board, terminal, page, Camera()
        self.refusal_check = lambda: refusal
        self.inuse_check = lambda nonce, ignore: None  # never asked: the press check is stubbed below


@pytest.fixture(autouse=True)
def press_check(monkeypatch):
    """The in-use check before each press (e2e.presscheck, tested in test_presscheck), here only a line in the log:
    these tests are about the journeys' own steps, and where each asks."""
    monkeypatch.setattr(presscheck, "check_before_press",
                        lambda session, press: session.terminal.log.append(("in-use check", press)))
    monkeypatch.setattr(presscheck, "_own", {})


def _landed(remote, size):
    """What the Pi prints for the landed checks; ls names the file by the path the shell expanded."""
    expanded = remote.replace("~", "/home/pi", 1)
    return {
        f"ls -l {remote}": f"-rw-r--r-- 1 pi pi {size} Dec 20 09:44 {expanded}",
        f"stat -c %s {remote}": str(size),
        f"date +%s; stat -c %Y {remote}": f"{NOW}\n{WRITTEN}",
    }


@pytest.fixture
def acorn_file(tmp_path, monkeypatch):
    """The fixture as releasefixtures.fetch hands it over: a local file with the asset's name (here not its bytes)."""
    path = tmp_path / FIXTURE.asset
    path.write_bytes(b"x" * 1234)
    monkeypatch.setattr(releasefixtures, "fetch", lambda fixture: path if fixture == FIXTURE else None)
    return path


def test_an_arty_is_uploaded_and_loaded_exactly_as_before():
    log = []
    bitstream, _ = journeys.LOADABLE["arty"]
    replies = {
        **_landed(journeys.REMOTE, bitstream.stat().st_size),
        "openFPGALoader -b arty ~/Uploads/top.bit": ARTY_LOADED,
    }
    session = Session(ARTY, Terminal(log, replies=replies), Page(log))
    evidence = EvidenceLog()
    journeys.upload_programs_the_board(session, evidence)
    assert log == [
        ("in-use check", "the upload"),
        ("upload", str(bitstream)),
        ("click", "#upform input[type=submit]"),
        f"ls -l {journeys.REMOTE}",
        f"date +%s; stat -c %Y {journeys.REMOTE}",
        "openFPGALoader -b arty ~/Uploads/top.bit",
        ECHO,
    ]
    assert evidence.failures == []


def test_an_acorn_cle_215p_goes_through_its_recipe_with_the_release_fixture(acorn_file):
    log = []
    terminal = Terminal(log, replies=_landed(ACORN_REMOTE, 1234))
    evidence = EvidenceLog()
    journeys.upload_programs_the_board(Session(ACORN, terminal, Page(log)), evidence)
    assert log.index(acorn.IDENTIFY) < log.index(("upload", str(acorn_file))) < log.index(acorn.DETACH)
    checks = [i for i, c in enumerate(log) if isinstance(c, tuple) and c[0] == "in-use check"]
    assert [log[i][1] for i in checks] == ["the load", "the detach"]
    assert checks[0] < log.index(acorn.IDENTIFY)  # asked before anything is typed
    assert checks[1] == log.index(acorn.DETACH) - 1  # immediately before the detach: nothing typed between
    start, end = presscheck._own[ACORN.hostname]  # the upload and the delete, noted as one window
    assert start <= end
    assert log.index(f"stat -c %s {ACORN_REMOTE}") < log.index(acorn.DETACH)
    assert f"ls -l {ACORN_REMOTE}" not in log  # its one line would be cut as the echo of this long path
    assert log.index(acorn.LIST) < log.index(LOADER) < log.index(acorn.RESCAN)
    assert log[-2:] == [CLEANUP, ECHO]
    assert not any(isinstance(c, str) and c.startswith("openFPGALoader -b") for c in log)
    assert evidence.failures == []


def test_an_acorn_never_takes_the_plain_one_command_load(monkeypatch):
    monkeypatch.setitem(journeys.LOADABLE, "acorn", ("x.bit", "-b acorn"))
    assert journeys.loadable_for(ACORN) is None
    assert journeys.loadable_for(Board("a", 1, "Acorn CLE-101")) is None


def test_an_acorn_that_is_not_a_converted_cle_215p_is_not_eligible_and_nothing_is_uploaded(acorn_file):
    log = []
    terminal = Terminal(log, replies={acorn.IDENTIFY: CLE101})
    with pytest.raises(acorn.CardNotEligible, match="CLE-101"):
        journeys.upload_programs_the_board(Session(ACORN, terminal, Page(log)), EvidenceLog())
    assert log == [("in-use check", "the load"), acorn.IDENTIFY]


def test_a_protected_acorn_is_refused_before_anything_is_typed(acorn_file):
    log = []
    session = Session(ACORN, Terminal(log), Page(log), refusal="acorn-sycamore is the protected device acorn-holly")
    with pytest.raises(journeys.DisruptionRefused, match="acorn-holly"):
        journeys.upload_programs_the_board(session, EvidenceLog())
    assert log == []


def test_only_a_cle_215p_label_has_an_acorn_fixture():
    assert journeys.acorn_fixture_for(ACORN) == FIXTURE
    assert journeys.acorn_fixture_for(Board("a", 1, "Acorn (cle-215+)")) == FIXTURE  # as the welland index shows it
    assert journeys.acorn_fixture_for(Board("a", 1, "Acorn CLE-101")) is None
    assert journeys.acorn_fixture_for(Board("a", 1, "Acorn CLE-215")) is None
    assert journeys.acorn_fixture_for(ARTY) is None
    assert journeys.can_upload(ACORN) and journeys.can_upload(ARTY)
    assert not journeys.can_upload(Board("a", 1, "Acorn CLE-101"))


@pytest.mark.parametrize("name", ["upload_programs_the_board", "acorn_upload_programs_the_board"])
def test_each_upload_posts_through_the_one_place_that_notes_its_window(name):
    """The POST's window is the run's own ~/Uploads change (e2e.presscheck): every upload site goes through _posted."""
    import inspect

    source = inspect.getsource(getattr(journeys, name))
    assert "_posted(session, page)" in source and "submit_upload(" not in source


def test_posted_notes_the_window_from_just_before_the_post_to_the_answer(monkeypatch):
    ticks, order = iter([10.0, 14.0]), []
    monkeypatch.setattr(journeys.time, "monotonic", lambda: order.append("clock") or next(ticks))
    monkeypatch.setattr(journeys, "submit_upload", lambda page: order.append("posted") or "Uploaded")
    monkeypatch.setattr(presscheck, "note_own_change", lambda host, start, end: order.append((host, start, end)))
    session = Session(ACORN, Terminal([]), Page([]))
    assert journeys._posted(session, session.page) == "Uploaded"
    assert order == ["clock", "posted", "clock", (ACORN.hostname, 10.0, 14.0)]  # the start read before the POST


def test_no_answer_notes_no_window(monkeypatch):
    def fails(page):
        raise TimeoutError("no answer")

    monkeypatch.setattr(journeys, "submit_upload", fails)
    session = Session(ACORN, Terminal([]), Page([]))
    with pytest.raises(TimeoutError):
        journeys._posted(session, session.page)
    assert presscheck._own == {}


@pytest.mark.parametrize("path", ["tests/shared/test_power_cycle.py", "tests/shared/test_bitstream_upload.py"])
def test_each_disruptive_test_turns_the_in_use_refusal_into_the_visitors_skip(path):
    """So the daily run reads it as BUSY (e2e.presscheck): the handler names exactly that exception and that skip."""
    from pathlib import Path

    lines = [line.strip() for line in (Path(__file__).parents[2] / path).read_text().splitlines()]
    at = next(i for i, line in enumerate(lines) if line.startswith("except InUseBeforePress as exc:"))
    assert lines[at + 1] == "skip_for_busy_terminal(evidence, exc)"
    assert "from e2e.presscheck import InUseBeforePress" in lines
