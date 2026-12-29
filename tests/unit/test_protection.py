"""Which boards a run may touch: named explicitly, never protected, and nothing else opened.

The registry is a fixture: the site's /fleet/registry.json with the machines of the
2026-10-04 /fleet/ page (the same hostnames and serials; the fields that page did
not carry are null), and the same document with the protected device's hostname
changed, which is what a board re-patched or renamed looks like to a run.
"""

import json
from pathlib import Path

import pytest

from e2e import audit, journeys, protection
from e2e.board import Board
from e2e.picker import NoSuchBoard, choose
from e2e.protection import (
    DisruptionGuard,
    RegistryError,
    disruption_refusal,
    load_protected,
    parse_boards_option,
    parse_registry,
    read_registry,
    require_named_boards,
)
from e2e.site import Site, parse_boards

pytest_plugins = ["pytester"]

HTML = Path(__file__).parents[2] / "fixtures" / "html"
FLEET = (Path(__file__).parents[2] / "fixtures" / "json" / "welland-registry-2026-10-04.json").read_text()
SERIAL = "285df3f84af242d0"
SITE = Site("welland", "https://welland.fpgas.online")


def _board(hostname):
    return Board(hostname, 1, "")


def _hostname_of(serial, html=FLEET):
    return {s: h for h, s in parse_registry(html).items()}[serial]


# -- the protected list and the registry --------------------------------------------------------------------------


def test_the_protected_list_names_the_device_by_serial_with_label_and_reason():
    entry = load_protected()[SERIAL]
    assert entry.label == "acorn-holly"
    assert entry.reason == "Acorn reference board: kept in a known state for comparisons"


def test_a_protected_entry_missing_its_reason_is_an_error_not_a_shorter_list(tmp_path):
    path = tmp_path / "p.toml"
    path.write_text('[[protected]]\nserial = "1"\nlabel = "x"\n')
    with pytest.raises(ValueError, match="reason"):
        load_protected(path)


def test_the_registry_gives_each_hostname_its_serial():
    registry = parse_registry(FLEET)
    assert registry[_hostname_of(SERIAL)] == SERIAL
    assert all(len(serial) == 16 for serial in registry.values())


@pytest.mark.parametrize(
    "text",
    ['{"machines": []}', '{"machines": [{"serial": "0001", "hostname": ""}]}'],
)
def test_a_registry_with_no_named_machines_is_an_error(text):
    with pytest.raises(RegistryError, match="no machines"):
        parse_registry(text)


@pytest.mark.parametrize(
    "text",
    ["", "<html>the /fleet/ page</html>", '{"site": "welland"}', '{"machines": {"a": 1}}', '{"machines": [1]}'],
)
def test_a_text_that_is_not_the_registry_is_an_error(text):
    with pytest.raises(RegistryError, match="not the site's registry|not a list"):
        parse_registry(text)


def test_a_machine_with_no_serial_is_an_error_and_one_with_no_hostname_cannot_be_named():
    with pytest.raises(RegistryError, match="no serial"):
        parse_registry('{"machines": [{"hostname": "a", "serial": ""}]}')
    text = '{"machines": [{"hostname": "a", "serial": "0001"}, {"hostname": null, "serial": "0002"}]}'
    assert parse_registry(text) == {"a": "0001"}


def test_one_hostname_with_two_serials_is_an_error():
    text = '{"machines": [{"hostname": "a", "serial": "0001"}, {"hostname": "a", "serial": "0002"}]}'
    with pytest.raises(RegistryError, match="two serials"):
        parse_registry(text)


def _registered(*machines):
    """A registry document of (hostname, serial, condition) machines."""
    return json.dumps({"machines": [dict(zip(("hostname", "serial", "condition"), m, strict=True)) for m in machines]})


def test_a_machine_that_has_gone_does_not_dispute_its_old_hostname():
    """The registry keeps every machine it has seen. welland on 2026-12-12: five hostnames with two or three machines,
    at most one of them present, and every disruptive run was refused as "two serials" (#22)."""
    text = _registered(
        ("pi-sw2-p11", "00000000665fad00", "operational"),
        ("pi-sw2-p11", "64f48c65009558ab", "missing"),
        ("pi-sw2-p13", "0000000080863963", "missing"),
        ("pi-sw2-p13", "00000000c7fd25ca", "attention"),
        ("pi-sw2-p48", "10000000613a4524", "missing"),
        ("pi-sw2-p48", "10000000a8317fb6", "missing"),
    )
    assert parse_registry(text) == {"pi-sw2-p11": "00000000665fad00", "pi-sw2-p13": "00000000c7fd25ca"}
    guard = DisruptionGuard(SITE, fetch=lambda _url: text)
    assert guard.refusal(_board("pi-sw2-p11")) == ""
    assert "no machine present" in guard.refusal(_board("pi-sw2-p48"))


