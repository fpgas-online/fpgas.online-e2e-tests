"""A deploy that starts during a run: a failure it caused is a skip with the hold's text, not a site fault (#66).

The plan job reads the site's deploy hold once, at the start (e2e.deploy_hold).
A deploy can start after that, while the suite runs, and then a test fails on a
board that is restarting. So when a live test fails (in setup, call or
teardown), this re-reads the hold:

* held now: the failure becomes a skip whose reason is the hold's text. When
  every live test ends so, the session ends "nothing observed" (e2e.observed),
  which the alarm reads as not a board fault. Not a teardown error after a call
  that passed: skipping it would leave the test a pass, a result for a held site.
* not held, or the hold cannot be read: the failure stands as it was, with what
  the re-read said added to its report. A hold that cannot be read never
  excuses a failure.

Not registered with --deploy-hold ignore: a canary run during a deploy reports
what it saw.
"""

from __future__ import annotations

import pytest

from e2e import deploy_hold
from e2e.deploy_hold import HoldUnreadable

PREFIX = "a deploy started during the run"


class DeployHoldPlugin:
    def __init__(self, site: str, reader=None):
        self.site = site
        self.reader = reader or deploy_hold.read
        self.passed_calls: set[str] = set()  # node ids whose call phase passed

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item, call):
        outcome = yield
        report = outcome.get_result()
        if report.when == "call" and report.passed:
            self.passed_calls.add(item.nodeid)
        if not report.failed or item.get_closest_marker("live") is None:
            return
        if report.when == "teardown" and item.nodeid in self.passed_calls:
            report.sections.append(("deploy hold", "not re-read: the test's call passed, so this error stands"))
            return
        try:
            hold = self.reader(self.site)
        except HoldUnreadable as exc:
            report.sections.append(("deploy hold", f"re-read after this failure, it cannot be read: {exc}"))
            return
        if not hold.held:
            report.sections.append(("deploy hold", f"re-read after this failure: {hold.why}"))
            return
        reason = f"{PREFIX}: {hold.why}"
        print(f"\n[e2e] {item.nodeid} ({report.when}) failed while {reason}; a skip, not a failure")
        _, line, _ = item.location
        report.outcome = "skipped"
        report.longrepr = (str(item.path), (line or 0) + 1, f"Skipped: {reason}")
