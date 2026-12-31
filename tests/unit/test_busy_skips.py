"""A visitor on the shared terminal is a skip; a dead terminal is a failure; evidence is never hidden.

Covers the two scheduled tests, the board_page fixture (through a nested
pytest whose fakes stand in for the browser), and the skip helper.
"""

from pathlib import Path

import pytest

import tests.shared.test_board_page_basics as basics
import tests.shared.test_direct_ssh as ssh
from e2e import ipv6, journeys
from e2e.evidence import EvidenceLog
from e2e.terminal import TerminalBusy
from tests.busy import skip_for_busy_terminal

pytest_plugins = ["pytester"]

BUSY = TerminalBusy("a visitor is using the terminal: 'sudo apt install pipx' is on the shell's line")
INDEX_HTML = Path(__file__).parents[2] / "fixtures" / "html" / "welland-fpgas-index-2026-10-04.html"
FLEET_LIST = Path(__file__).parents[2] / "fixtures" / "json" / "welland-registry-2026-10-04.json"


def _failing_evidence():
    log = EvidenceLog()
    log.claim("every board tried was working", False, detail="skipped: pi1: dead")
    return log


# -- the helper ------------------------------------------------------------------------------------------------


def test_the_helper_skips_with_the_reason_when_nothing_failed():
    with pytest.raises(pytest.skip.Exception, match="a visitor is using the terminal"):
        skip_for_busy_terminal(EvidenceLog(), BUSY)


def test_the_helper_fails_instead_of_skipping_when_evidence_already_failed():
    with pytest.raises(pytest.fail.Exception, match="every board tried was working"):
        skip_for_busy_terminal(_failing_evidence(), BUSY)


# -- the two scheduled tests -------------------------------------------------------------------------------------


class _OneBoard:
    """board_page with one board and nothing to stand in for it: a busy terminal ends in next_idle's skip."""

    def __init__(self, evidence):
        self.evidence = evidence

    def __call__(self):
        return object()

    def next_idle(self, session, exc):
        skip_for_busy_terminal(self.evidence, exc)


def _stub(monkeypatch, name, effect):
    def fake(*_args, **_kwargs):
        if effect is not None:
            raise effect

    monkeypatch.setattr(journeys, name, fake)


def _run_basics(monkeypatch, terminal_effect, evidence=None):
    _stub(monkeypatch, "camera_is_live", None)
    _stub(monkeypatch, "camera_and_terminal_are_large_enough", None)
    _stub(monkeypatch, "terminal_reaches_the_board", terminal_effect)
    evidence = evidence or EvidenceLog()
    basics.test_a_board_page_gives_you_a_live_camera_and_a_working_terminal(_OneBoard(evidence), evidence)


def _run_ssh(monkeypatch, effect, evidence=None):
    _stub(monkeypatch, "direct_ssh_works", effect)
    evidence = evidence or EvidenceLog()
    ssh.test_ssh_instructions_on_the_page_let_you_log_in(_OneBoard(evidence), evidence, None)


def _run_ssh6(monkeypatch, effect, evidence=None):
    monkeypatch.setattr(ipv6, "why_not", lambda site: "")
    _stub(monkeypatch, "direct_ssh_works_over_ipv6", effect)
    evidence = evidence or EvidenceLog()
    ssh.test_the_same_command_logs_in_over_ipv6(None, _OneBoard(evidence), evidence, None)


def test_without_ipv6_the_login_is_skipped_before_a_board_is_opened(monkeypatch):
    monkeypatch.setattr(ipv6, "why_not", lambda site: "no IPv6 route")

    def board_page():
        raise AssertionError("a board was opened")

    with pytest.raises(pytest.skip.Exception, match="was not tried: no IPv6 route"):
        ssh.test_the_same_command_logs_in_over_ipv6(None, board_page, EvidenceLog(), None)


@pytest.mark.parametrize("run", [_run_basics, _run_ssh, _run_ssh6])
def test_a_busy_terminal_skips_the_scheduled_test(monkeypatch, run):
    with pytest.raises(pytest.skip.Exception, match="a visitor is using the terminal"):
        run(monkeypatch, BUSY)