@pytest.mark.parametrize("condition", ["operational", "attention", "checking", None, "a word this suite does not know"])
def test_two_machines_present_on_one_hostname_are_still_an_error(condition):
    text = _registered(("a", "0001", "operational"), ("a", "0002", condition))
    with pytest.raises(RegistryError, match="two serials"):
        parse_registry(text)


def test_the_protected_device_is_refused_where_it_is_now_whoever_was_there_before():
    text = _registered(("a", "0001", "missing"), ("a", SERIAL, "checking"))
    assert "acorn-holly" in DisruptionGuard(SITE, fetch=lambda _url: text).refusal(_board("a"))



@pytest.mark.parametrize("order", [1, -1])
def test_a_protected_device_is_never_taken_to_be_gone(order):
    """It may be there but silent (its agent dead for six hours) while another machine registers at its hostname."""
    text = _registered(*[("a", SERIAL, "missing"), ("a", "0001", "operational"), ("b", "0002", "operational")][::order])
    guard = DisruptionGuard(SITE, fetch=lambda _url: text)
    assert "acorn-holly" in guard.refusal(_board("a"))
    assert guard.refusal(_board("b")) == ""  # only its own hostname is refused


# -- refusing the protected device ----------------------------------------------------------------------------------


def test_the_protected_device_is_refused_naming_its_label_and_reason_even_when_named():
    registry, protected = parse_registry(FLEET), load_protected()
    why = disruption_refusal(_board(_hostname_of(SERIAL)), registry, protected)
    assert "acorn-holly" in why and "known state for comparisons" in why


def test_another_board_may_be_disrupted():
    registry, protected = parse_registry(FLEET), load_protected()
    other = next(h for h, s in registry.items() if s != SERIAL)
    assert disruption_refusal(_board(other), registry, protected) == ""


def test_the_protected_device_is_still_refused_when_it_answers_to_another_hostname():
    """Identity is the serial, read at run time: renaming or re-patching the board does not unprotect it."""
    old = _hostname_of(SERIAL)
    moved = FLEET.replace(f'"hostname": "{old}"', '"hostname": "pi-sw9-p99"')
    assert old not in parse_registry(moved)
    guard = DisruptionGuard(SITE, fetch=lambda _url: moved)
    assert "acorn-holly" in guard.refusal(_board("pi-sw9-p99"))
    assert "identity is unknown" in guard.refusal(_board(old))  # the old name now names nothing


def test_a_named_machine_is_pinned_by_serial_and_another_at_its_hostname_is_refused():
    """Review of #62 (M2): --boards named the hardware, so a Pi plugged into its old port is not disrupted for it."""
    before = _registered(("a", "0001", "operational"), ("b", "0002", "operational"))
    replaced = _registered(("a", "0003", "operational"), ("c", "0001", "operational"), ("b", "0002", "operational"))
    pinned = {"a": "0001", "b": "0002"}
    assert DisruptionGuard(SITE, fetch=lambda _url: before, pinned=pinned).refusal(_board("a")) == ""
    guard = DisruptionGuard(SITE, fetch=lambda _url: replaced, pinned=pinned)
    assert guard.refusal(_board("a")) == (
        "--boards named the machine with serial 0001 at a when the run started, and the site's registry now has "
        "the machine with serial 0003 there; nothing disruptive is done to it"
    )
    assert guard.refusal(_board("b")) == ""  # still the machine named
    gone = _registered(("a", "0001", "missing"), ("b", "0002", "operational"))
    assert "now has no machine present there" in DisruptionGuard(SITE, fetch=lambda _url: gone,
                                                                 pinned=pinned).refusal(_board("a"))
    assert DisruptionGuard(SITE, fetch=lambda _url: before, pinned={"a": " 0001 "}).refusal(_board("a")) == ""


