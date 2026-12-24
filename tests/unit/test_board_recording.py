"""The board page's own context records a video and a trace when the run's page does (#104)."""

from pathlib import Path

import pytest

from e2e.board import Board
from e2e.session import Recording, open_board
from e2e.site import Site

PI7 = Board("pi7", 7, "")


class _Tracing:
    def __init__(self):
        self.started = None
        self.stopped = []

    def start(self, **kw):
        self.started = kw

    def stop(self, path=None):
        self.stopped.append(path)
        if path:
            Path(path).write_bytes(b"trace")


class _Page:
    def on(self, *a, **k):
        pass

    def goto(self, *a, **k):
        pass

    def __getattr__(self, name):
        return lambda *a, **k: None


class _Context:
    """Writes its video when closed, as Playwright does, into the record_video_dir it was given."""

    def __init__(self, args):
        self.args = args
        self.tracing = _Tracing()
        self.closed = False

    def new_page(self):
        return _Page()

    def close(self):
        self.closed = True
        folder = self.args.get("record_video_dir")
        if folder:
            Path(folder).mkdir(parents=True, exist_ok=True)
            (Path(folder) / "0123abcd.webm").write_bytes(b"video")


class _Browser:
    def __init__(self):
        self.context = None

    def new_context(self, **args):
        self.context = _Context(args)
        return self.context


def _open(recording):
    browser = _Browser()
    session = open_board(browser, {"viewport": {"width": 1600, "height": 1000}}, Site.from_name("welland"), PI7,
                         recording)
    return browser.context, session


def test_with_recording_off_the_board_page_is_opened_exactly_as_before(tmp_path):
    context, session = _open(Recording())
    assert context.args == {"viewport": {"width": 1600, "height": 1000}}
    assert context.tracing.started is None
    assert session.close(failed=True) == []
    assert context.closed and context.tracing.stopped == []


def test_no_recording_given_is_recording_off():
    browser = _Browser()
    open_board(browser, {}, Site.from_name("welland"), PI7)
    assert browser.context.args == {} and browser.context.tracing.started is None


@pytest.mark.parametrize("failed", [False, True])
def test_retain_on_failure_keeps_the_video_and_trace_of_a_failed_test_only(tmp_path, failed):
    folder = tmp_path / "test_reset[chromium]" / "pi7"
    context, session = _open(Recording(video="retain-on-failure", tracing="retain-on-failure", folder=folder))
    assert context.args["record_video_dir"] == str(folder / "video")
    assert context.args["viewport"] == {"width": 1600, "height": 1000}
    assert context.tracing.started == {"screenshots": True, "snapshots": True, "sources": True}
    kept = session.close(failed=failed)
    if failed:
        assert kept == [folder / "trace.zip", folder / "video" / "0123abcd.webm"]
        assert all(p.exists() for p in kept)
    else:
        assert kept == []
        assert not (folder / "video").exists() and not (folder / "trace.zip").exists()
        assert context.tracing.stopped == [None]  # stopped without writing a trace
    assert context.closed


def test_on_keeps_them_for_a_passing_test_too(tmp_path):
    context, session = _open(Recording(video="on", tracing="on", folder=tmp_path / "t" / "pi7"))
    kept = session.close(failed=False)
    assert [p.name for p in kept] == ["trace.zip", "0123abcd.webm"]


def test_video_and_tracing_follow_their_own_modes(tmp_path):
    folder = tmp_path / "t" / "pi7"
    context, session = _open(Recording(video="off", tracing="on", folder=folder))
    assert "record_video_dir" not in context.args
    assert session.close() == [folder / "trace.zip"]


def test_an_unknown_mode_is_refused():
    with pytest.raises(ValueError, match="--video 'sometimes'"):
        Recording(video="sometimes", folder=Path("x"))


def test_a_recording_with_nowhere_to_go_is_refused():
    with pytest.raises(ValueError, match="folder"):
        Recording(tracing="on")


def test_a_board_page_keeps_its_trace_only_in_a_disruptive_test(tmp_path):
    from e2e.session import board_recording

    plain = board_recording("retain-on-failure", "retain-on-failure", disruptive=False, folder=tmp_path)
    assert (plain.video, plain.tracing) == ("retain-on-failure", "off")
    reset = board_recording("retain-on-failure", "retain-on-failure", disruptive=True, folder=tmp_path)
    assert (reset.video, reset.tracing) == ("retain-on-failure", "retain-on-failure")
    off = board_recording("off", "off", disruptive=True, folder=tmp_path)
    assert (off.video, off.tracing) == ("off", "off")