@pytest.mark.parametrize("run", [_run_basics, _run_ssh, _run_ssh6])
def test_a_dead_terminal_still_fails_the_scheduled_test(monkeypatch, run):
    """A ground-truth failure is an AssertionError out of the journey; it must not be turned into a skip."""
    with pytest.raises(AssertionError, match="the web terminal reaches a shell prompt"):
        run(monkeypatch, AssertionError("the web terminal reaches a shell prompt"))


@pytest.mark.parametrize("run", [_run_basics, _run_ssh, _run_ssh6])
def test_a_busy_terminal_does_not_hide_evidence_that_already_failed(monkeypatch, run):
    with pytest.raises(pytest.fail.Exception, match="did not hold"):
        run(monkeypatch, BUSY, _failing_evidence())


# -- the board_page fixture --------------------------------------------------------------------------------------

CONFTEST = '''
import json
from pathlib import Path

import pytest

import tests.shared.conftest as shared
from e2e.evidence import EvidenceLog
from e2e.picker import OnDead
from e2e.terminal import TerminalBusy
from tests.conftest import _require_ground_truth  # noqa: F401 - the real check, for tests marked live
from tests.shared.conftest import board_page  # noqa: F401


@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    setattr(item, f"rep_{{call.when}}", outcome.get_result())


HTML = Path({index!r}).read_text()


class _Response:
    ok = True

    def __init__(self, text):
        self._text = text

    def text(self):
        return self._text


FLEET_LIST = Path({fleet_list!r}).read_text()


class _Request:
    reads = 0

    def get(self, url):
        # the site's /fleet/registry.json, with each machine's cameras as the test says (listed unless it says not)
        assert url.endswith("/fleet/registry.json"), url
        _Request.reads += 1
        print(f"REGISTRY READ {{_Request.reads}}")
        doc = json.loads(FLEET_LIST)
        for machine in doc["machines"]:
            machine["cameras"] = [1] if {cameras!r}.get(machine["serial"], True) else []
            machine["label"] = {labels!r}.get(machine["serial"], machine["label"])
        return _Response(json.dumps(doc))


class Page:
    request = _Request()

    def goto(self, *args, **kwargs):
        pass

    def content(self):
        return HTML


class Terminal:
    def __init__(self, board):
        self.board = board

    def wait_for_prompt(self, timeout=60):
        if self.board.hostname in {busy_hosts!r}:
            raise TerminalBusy(f"a visitor is using the terminal of {{self.board.hostname}}")
        if {raises!r} != "None":  # "None": a terminal that is ready
            raise {raises}

    def joined_window(self):
        return {joined!r}  # None: setup-pi's login, a window of its own (#74)

    def own_window_evidence(self):
        return "its own window: setup-pi's join hint came on tmux's status row 0.4 s after the connection opened"

    def leave(self):
        from e2e.terminal import Leaving

        return Leaving(*{left_by_host!r}.get(self.board.hostname, {left!r}))


class Camera:
    def __init__(self, board):
        self.board = board

    def check_live_with_recovery(self, timeout=60):
        if self.board.has_camera is False:
            raise AssertionError("the camera of a board with none was consulted")
        return {camera_live}, "clock did not advance"


class Session:
    def __init__(self, board):
        self.board = board
        self.terminal = Terminal(board)
        self.camera = Camera(board)

    def snapshot(self, path):
        print(f"[snapshot] {{path.name}}")

    def close(self, failed=False):
        print(f"[close] {{self.board.hostname}} failed={{failed}}")
        if self.board.hostname in {close_raises!r}:
            raise RuntimeError(f"Target page, context or browser has been closed ({{self.board.hostname}})")
        return []


shared.open_board = lambda browser, args, site, board, recording=None: Session(board)


@pytest.fixture
def evidence():
    log = EvidenceLog()
    {preload}
    return log


@pytest.fixture
def browser(): return None
@pytest.fixture
def browser_context_args(): return {{}}
@pytest.fixture
def browser_identity(): return ""
@pytest.fixture
def page(): return Page()
@pytest.fixture
def site():
    class S:
        index_url = "x"

        def url(self, path):
            return "https://site.example" + path
    return S()
@pytest.fixture
def seed(): return 1
@pytest.fixture
def on_dead(): return OnDead.{on_dead}
@pytest.fixture
def output_dir(tmp_path): return tmp_path
@pytest.fixture
def boards_wanted(): return {wanted!r}
@pytest.fixture
def boards_resolved():
    from e2e.board_names import Machine, Resolved
    resolved = {{h: Machine(h, pi, (), "", False) for h, pi in {resolved!r}.items()}}
    return Resolved(frozenset(resolved), [], resolved)
@pytest.fixture
def disruption_guard(): return None
'''