def test_a_board_the_registry_does_not_list_is_refused_as_unknown():
    guard = DisruptionGuard(SITE, fetch=lambda _url: FLEET)
    assert "identity is unknown" in guard.refusal(_board("no-such-board"))


def test_an_unreadable_registry_refuses_every_board_with_the_reason():
    def down(_url):
        raise OSError("connection refused")

    guard = DisruptionGuard(SITE, fetch=down)
    why = guard.refusal(_board("pi-sw2-p46"))
    assert "could not be read" in why and "connection refused" in why and "pi-sw2-p46" in why


def test_the_registry_is_read_afresh_for_every_answer():
    reads = []
    guard = DisruptionGuard(SITE, fetch=lambda url: reads.append(url) or FLEET)
    guard.refusal(_board("a"))
    guard.refusal(_board("b"))
    assert reads == ["https://welland.fpgas.online/fleet/registry.json"] * 2


def test_a_device_that_moves_onto_the_named_hostname_between_two_actions_is_refused_the_second_time():
    """The registry changes mid-run: the protected serial now answers to the hostname that was named."""
    named = next(h for h, s in parse_registry(FLEET).items() if s != SERIAL)
    protected_host = _hostname_of(SERIAL)
    # The protected device and the named board swap hostnames.
    def name(hostname):
        return f'"hostname": "{hostname}"'

    swapped = FLEET.replace(name(named), name("TMP")).replace(name(protected_host), name(named))
    moved = swapped.replace(name("TMP"), name(protected_host))
    pages = iter([FLEET, moved])
    guard = DisruptionGuard(SITE, fetch=lambda _url: next(pages))
    assert guard.refusal(_board(named)) == ""  # the first action: allowed
    assert "acorn-holly" in guard.refusal(_board(named))  # the second: the same hostname is now the protected device


def test_a_registry_that_fails_on_the_second_action_refuses_it():
    named = next(h for h, s in parse_registry(FLEET).items() if s != SERIAL)
    answers = iter([FLEET, OSError("connection reset")])

    def fetch(_url):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    guard = DisruptionGuard(SITE, fetch=fetch)
    assert guard.refusal(_board(named)) == ""
    why = guard.refusal(_board(named))
    assert "could not be read" in why and "connection reset" in why


# -- --boards parsing --------------------------------------------------------------------------------------------------


def test_boards_may_have_spaces_around_the_commas():
    assert parse_boards_option("pi-sw2-p46, pi-sw2-p47 ,  pi-sw2-p48") == {"pi-sw2-p46", "pi-sw2-p47", "pi-sw2-p48"}


def test_boards_not_given_is_no_restriction_but_boards_naming_nothing_is_an_error():
    assert parse_boards_option("") == set()
    for raw in (" ", ",", " , ,"):
        with pytest.raises(ValueError, match="names no board"):
            parse_boards_option(raw)


# -- the journeys ask just before they act -----------------------------------------------------------------------------


class _Acting:
    """A session with an identity check and an in-use check (here a marker: the press check is stubbed)."""

    def __init__(self, check, inuse_check=lambda nonce, ignore: None):
        self.refusal_check, self.inuse_check = check, inuse_check


@pytest.fixture
def asked(monkeypatch):
    """The presses the in-use check was asked before (e2e.presscheck, tested in test_presscheck)."""
    presses = []
    monkeypatch.setattr(journeys.presscheck, "check_before_press", lambda session, press: presses.append(press))
    return presses


def test_require_may_disrupt_passes_only_when_the_check_answers_nothing(asked):
    journeys.require_may_disrupt(_Acting(lambda: ""), "the Reset")
    assert asked == ["the Reset"]
    with pytest.raises(journeys.DisruptionRefused, match="refused: .*acorn-holly"):
        journeys.require_may_disrupt(_Acting(lambda: "x is the protected device acorn-holly"), "the Reset")
    assert asked == ["the Reset"]  # the in-use check is not asked of a board that may not be touched


def test_a_session_with_no_identity_check_is_refused(asked):
    with pytest.raises(journeys.DisruptionRefused, match="no identity check"):
        journeys.require_may_disrupt(_Acting(None), "the Reset")
    assert asked == []


