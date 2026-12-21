"""A session that ran live tests and passed none ends "nothing observed", exit code 6, not green (#56)."""

import re
from pathlib import Path

import pytest

from e2e import observed

pytest_plugins = ["pytester"]

WORKFLOW = Path(__file__).parents[2] / ".github" / "workflows" / "e2e.yml"

CONFTEST = """
from e2e import observed


def pytest_configure(config):
    config.addinivalue_line("markers", "live: talks to a production site")
    config.pluginmanager.register(observed.Observed(), "e2e-observed")
"""


def _session(pytester, tests: str):
    pytester.makeconftest(CONFTEST)
    pytester.makepyfile("import pytest\n\n" + tests)
    return pytester.runpytest("-p", "no:playwright")


LIVE_SKIP = "@pytest.mark.live\ndef test_busy():\n    pytest.skip('every board of its kind was in use')\n"
LIVE_PASS = "@pytest.mark.live\ndef test_seen():\n    pass\n"


def test_the_exit_code_is_none_of_pytests_own():
    assert observed.EXIT_CODE not in (0, 1, 2, 3, 4, 5)


def test_a_session_whose_live_tests_all_skipped_exits_nothing_observed(pytester):
    result = _session(pytester, LIVE_SKIP + "\n" + LIVE_SKIP.replace("test_busy", "test_busy_too"))
    assert result.ret == observed.EXIT_CODE
    result.stdout.fnmatch_lines(["*nothing observed: 2 live tests ran and none passed*"])


def test_one_live_test_passed_is_something_observed(pytester):
    result = _session(pytester, LIVE_SKIP + "\n" + LIVE_PASS)
    assert result.ret == 0
    assert "nothing observed" not in result.stdout.str()


def test_a_failure_stays_a_failure_not_nothing_observed(pytester):
    result = _session(pytester, LIVE_SKIP + "\n@pytest.mark.live\ndef test_broken():\n    assert False\n")
    assert result.ret == 1
    assert "nothing observed" not in result.stdout.str()


def test_a_passed_live_test_with_a_teardown_error_is_a_failure(pytester):
    tests = (
        "@pytest.fixture\ndef leaves_a_window():\n    yield\n    raise AssertionError('window left behind')\n\n"
        "@pytest.mark.live\ndef test_seen(leaves_a_window):\n    pass\n"
    )
    assert _session(pytester, tests).ret == 1


def test_a_passing_test_that_is_not_live_does_not_count_even_with_live_in_its_id(pytester):
    tests = LIVE_SKIP + "\n@pytest.mark.parametrize('x', ['live'])\ndef test_unit(x):\n    pass\n"
    assert _session(pytester, tests).ret == observed.EXIT_CODE


@pytest.mark.parametrize("option", ["--collect-only", "--setup-plan"])
def test_a_listing_is_not_a_session_that_observed_nothing(pytester, option):
    pytester.makeconftest(CONFTEST)
    pytester.makepyfile("import pytest\n\n" + LIVE_PASS)
    assert pytester.runpytest("-p", "no:playwright", option).ret == 0


def test_a_session_with_no_live_tests_is_left_alone(pytester):
    result = _session(pytester, "def test_unit():\n    pass\n\ndef test_skipped():\n    pytest.skip('x')\n")
    assert result.ret == 0


def test_an_expected_failure_is_not_something_observed(pytester):
    tests = "@pytest.mark.live\n@pytest.mark.xfail(reason='known')\ndef test_known():\n    assert False\n"
    assert _session(pytester, tests).ret == observed.EXIT_CODE


def test_the_workflow_fails_a_step_named_nothing_observed_on_that_exit_code():
    text = WORKFLOW.read_text()
    assert f'if [ "$rc" -eq {observed.EXIT_CODE} ]; then' in text
    assert re.search(
        rf"- name: {observed.STEP}\n(?:\s+#.*\n)*\s+if: \$\{{\{{ steps\.suite\.outputs\.observed == 'false' \}}\}}",
        text,
    )
    assert "id: suite" in text


@pytest.mark.parametrize(
    ("live", "passed", "status", "expected"),
    [(2, 0, 0, True), (2, 1, 0, False), (2, 0, 1, False), (0, 0, 0, False), (0, 0, 5, False)],
)
def test_nothing_observed_needs_live_tests_none_passed_and_nothing_failed(live, passed, status, expected):
    assert observed.nothing_observed(live, passed, status) is expected