def _nested(
    pytester,
    raises,
    preload="pass",
    camera_live=True,
    cameras=None,
    on_dead="FAIL",
    wanted=(),
    left=(True, "closed window 3; tmux's bar now reads '[default-30:h*'"),
    busy_hosts=(),
    labels=None,
    test="def test_it(board_page):\n    board_page()\n",
    joined=None,
    resolved=None,
    left_by_host=None,
    close_raises=(),
):
    pytester.makeconftest(
        CONFTEST.format(
            index=str(INDEX_HTML),
            raises=raises,
            preload=preload,
            camera_live=camera_live,
            cameras=cameras or {},
            labels=labels or {},
            fleet_list=str(FLEET_LIST),
            on_dead=on_dead,
            wanted=set(wanted),
            left=left,
            left_by_host=left_by_host or {},
            close_raises=set(close_raises),
            busy_hosts=set(busy_hosts),
            joined=joined,
            resolved=resolved or {},
        )
    )
    pytester.makepyfile(test)
    return pytester.runpytest("-p", "no:playwright", "-rs", "-s")


def test_a_visitor_typing_when_the_fixture_looks_skips_the_test_with_the_reason(pytester):
    result = _nested(pytester, "TerminalBusy('a visitor is using the terminal: it is typing')")
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(
        [
            "SKIPPED*every board of its kind was in use by a visitor:",
            "  pi-sw2-p47: a visitor is using the terminal: it is typing",
            "  pi-sw2-p46: a visitor is using the terminal: it is typing",
        ]
    )


def test_a_terminal_with_no_prompt_still_fails_the_test_in_the_fixture(pytester):
    result = _nested(pytester, "TimeoutError('no shell prompt within 45s')")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*no usable board*", "*the web terminal never reached a prompt*"])


def test_a_visitor_typing_does_not_hide_evidence_that_already_failed_in_the_fixture(pytester):
    result = _nested(
        pytester,
        "TerminalBusy('a visitor is using the terminal: it is typing')",
        preload="log.claim('every board tried was working', False, detail='pi1: dead')",
    )
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*every board tried was working*"])


def test_a_test_whose_terminal_window_closes_passes(pytester):
    result = _nested(pytester, "None")
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(
        [
            # Before anything is typed, the log says why the window is the login's own (#74).
            "*[[]e2e[]] pi-sw2-p4*: the web terminal is in its own window: setup-pi's join hint came*",
            "*the web terminal closed window 3*",
        ]
    )


def test_a_window_left_behind_on_the_board_fails_the_test_and_says_which(pytester):
    """Typing the exit and hoping is not enough: a window that stays is an error, naming the board and why."""
    said = "typed the guarded exit, but after 10 s window 3 is still there"
    result = _nested(pytester, "None", left=(False, said))
    result.assert_outcomes(passed=1, errors=1)
    result.stdout.fnmatch_lines(["*WindowLeftBehind*left its web terminal window behind*pi-sw2-p4*: " + said + "*"])