def test_a_session_with_no_inuse_check_is_refused(asked):
    with pytest.raises(journeys.DisruptionRefused, match="no in-use check"):
        journeys.require_may_disrupt(_Acting(lambda: "", inuse_check=None), "the Reset")
    assert asked == []


def test_the_check_is_asked_again_each_time(asked):
    answers = iter(["", "moved onto a protected device"])
    session = _Acting(lambda: next(answers))
    journeys.require_may_disrupt(session, "the load")
    with pytest.raises(journeys.DisruptionRefused):
        journeys.require_may_disrupt(session, "the detach")
    assert asked == ["the load"]


@pytest.mark.parametrize(
    ("name", "action"),
    [
        ("upload_programs_the_board", "page.set_input_files"),
        # the Reset's click is in its middle part, which reset_power_cycles_the_board calls (issue 91)
        ("_reset_and_boot", "click_and_confirm(page, f\"#reset"),
    ],
)
def test_each_disruptive_journey_asks_immediately_before_its_action(name, action):
    import inspect

    source = inspect.getsource(getattr(journeys, name))
    assert source.index("require_may_disrupt(session, ") < source.index(action)


def test_the_registry_is_read_from_the_sites_public_fleet_page():
    assert read_registry(SITE, fetch=lambda url: FLEET if url.endswith("/fleet/registry.json") else "")


def test_the_real_disruption_guard_reads_the_protected_file():
    assert DisruptionGuard(SITE, fetch=lambda _u: FLEET).protected == load_protected(protection.PROTECTED_FILE)


# -- --boards and --disruptive ------------------------------------------------------------------


def test_disruptive_needs_named_boards():
    with pytest.raises(ValueError, match="--disruptive needs --boards"):
        require_named_boards(True, set())
    require_named_boards(True, {"pi-sw2-p46"})
    require_named_boards(False, set())


BOARDS = [Board("pi-sw2-p16", 16, ""), Board("pi-sw2-p29", 29, ""), Board("pi-sw2-p37", 37, "")]


def test_choose_picks_only_among_the_named_boards_that_are_listed():
    for seed in range(10):
        assert {b.hostname for b in choose(BOARDS, seed, wanted={"pi-sw2-p29", "pi-sw2-p99"})} == {"pi-sw2-p29"}


def test_choose_fails_naming_the_boards_when_none_of_them_is_listed():
    with pytest.raises(NoSuchBoard, match="pi-sw2-p99"):
        choose(BOARDS, 1, wanted={"pi-sw2-p99"})


# -- the audit's disruptive cells -----------------------------------------------------------


class _Session:
    board = Board("pi-sw2-p47", 47, "")


def _audit(monkeypatch, refusal=None, **kwargs):
    ran = []

    def fake(name, *_a, **_k):
        ran.append(name)
        return audit.Check(name=name, passed=True, detail="ok")

    monkeypatch.setattr(audit, "run_journey", fake)
    monkeypatch.setattr(journeys, "loadable_for", lambda _board: ("top.bit", []))
    return audit.audit_board(_Session(), None, refusal=refusal, **kwargs), ran


def test_a_refused_board_fails_its_disruptive_cells_and_runs_neither(monkeypatch):
    row, ran = _audit(monkeypatch, disruptive=True, refusal=lambda: "pi-sw2-p47 is the protected device acorn-holly: x")
    assert "upload" not in ran and "power cycle" not in ran and "camera" in ran
    for name in ("upload", "power cycle"):
        check = row.check(name)
        assert not check.passed and not check.skipped and check.detail.startswith("refused: ")
        assert "acorn-holly" in check.detail


def test_a_board_that_may_be_disrupted_runs_its_disruptive_cells(monkeypatch):
    _, ran = _audit(monkeypatch, disruptive=True, refusal=lambda: "")
    assert "upload" in ran and "power cycle" in ran


def test_without_disruptive_a_refusal_changes_nothing_the_cells_stay_skipped(monkeypatch):
    row, ran = _audit(monkeypatch, disruptive=False, refusal=lambda: "")
    assert row.check("upload").skipped and "upload" not in ran


# -- the shared tests' board_page fixture, with the browser faked ---------------------------------

