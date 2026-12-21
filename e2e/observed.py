"""A run that observed nothing does not end green (#56).

The scheduled run skips the upload and the power cycle, and the IPv6 login
skips wherever the runner has no IPv6. When the rest skip too (every board
of a kind in use by a visitor), the session would end with nothing failed
and nothing seen: a pass on absence. A pytest session that ran live tests
and passed none of them therefore exits with EXIT_CODE and says MESSAGE.

The workflow turns that exit code into a failed step named STEP, after a
suite step that succeeded, so whoever reads the job (the site's status page,
fpgas.online-site issue 275; e2e.run_alarm) can tell "nothing observed" from
a board fault by the failed step's name.
"""

EXIT_CODE = 6  # pytest's own codes are 0 to 5
STEP = "Nothing observed"
MESSAGE = "nothing observed"


def nothing_observed(live_tests: int, live_passed: int, exit_status: int) -> bool:
    """Whether a session that would end `exit_status` ran live tests and passed none: then it ends EXIT_CODE."""
    return exit_status == 0 and live_tests > 0 and live_passed == 0


class Observed:
    """The pytest plugin (tests/conftest.py registers it): counts the live tests that passed, and turns a session
    that ran live tests, passed none and failed none into EXIT_CODE with MESSAGE."""

    def __init__(self):
        self.live: set[str] = set()  # node ids of the live tests the session runs
        self.passed: set[str] = set()

    # Plain hooks, so this module needs no pytest import (e2e.run_alarm uses its names).
    def pytest_collection_finish(self, session):
        self.live = {item.nodeid for item in session.items if item.get_closest_marker("live")}

    def pytest_runtest_logreport(self, report):
        # Passed, and not as an expected failure that passed anyway: something was observed.
        if report.when == "call" and report.passed and report.nodeid in self.live and not hasattr(report, "wasxfail"):
            self.passed.add(report.nodeid)

    def pytest_sessionfinish(self, session, exitstatus):
        option = session.config.option
        if any(getattr(option, name, False) for name in ("collectonly", "setuponly", "setupplan")):
            return  # nothing was meant to run: a listing, not a session that observed nothing
        live = self.live
        if not nothing_observed(len(live), len(self.passed), int(exitstatus)):
            return
        session.exitstatus = EXIT_CODE
        line = f"{MESSAGE}: {len(live)} live tests ran and none passed (each skipped: the summary says why)"
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None:
            reporter.write_line(line, red=True, bold=True)
        else:
            print(line)