def test_a_login_that_joined_a_window_makes_the_board_unusable_and_leaves_nothing_behind(pytester):
    """ps1, run 51139814306 (#74): the board is not used, the reason is plain, and no WindowLeftBehind."""
    joined = "the login joined a window that is not its own: the site's tmux does not give each login a window"
    result = _nested(pytester, "None", joined=joined, left=(True, "has no window of its own to close: " + joined))
    result.assert_outcomes(failed=1, errors=0)
    result.stdout.fnmatch_lines(
        ["*no usable board*", "*the web terminal the login joined a window that is not its own*"]
    )
    assert "WindowLeftBehind" not in result.stdout.str()


def test_text_on_the_line_of_a_joined_window_is_no_visitor_to_skip_for(pytester):
    """A busy line in a window the login did not make: not usable, with the reason; never a visitor skip (#74)."""
    joined = "the login joined a window that is not its own: the site's tmux does not give each login a window"
    result = _nested(
        pytester, "None", busy_hosts={"pi-sw2-p47", "pi-sw2-p46"}, joined=joined,
        left=(True, "has no window of its own to close: " + joined),
    )
    result.assert_outcomes(failed=1, errors=0)
    result.stdout.fnmatch_lines(["*no usable board*", "*the web terminal the login joined a window*"])
    assert "every board of its kind was in use by a visitor" not in result.stdout.str()


@pytest.mark.parametrize("run", [_run_basics, _run_ssh, _run_ssh6])
def test_a_broken_terminal_is_never_turned_into_a_skip(monkeypatch, run):
    from e2e.terminal import TerminalLost

    with pytest.raises(TerminalLost):
        run(monkeypatch, TerminalLost("the shell's line is broken ('Stale file handle')"))


def test_a_dead_camera_fails_even_when_the_terminal_is_busy(pytester):
    """The camera is checked first, so a busy terminal cannot hide a board with no picture."""
    result = _nested(
        pytester, "TerminalBusy('a visitor is using the terminal: it is typing')", camera_live=False
    )
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*no usable board*", "*the camera feed never went live*"])


def test_a_live_camera_and_a_busy_terminal_still_skip(pytester):
    result = _nested(pytester, "TerminalBusy('a visitor is using the terminal: it is typing')", camera_live=True)
    result.assert_outcomes(skipped=1)


# -- a board with no camera ----------------------------------------------------------------------------------------

READY = "TerminalBusy('a visitor is using the terminal: it is typing')"
P46, P47 = "0cd35697db04a4ab", "285df3f84af242d0"  # their serials in the fleet list fixture
NO_CAMERA_P46 = {P46: False}
NO_CAMERA_BOTH = {P46: False, P47: False}


def test_the_fixture_picks_a_board_with_a_camera_and_says_why(pytester):
    result = _nested(pytester, READY, cameras=NO_CAMERA_P46)
    result.assert_outcomes(skipped=1)  # the busy terminal skip, reached on the camera board
    result.stdout.fnmatch_lines(["*picked pi-sw2-p47: has a camera; seed 1; 1 of 2 boards have a camera*"])
    assert "pi-sw2-p46" not in result.stdout.str().replace("pi-sw2-p46.html", "")


def test_a_board_with_no_camera_is_tested_for_the_page_and_terminal_without_a_camera_failure(pytester):
    """Both boards lack a camera: the terminal is still reached, and no camera failure is reported."""
    result = _nested(pytester, READY, cameras=NO_CAMERA_BOTH)
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(["*picked pi-sw2-p4*: has no camera, tried after the boards that have one*"])
    assert "feed never went live" not in result.stdout.str()


def test_naming_a_camera_less_board_with_boards_tests_it_and_says_so(pytester):
    result = _nested(pytester, READY, cameras=NO_CAMERA_P46, wanted={"pi-sw2-p46"})
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(["*picked pi-sw2-p46: named by --boards; has no camera; seed 1; 1 of 2 boards*"])


def test_a_dead_terminal_on_a_camera_less_board_still_fails(pytester):
    result = _nested(pytester, "TimeoutError('no shell prompt within 45s')", cameras=NO_CAMERA_BOTH)
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*the web terminal never reached a prompt*"])