CONFTEST = '''
from pathlib import Path

import pytest

import tests.shared.conftest as shared
from e2e.evidence import EvidenceLog
from e2e.picker import OnDead
from e2e.protection import DisruptionGuard
from e2e.site import Site
from tests.shared.conftest import board_page  # noqa: F401

INDEX = Path({index!r}).read_text()
FLEET = Path({fleet!r}).read_text()
OPENED = Path({opened!r})


class Page:
    def goto(self, *a, **k): pass
    def content(self): return INDEX


class Terminal:
    def wait_for_prompt(self, timeout=60): pass
    def joined_window(self): return None  # setup-pi's login: a window of its own (#74)
    def own_window_evidence(self): return "its own window: setup-pi's join hint came on tmux's status row"
    def leave(self):
        from e2e.terminal import Leaving
        return Leaving(True, "closed its window (fake)")


class Camera:
    def check_live_with_recovery(self, timeout=60): return True, "ticking"


class Session:
    def __init__(self, board):
        self.board, self.terminal, self.camera = board, Terminal(), Camera()
    def snapshot(self, path): pass
    def close(self, failed=False): return []


def fake_open_board(browser, args, site, board, recording=None):
    OPENED.write_text(OPENED.read_text() + board.hostname + "\\n" if OPENED.exists() else board.hostname + "\\n")
    return Session(board)


shared.open_board = fake_open_board


@pytest.fixture
def evidence(): return EvidenceLog()
@pytest.fixture
def browser(): return None
@pytest.fixture
def browser_context_args(): return {{}}
@pytest.fixture
def browser_identity(): return ""
@pytest.fixture
def page(): return Page()
@pytest.fixture
def site(): return Site("welland", "https://welland.fpgas.online")
@pytest.fixture
def seed(request): return int(request.config.getoption("--seed-for-test"))
@pytest.fixture
def on_dead(): return OnDead.FAIL
@pytest.fixture
def output_dir(tmp_path): return tmp_path
@pytest.fixture
def boards_wanted(request):
    return {{n for n in request.config.getoption("--boards-for-test").split(",") if n}}
@pytest.fixture
def boards_resolved():
    from e2e.board_names import Resolved
    return Resolved(frozenset())
@pytest.fixture
def disruption_guard(site): return DisruptionGuard(site, fetch=lambda url: FLEET)


def pytest_addoption(parser):
    parser.addoption("--seed-for-test", default="1")
    parser.addoption("--boards-for-test", default="")
'''

TEST = """
import pytest

def test_plain(board_page):
    board_page()

@pytest.mark.disruptive
def test_disruptive(board_page, monkeypatch):
    from e2e import journeys

    session = board_page()
    asked = []
    monkeypatch.setattr("e2e.inuse.check", lambda *a, **k: asked.append((a, k)) or "verdict")
    assert session.inuse_check("N" * 16, 12.5) == "verdict"  # the fixture attached the in-use check too
    ((args, kwargs),) = asked
    assert args[:2] == ("https://welland.fpgas.online", session.board.hostname)
    assert kwargs == {"nonce": "N" * 16, "uploads_ignore_s": 12.5}
    monkeypatch.setattr(journeys.presscheck, "check_before_press", lambda session, press: None)
    journeys.require_may_disrupt(session, "the Reset")  # the fixture attached the identity check to the session
"""


def _nested(pytester, *args, select):
    opened = pytester.path / "opened.txt"
    pytester.makeconftest(
        CONFTEST.format(
            index=str(HTML / "welland-fpgas-index-2026-10-04.html"),
            fleet=str(Path(__file__).parents[2] / "fixtures" / "json" / "welland-registry-2026-10-04.json"),
            opened=str(opened),
        )
    )
    pytester.makeini("[pytest]\nmarkers =\n    disruptive: x\naddopts = --strict-markers\n")
    pytester.makepyfile(TEST)
    result = pytester.runpytest("-p", "no:playwright", "-k", select, *args)
    return result, (opened.read_text().split() if opened.exists() else [])


def _listed():
    return [b.hostname for b in parse_boards((HTML / "welland-fpgas-index-2026-10-04.html").read_text())]


def test_a_shared_test_with_boards_opens_only_the_named_board_whatever_the_seed(pytester):
    named = "pi-sw2-p46"
    assert set(_listed()) == {named, _hostname_of(SERIAL)}  # the other listed board comes first under some seeds
    for seed in range(8):
        result, opened = _nested(pytester, f"--seed-for-test={seed}", f"--boards-for-test={named}", select="test_plain")
        result.assert_outcomes(passed=1)
        assert opened == [named]
        (pytester.path / "opened.txt").unlink()


