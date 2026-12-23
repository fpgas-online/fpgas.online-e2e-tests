"""The `disruptive` marker: skipped unless --disruptive, in one place (tests/conftest.py).

Run in a nested pytest (pytester) whose conftest reuses the suite's own option
and collection hook, so what is exercised is the real logic.
"""

from pathlib import Path

import pytest

pytest_plugins = ["pytester"]

# welland's registry of 23 Dec 2026 (trimmed): --boards is resolved through it at collection (#62).
REGISTRY = (Path(__file__).resolve().parents[2] / "fixtures/json/welland-registry-2026-12-23.json").read_text()

CONFTEST = """
from tests.conftest import (  # noqa: F401
    boards_resolved, boards_wanted, disruption_guard, pytest_addoption, pytest_collection_modifyitems, site,
)
"""

TESTS = """
import pytest

def test_plain():
    pass

@pytest.mark.disruptive
def test_cuts_power():
    pass

@pytest.mark.live
@pytest.mark.disruptive
def test_reprograms_the_fpga():
    pass
"""


@pytest.fixture
def registry_reads(monkeypatch):
    """The registry reads the nested run makes; each is answered with welland's registry of 23 Dec 2026."""
    reads = []

    def fetch(url):
        reads.append(url)
        return REGISTRY

    monkeypatch.setattr("e2e.protection.http_get", fetch)
    return reads


@pytest.fixture
def nested(pytester, registry_reads):
    pytester.makeconftest(CONFTEST)
    pytester.makeini("[pytest]\nmarkers =\n    live: x\n    disruptive: x\naddopts = -ra --strict-markers\n")
    pytester.makepyfile(TESTS)
    return pytester


def test_without_the_option_disruptive_tests_are_skipped_with_the_reason_and_never_run(nested):
    result = nested.runpytest("-v", "-p", "no:playwright")
    result.assert_outcomes(passed=1, skipped=2)
    result.stdout.fnmatch_lines(
        [
            "*::test_plain PASSED*",
            "*::test_cuts_power SKIPPED*",
            "*::test_reprograms_the_fpga SKIPPED*",
            "SKIPPED [[]1[]] *:6: needs --disruptive",
            "SKIPPED [[]1[]] *:10: needs --disruptive",
        ]
    )


def test_with_the_option_the_disruptive_tests_run(nested):
    result = nested.runpytest("--disruptive", "--boards", "pi-sw2-p46", "-p", "no:playwright")
    result.assert_outcomes(passed=3, skipped=0)


def test_the_option_is_off_by_default_and_the_reason_is_the_audits(pytester):
    from e2e.audit import NEEDS_DISRUPTIVE

    assert NEEDS_DISRUPTIVE == "needs --disruptive"


def test_the_real_shared_tests_carry_the_marker(pytestconfig):
    """The two shared tests that change a board are the marked ones."""
    import tests.shared.test_bitstream_upload as upload
    import tests.shared.test_board_page_basics as basics
    import tests.shared.test_direct_ssh as ssh
    import tests.shared.test_power_cycle as power

    def marked(fn):
        return any(m.name == "disruptive" for m in getattr(fn, "pytestmark", []))

    assert marked(upload.test_uploaded_bitstream_programs_the_fpga_and_changes_the_leds)
    assert marked(power.test_reset_button_power_cycles_the_board)
    assert not marked(basics.test_a_board_page_gives_you_a_live_camera_and_a_working_terminal)
    assert not marked(ssh.test_ssh_instructions_on_the_page_let_you_log_in)
    assert not marked(ssh.test_the_same_command_logs_in_over_ipv6)


def test_disruptive_without_boards_fails_before_any_test_runs_and_says_so(nested):
    """Never a skip and never a random board: the run is refused with the reason."""
    result = nested.runpytest("--disruptive", "-p", "no:playwright")
    assert result.ret != 0
    assert "--disruptive needs --boards" in result.stderr.str() + result.stdout.str()
    result.assert_outcomes()  # nothing passed, failed or was skipped: nothing ran


def test_boards_without_disruptive_changes_nothing_about_the_marker(nested):
    result = nested.runpytest("--boards", "pi-sw2-p46", "-p", "no:playwright")
    result.assert_outcomes(passed=1, skipped=2)


# -- --boards by label, resolved at collection (#62) ------------------------------------------------------------

WIRING = """
def test_wanted(boards_wanted, boards_resolved, disruption_guard):
    print("WANTED", sorted(boards_wanted))
    print("PINNED", sorted(disruption_guard.pinned.items()))
"""


@pytest.fixture
def wiring(pytester, registry_reads):
    pytester.makeconftest(CONFTEST)
    pytester.makeini("[pytest]\nmarkers =\n    live: x\n    disruptive: x\naddopts = -ra --strict-markers\n")
    pytester.makepyfile(WIRING)
    return pytester


def test_a_label_in_boards_is_resolved_at_collection_printed_and_pinned(wiring, registry_reads):
    result = wiring.runpytest("-s", "--boards", "acorn-willow 0x0054b48664b04854", "-p", "no:playwright")
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines([
        "*[[]e2e[]] --boards 'acorn-willow 0x0054b48664b04854': acorn-willow 0x0054b48664b04854 on Pi 5 2 GB "
        "0cd35697db04a4ab is at pi-sw2-p46 (the site's registry, read 20*-*-* *:*:* UTC)*",
        "*WANTED [[]'pi-sw2-p46'[]]",
        "PINNED [[]('pi-sw2-p46', '0cd35697db04a4ab')[]]",
    ])
    assert registry_reads == ["https://welland.fpgas.online/fleet/registry.json"]


def test_a_label_that_resolves_to_nothing_stops_the_run_before_any_test(wiring):
    result = wiring.runpytest("--boards", "acorn-nowhere 0x00", "-p", "no:playwright")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    assert "'acorn-nowhere 0x00' matches no machine" in result.stderr.str()
    result.assert_outcomes()  # nothing ran


def test_an_unreadable_registry_stops_a_run_given_boards(wiring, monkeypatch):
    def fetch(url):
        raise OSError("timed out")

    monkeypatch.setattr("e2e.protection.http_get", fetch)
    result = wiring.runpytest("--boards", "acorn-willow 0x0054b48664b04854", "-p", "no:playwright")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    assert "could not be read: timed out" in result.stderr.str()


def test_without_boards_the_registry_is_not_read_and_nothing_is_pinned(wiring, registry_reads):
    result = wiring.runpytest("-s", "-p", "no:playwright")
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["*WANTED [[][]]", "PINNED [[][]]"])
    assert registry_reads == []


def test_an_unknown_site_is_a_usage_error_only_when_boards_must_be_resolved(wiring, registry_reads):
    """Review of #62 (LOW 1): without --boards the site is not looked up at collection."""
    result = wiring.runpytest("--site", "nowhere", "--boards", "acorn-willow 0x0054b48664b04854", "-p", "no:playwright")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    assert "unknown site 'nowhere'" in result.stderr.str()
    assert registry_reads == []
    plain = wiring.runpytest("--site", "nowhere", "-p", "no:playwright", "-k", "nothing_matches_this")
    assert plain.ret == pytest.ExitCode.NO_TESTS_COLLECTED  # collection itself is fine