def test_a_slow_camera_on_a_board_that_has_one_stays_a_failure_and_is_not_passed_over(pytester):
    """The picked board has a camera that never goes live; the camera-less board is not a way out of that."""
    result = _nested(pytester, READY, camera_live=False, cameras=NO_CAMERA_P46)
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*pi-sw2-p47 is not usable: the camera feed never went live*"])
    assert "picked pi-sw2-p46" not in result.stdout.str()


def test_with_on_dead_retry_the_camera_less_board_is_reached_only_after_the_camera_board_failed(pytester):
    result = _nested(pytester, READY, camera_live=False, cameras=NO_CAMERA_P46, on_dead="RETRY")
    out = result.stdout.str()
    assert out.index("pi-sw2-p47 is not usable") < out.index("picked pi-sw2-p46")


# -- a busy board: the next idle board of its kind stands in (#56) ------------------------------------------------

SAYS_WHICH = "def test_it(board_page):\n    print('ON', board_page().board.hostname)\n"


def test_a_busy_board_is_passed_over_for_the_next_idle_board_of_its_kind(pytester):
    result = _nested(pytester, "None", busy_hosts={"pi-sw2-p47"}, test=SAYS_WHICH)
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(
        [
            "*pi-sw2-p47 is in use by a visitor; trying the next idle board of its kind*",
            "*testing on pi-sw2-p46*",
            "*ON pi-sw2-p46*",
        ]
    )


def test_a_board_of_another_kind_never_stands_in(pytester):
    """p46 has no camera, p47 has one: they are different kinds, so p47 busy is a skip, not a test of p46."""
    result = _nested(pytester, "None", busy_hosts={"pi-sw2-p47"}, cameras={P46: False}, test=SAYS_WHICH)
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(["SKIPPED*every board of its kind was in use by a visitor:", "  pi-sw2-p47: *"])


def test_a_visitor_arriving_during_the_test_moves_it_to_the_next_idle_board(pytester):
    test = (
        "from e2e.terminal import TerminalBusy\n"
        "from tests.busy import on_an_idle_board\n"
        "def test_it(board_page, evidence):\n"
        "    def journey(session):\n"
        "        if session.board.hostname == 'pi-sw2-p47':\n"
        "            raise TerminalBusy('a visitor came to pi-sw2-p47')\n"
        "        print('JOURNEY ON', session.board.hostname)\n"
        "    on_an_idle_board(board_page, evidence, journey)\n"
    )
    result = _nested(pytester, "None", test=test)
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["*pi-sw2-p47 is in use by a visitor*", "*JOURNEY ON pi-sw2-p46*"])


def test_the_runs_lines_about_a_board_lead_with_its_label(pytester):
    """#62: a board the registry labels is named by its label, the hostname after it, in every [e2e] line."""
    labels = {P47: "acorn-holly 0x00200c8664b04854 on Pi 5 2 GB 285df3f84af242d0"}
    result = _nested(pytester, "TerminalBusy('a visitor is using the terminal: it is typing')", labels=labels)
    result.stdout.fnmatch_lines([
        "*picked acorn-holly 0x00200c8664b04854 on Pi 5 2 GB 285df3f84af242d0 at pi-sw2-p47: *",
        "*acorn-holly 0x00200c8664b04854 on Pi 5 2 GB 285df3f84af242d0 at pi-sw2-p47 is in use by a visitor; *",
    ])
    result = _nested(pytester, READY, camera_live=False, cameras=NO_CAMERA_P46, labels=labels)
    result.stdout.fnmatch_lines(["*acorn-holly 0x00200c8664b04854 on Pi 5 2 GB 285df3f84af242d0 at pi-sw2-p47 is not "
                                 "usable: the camera feed never went live*"])


def test_the_index_claim_lists_the_boards_by_label(pytester):
    """#80: the ledger's "the index page lists at least one board" names each board by its label."""
    labels = {P47: "acorn-holly 0x00200c8664b04854 on Pi 5 2 GB 285df3f84af242d0"}
    test = "import pytest\n\n\n@pytest.mark.live\ndef test_it(board_page):\n    board_page()\n"
    result = _nested(pytester, "None", labels=labels, test=test)
    result.stdout.fnmatch_lines(["*listed: *('acorn-holly 0x00200c8664b04854 on Pi 5 2 GB 285df3f84af242d0 at "
                                 "pi-sw2-p47', *"])