def test_a_shared_test_with_boards_none_of_which_is_listed_fails_naming_them_and_opens_nothing(pytester):
    result, opened = _nested(pytester, "--boards-for-test=pi-sw9-p99", select="test_plain")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*pi-sw9-p99*"])
    assert opened == []


def test_a_disruptive_test_without_boards_fails_and_opens_nothing(pytester):
    result, opened = _nested(pytester, select="test_disruptive")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*never chooses its board*"])
    assert opened == []


def test_a_disruptive_test_on_the_protected_board_named_explicitly_is_refused_before_it_opens(pytester):
    result, opened = _nested(pytester, f"--boards-for-test={_hostname_of(SERIAL)}", select="test_disruptive")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*refused*acorn-holly*"])
    assert opened == []


def test_a_disruptive_test_on_another_named_board_runs_on_it(pytester):
    other = next(h for h in _listed() if h != _hostname_of(SERIAL) and h in parse_registry(FLEET))
    result, opened = _nested(pytester, f"--boards-for-test={other}", select="test_disruptive")
    result.assert_outcomes(passed=1)
    assert opened == [other]


def test_a_non_disruptive_test_may_use_the_protected_board_as_a_visitor_does(pytester):
    protected = _hostname_of(SERIAL)
    result, opened = _nested(pytester, f"--boards-for-test={protected}", select="test_plain")
    result.assert_outcomes(passed=1)
    assert opened == [protected]


def test_the_audit_asks_again_before_the_second_disruptive_cell(monkeypatch):
    """The board is fine for the upload and has become a protected device by the time of the power cycle."""
    answers = iter(["", "pi-sw2-p47 is the protected device acorn-holly: x"])
    row, ran = _audit(monkeypatch, disruptive=True, refusal=lambda: next(answers))
    assert "upload" in ran and "power cycle" not in ran
    assert row.check("power cycle").detail.startswith("refused: ") and not row.check("power cycle").skipped


def test_a_disruptive_audit_with_no_identity_check_refuses_both_cells(monkeypatch):
    row, ran = _audit(monkeypatch, disruptive=True)
    assert "upload" not in ran and "power cycle" not in ran
    assert "no identity check" in row.check("upload").detail


# -- the deploy hold, read again before each disruptive action (issue 96) --------------------------------------------


def _hold(held=None, unreadable=None):
    from e2e.deploy_hold import Hold, HoldUnreadable

    def read():
        if unreadable:
            raise HoldUnreadable(unreadable)
        return Hold("welland", held is not None, held or "welland is not held: tested")

    return read


def test_a_deploy_in_progress_refuses_the_disruption_even_for_a_listed_idle_board():
    text = _registered(("pi-sw2-p11", "00000000665fad00", "operational"))
    guard = DisruptionGuard(SITE, fetch=lambda _url: text, hold=_hold(held="welland: a deploy is in progress"))
    said = guard.refusal(_board("pi-sw2-p11"))
    assert "a deploy is in progress" in said and "nothing disruptive is done" in said


def test_a_hold_that_cannot_be_read_refuses_too():
    text = _registered(("pi-sw2-p11", "00000000665fad00", "operational"))
    guard = DisruptionGuard(SITE, fetch=lambda _url: text, hold=_hold(unreadable="HTTP 502"))
    assert "cannot be read (HTTP 502)" in guard.refusal(_board("pi-sw2-p11"))


def test_not_held_or_no_hold_reader_lets_the_other_checks_decide():
    text = _registered(("pi-sw2-p11", "00000000665fad00", "operational"))
    assert DisruptionGuard(SITE, fetch=lambda _url: text, hold=_hold()).refusal(_board("pi-sw2-p11")) == ""
    assert DisruptionGuard(SITE, fetch=lambda _url: text, hold=None).refusal(_board("pi-sw2-p11")) == ""


def test_the_suites_guard_reads_the_hold_unless_told_to_ignore_it():
    text = (Path(__file__).parents[2] / "tests" / "conftest.py").read_text()
    assert 'hold=(lambda: deploy_hold.read(site.name)) if obey else None' in text
    assert 'obey = pytestconfig.getoption("--deploy-hold") == "obey"' in text
