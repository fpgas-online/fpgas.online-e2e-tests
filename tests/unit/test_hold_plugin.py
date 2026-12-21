"""A failure while a deploy has started since the plan read the hold is a skip with the hold's text (#66)."""

import pytest

from e2e.deploy_hold import Hold, HoldUnreadable
from e2e.hold_plugin import PREFIX, DeployHoldPlugin

pytest_plugins = ["pytester"]

CONFTEST = """
import os

from e2e import observed
from e2e.deploy_hold import Hold, HoldUnreadable
from e2e.hold_plugin import DeployHoldPlugin

READS = []


def reader(site):
    READS.append(site)
    state = os.environ["HOLD_STATE"]
    if state == "unreadable":
        raise HoldUnreadable("welland cannot tell whether a deploy is in progress: no root")
    return Hold(site, state == "held", f"{site}: the hold says {state}")


def pytest_configure(config):
    config.addinivalue_line("markers", "live: talks to a production site")
    config.pluginmanager.register(observed.Observed(), "e2e-observed")
    config.pluginmanager.register(DeployHoldPlugin("welland", reader), "e2e-deploy-hold")


def pytest_sessionfinish(session):
    print(f"READS={READS}")
"""

TESTS = """
import pytest


@pytest.fixture
def board():
    yield
    if "teardown" in __import__("os").environ.get("FAIL_IN", ""):
        raise RuntimeError("the terminal went away")


@pytest.mark.live
def test_journey(board):
    if "call" in __import__("os").environ.get("FAIL_IN", ""):
        raise AssertionError("no usable board: pi-sw2-p47 is not answering")


def test_unit():
    assert False, "a unit test is never excused"
"""


def _run(pytester, monkeypatch, state, fail_in="call"):
    monkeypatch.setenv("HOLD_STATE", state)
    monkeypatch.setenv("FAIL_IN", fail_in)
    pytester.makeconftest(CONFTEST)
    pytester.makepyfile(TESTS)
    return pytester.runpytest("-p", "no:playwright", "-ra", "-s")


def test_a_live_failure_while_held_is_a_skip_with_the_holds_text(pytester, monkeypatch):
    result = _run(pytester, monkeypatch, "held")
    result.assert_outcomes(skipped=1, failed=1)  # the unit test still fails
    result.stdout.fnmatch_lines([f"SKIPPED * {PREFIX}: welland: the hold says held"])
    assert "READS=['welland']" in result.stdout.str()  # read once: only for the live failure


def test_a_teardown_error_after_a_passed_call_stands_even_while_held(pytester, monkeypatch):
    # Skipping it would leave the test a pass: a result, and a green one, for a held site.
    result = _run(pytester, monkeypatch, "held", fail_in="teardown")
    outcomes = result.parseoutcomes()
    assert outcomes.get("passed") == 1 and outcomes.get("errors") == 1 and "skipped" not in outcomes
    result.stdout.fnmatch_lines(["*not re-read: the test's call passed, so this error stands*"])


def test_a_teardown_error_after_a_failed_call_is_a_skip_too_while_held(pytester, monkeypatch):
    result = _run(pytester, monkeypatch, "held", fail_in="call teardown")
    outcomes = result.parseoutcomes()
    assert outcomes.get("skipped") == 2 and "errors" not in outcomes and "passed" not in outcomes


@pytest.mark.parametrize("state", ["not held", "unreadable"])
def test_a_failure_stands_when_not_held_or_the_hold_cannot_be_read(pytester, monkeypatch, state):
    result = _run(pytester, monkeypatch, state)
    result.assert_outcomes(failed=2)
    said = "welland: the hold says not held" if state == "not held" else "it cannot be read: welland cannot tell"
    result.stdout.fnmatch_lines(["*deploy hold*", f"*{said}*"])


def test_a_session_whose_live_tests_all_ended_held_is_nothing_observed(pytester, monkeypatch):
    from e2e import observed

    monkeypatch.setenv("HOLD_STATE", "held")
    monkeypatch.setenv("FAIL_IN", "call")
    pytester.makeconftest(CONFTEST)
    pytester.makepyfile(TESTS.split("\n\ndef test_unit")[0])
    result = pytester.runpytest("-p", "no:playwright")
    assert result.ret == observed.EXIT_CODE


def test_the_suite_registers_it_unless_told_to_ignore_the_hold(pytestconfig):
    # This very session (tests/conftest.py) obeys by default.
    assert pytestconfig.getoption("--deploy-hold") == "obey"
    plugin = pytestconfig.pluginmanager.get_plugin("e2e-deploy-hold")
    assert isinstance(plugin, DeployHoldPlugin) and plugin.site == pytestconfig.getoption("--site")


def test_hold_and_unreadable_are_the_readers_own():
    assert Hold("welland", True, "x").held and issubclass(HoldUnreadable, Exception)