def test_a_visitor_on_every_board_during_the_test_skips_naming_each(pytester):
    test = (
        "from e2e.terminal import TerminalBusy\n"
        "from tests.busy import on_an_idle_board\n"
        "def test_it(board_page, evidence):\n"
        "    def journey(session):\n"
        "        raise TerminalBusy(f'a visitor came to {session.board.hostname}')\n"
        "    on_an_idle_board(board_page, evidence, journey)\n"
    )
    result = _nested(pytester, "None", test=test)
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(
        ["SKIPPED*every board of its kind*", "*a visitor came to pi-sw2-p47*", "*a visitor came to pi-sw2-p46*"]
    )


def test_a_window_left_only_for_a_visitor_is_reported_not_failed_and_listed_in_the_summary(pytester, monkeypatch):
    """Listed by the board's label (the fleet registry's), never by its port, with the time."""
    summary = pytester.path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    said = "typed nothing, so window 1 stays: a visitor is using the terminal"
    labels = {P47: "Pi 5 2 GB 285df3f84af242d0"}
    result = _nested(pytester, "None", left=(False, said, "sudo apt install pipx"), labels=labels)
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(
        [
            "*picked Pi 5 2 GB 285df3f84af242d0 at pi-sw2-p47: *",
            "*testing on Pi 5 2 GB 285df3f84af242d0 at pi-sw2-p47 (*",
            "*Pi 5 2 GB 285df3f84af242d0 at pi-sw2-p47, 20*-*-* *:*:* UTC: left for setup-pi's tidy: "
            "a visitor was on the line ('sudo apt install pipx')*"
        ]
    )
    listed = summary.read_text()
    assert listed.startswith("- Web terminal window Pi 5 2 GB 285df3f84af242d0 at pi-sw2-p47, ")
    assert "left for setup-pi's tidy" in listed


def test_a_window_left_with_no_visitor_named_still_fails(pytester):
    """The exemption needs the positive sign: a Leaving without a visitor's text is a window left behind."""
    said = "typed nothing, so window 1 stays: nothing was typed: the shell's line is unknown"
    result = _nested(pytester, "None", left=(False, said, ""))
    result.assert_outcomes(passed=1, errors=1)
    result.stdout.fnmatch_lines(["*WindowLeftBehind*" + said + "*"])


def test_a_board_standing_in_is_chosen_from_the_list_already_read_not_a_second_registry_read(pytester):
    """Read again, an unreadable registry would turn every board's camera to unknown, another kind (review of #61)."""
    test = (
        "from e2e.terminal import TerminalBusy\n"
        "from tests.busy import on_an_idle_board\n"
        "def test_it(board_page, evidence):\n"
        "    def journey(session):\n"
        "        if session.board.hostname == 'pi-sw2-p47':\n"
        "            raise TerminalBusy('a visitor came to pi-sw2-p47')\n"
        "        print('JOURNEY ON', session.board.hostname)\n"
        "    on_an_idle_board(board_page, evidence, journey)\n"
    )
    result = _nested(pytester, "None", test=test)
    result.assert_outcomes(passed=1)
    assert result.stdout.str().count("REGISTRY READ") == 1
    result.stdout.fnmatch_lines(["*JOURNEY ON pi-sw2-p46*"])


def test_each_fresh_call_chooses_afresh(pytester):
    test = "def test_it(board_page):\n    print('FIRST', board_page().board.hostname)\n" \
        "    print('SECOND', board_page().board.hostname)\n"
    result = _nested(pytester, "None", test=test)
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["*FIRST pi-sw2-p47*", "*SECOND pi-sw2-p47*"])


# -- a run given its boards (--boards) never moves to another (#56; tonight's canary) ------------------------------


def test_a_named_board_that_is_busy_is_never_stood_in_for_even_by_another_named_board(pytester):
    result = _nested(
        pytester, "None", busy_hosts={"pi-sw2-p47"}, wanted=("pi-sw2-p47", "pi-sw2-p46"), test=SAYS_WHICH
    )
    result.assert_outcomes(skipped=1)
    assert "ON pi-sw2-p46" not in result.stdout.str() and "testing on" not in result.stdout.str()
    result.stdout.fnmatch_lines(
        [
            "*pi-sw2-p47 is in use by a visitor; named by --boards, so no other stands in*",
            "SKIPPED*the board named by --boards was in use by a visitor:",
            "  pi-sw2-p47: *",
        ]
    )


def test_a_visitor_arriving_on_a_named_board_during_the_test_skips_naming_it(pytester):
    test = (
        "from e2e.terminal import TerminalBusy\n"
        "from tests.busy import on_an_idle_board\n"
        "def test_it(board_page, evidence):\n"
        "    def journey(session):\n"
        "        print('JOURNEY ON', session.board.hostname)\n"
        "        raise TerminalBusy(f'a visitor came to {session.board.hostname}')\n"
        "    on_an_idle_board(board_page, evidence, journey)\n"
    )
    result = _nested(pytester, "None", wanted=("pi-sw2-p47", "pi-sw2-p46"), test=test)
    result.assert_outcomes(skipped=1)
    assert result.stdout.str().count("JOURNEY ON") == 1
    result.stdout.fnmatch_lines(["SKIPPED*the board named by --boards was in use*", "*a visitor came to pi-sw2-p47*"])


def test_a_named_board_whose_label_is_no_longer_the_one_resolved_is_refused_before_its_page_opens(pytester):
    """#62: the label read when the board is about to be tested must be the one --boards resolved at the start."""
    labels = {P47: "Pi 5 2 GB 285df3f84af242d0"}
    result = _nested(pytester, READY, wanted={"pi-sw2-p47"}, labels=labels,
                     resolved={"pi-sw2-p47": "Pi 4 Model B 2 GB 10000000de0c73e5"})
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*refused: --boards named Pi 4 Model B 2 GB 10000000de0c73e5, at pi-sw2-p47 when the "
                                 "run started; the site's registry now gives pi-sw2-p47 'Pi 5 2 GB 285df3f84af242d0'*"])
    assert "picked" not in result.stdout.str()
    result = _nested(pytester, READY, wanted={"pi-sw2-p47"}, labels=labels,
                     resolved={"pi-sw2-p47": "Pi 5 2 GB 285df3f84af242d0"})
    assert "refused: --boards named" not in result.stdout.str()  # the same machine: its page is opened
    result.stdout.fnmatch_lines(["*picked Pi 5 2 GB 285df3f84af242d0 at pi-sw2-p47: named by --boards*"])


# -- a picture only of a test that failed (#83) -----------------------------------------------------------------

# Each nested test is marked live, so the real evidence check (tests/conftest.py) judges it after board_page's
# teardown: the outcome asserted is the one pytest reports, and the picture must follow it.
_LIVE = "import pytest\n\n\n@pytest.mark.live\n"
_OPEN = "def test_it(board_page, evidence):\n    board_page()\n"
_SEEN = "    evidence.ground_truth('the board answered', True)\n"
_CLAIM_FAILED = "    evidence.claim('the status box said so', False)\n"
_LEFT = (False, "typed the guarded exit, but after 10 s window 3 is still there")


@pytest.mark.parametrize(
    ("body", "outcome", "pictured", "left"),
    [
        (_OPEN + _SEEN, {"passed": 1}, False, None),
        (_OPEN + _SEEN + "    assert False, 'the clock stood still'\n", {"failed": 1}, True, None),
        (_OPEN + _SEEN + _CLAIM_FAILED, {"passed": 1, "errors": 1}, True, None),
        (_OPEN, {"passed": 1, "errors": 1}, True, None),  # nothing observed: the evidence check fails it
        (_OPEN + "    pytest.skip('a visitor arrived')\n", {"skipped": 1}, False, None),
        (_OPEN + "    pytest.xfail('a known failure')\n", {"xfailed": 1}, False, None),
        ("@pytest.mark.claim_only('a button')\n" + _OPEN, {"passed": 1}, False, None),
        (
            "@pytest.mark.claim_only('a button')\n" + _OPEN + "    evidence.claim('the status box said so', False)\n",
            {"passed": 1},
            False,
            None,
        ),
        (_OPEN + _SEEN, {"passed": 1, "errors": 1}, True, _LEFT),  # board_page's own teardown fails it
    ],
    ids=[
        "passed", "the-test-failed", "a-claim-did-not-hold", "nothing-observed", "skipped", "xfailed",
        "claim-only-passed", "claim-only-with-a-claim-that-did-not-hold", "window-left-behind",
    ],
)
def test_the_board_page_is_pictured_only_when_the_test_fails(pytester, body, outcome, pictured, left):
    kwargs = {"left": left} if left else {}
    result = _nested(pytester, "None", test=_LIVE + body, **kwargs)
    result.assert_outcomes(**outcome)
    assert ("[snapshot] pi-sw2-p4" in result.stdout.str()) is pictured, result.stdout.str()


def test_a_named_board_the_index_does_not_list_is_named_by_label(pytester):
    """#80: board_page hands choose() the resolved machines' labels, so the failure names the machine, not a port."""
    result = _nested(pytester, "None", wanted={"pi-sw2-p99"}, resolved={"pi-sw2-p99": "Pi 5 2 GB abc123"})
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*the machines --boards named were Pi 5 2 GB abc123 at pi-sw2-p99 when the run*"])


def test_a_window_left_on_a_later_board_keeps_the_recordings_of_the_boards_before_it(pytester):
    """Review of PR 105: every board page is closed only after every terminal is left, so the failure a later
    board's window causes reaches the close of an earlier board too (its video and trace are kept)."""
    said = "did not close window 4; tmux's bar now reads '[default-40:h- 4:bash*'"
    result = _nested(
        pytester,
        "None",
        busy_hosts={"pi-sw2-p47"},
        left_by_host={"pi-sw2-p46": (False, said)},
    )
    result.assert_outcomes(passed=1, errors=1)
    out = result.stdout.str()
    assert "is in use by a visitor; trying the next idle board of its kind" in out
    assert "[close] pi-sw2-p47 failed=True" in out
    assert "[close] pi-sw2-p46 failed=True" in out
    assert out.index("the web terminal " + said) < out.index("[close] pi-sw2-p47")


def test_a_close_that_raises_still_closes_the_pages_after_it_and_is_the_error(pytester):
    """Issue 46: the first board's close raises; the second board's page is still closed, and the close's error is
    the teardown's error."""
    result = _nested(pytester, "None", busy_hosts={"pi-sw2-p47"}, close_raises={"pi-sw2-p47"})
    result.assert_outcomes(passed=1, errors=1)
    out = result.stdout.str()
    assert "[close] pi-sw2-p46 failed=False" in out
    order = [out.index(line) for line in ("[close] pi-sw2-p47", "closing the board page raised", "[close] pi-sw2-p46")]
    assert order == sorted(order), out
    result.stdout.fnmatch_lines(["*RuntimeError: Target page, context or browser has been closed (pi-sw2-p47)*"])


def test_a_window_left_behind_is_the_error_even_when_a_close_raises(pytester):
    """Issue 46: a window left on the second board is still reported, and named first, when the first board's close
    raises; every page is closed before it is raised."""
    said = "did not close window 4; tmux's bar now reads '[default-40:h- 4:bash*'"
    result = _nested(
        pytester,
        "None",
        busy_hosts={"pi-sw2-p47"},
        left_by_host={"pi-sw2-p46": (False, said)},
        close_raises={"pi-sw2-p47"},
    )
    result.assert_outcomes(passed=1, errors=1)
    out = result.stdout.str()
    assert "[close] pi-sw2-p46 failed=True" in out
    result.stdout.fnmatch_lines(
        ["*WindowLeftBehind: the test left its web terminal window behind on the board: *" + said
         + "; closing * page also raised *Target page, context or browser has been closed (pi-sw2-p47)*"]
    )
