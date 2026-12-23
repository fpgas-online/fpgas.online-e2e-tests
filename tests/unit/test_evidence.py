import pytest

from e2e.evidence import EvidenceKind, EvidenceLog, will_fail


def test_a_true_claim_is_recorded_as_a_claim():
    log = EvidenceLog()
    log.claim("status box says power off", True)
    assert [e.kind for e in log.entries] == [EvidenceKind.CLAIM]
    assert log.has_ground_truth is False


def test_a_true_ground_truth_is_recorded_and_satisfies_the_requirement():
    log = EvidenceLog()
    log.ground_truth("uptime went backwards", True, detail="U0=812 U1=41")
    assert log.has_ground_truth is True


def test_a_false_claim_is_recorded_with_its_description_and_detail():
    """It is reported at the end of the test, not raised where it happened."""
    log = EvidenceLog()
    log.claim("status box says power off", False, detail="box was empty")
    failed = log.failures[0]
    assert failed.description == "status box says power off"
    assert failed.detail == "box was empty"


def test_a_false_ground_truth_raises():
    log = EvidenceLog()
    with pytest.raises(AssertionError):
        log.ground_truth("uptime went backwards", False)


def test_a_failed_assertion_is_still_recorded_so_the_summary_shows_it():
    log = EvidenceLog()
    log.claim("nope", False)
    assert len(log.entries) == 1
    assert log.entries[0].passed is False


def test_summary_lists_every_entry_with_its_kind():
    log = EvidenceLog()
    log.claim("a claim", True)
    log.ground_truth("a fact", True)
    summary = log.summary()
    assert "[claim] a claim" in summary
    assert "[ground truth] a fact" in summary


def test_a_failed_claim_does_not_stop_the_test():
    """The test must still get as far as observing reality.

    On welland the PoE status endpoint 500s, so the status box never reports
    the switch. Raising there aborted the power-cycle test before it could
    watch the board actually reboot -- reporting the first thing checked
    instead of what the user experiences.
    """
    log = EvidenceLog()
    log.claim("the status box reported the switch", False, detail="box was silent")
    log.ground_truth("the board really rebooted", True)

    assert [e.description for e in log.failures] == ["the status box reported the switch"]
    assert log.has_ground_truth


def test_a_failed_ground_truth_still_raises():
    """Once an observation of reality has failed, carrying on proves nothing."""
    log = EvidenceLog()
    with pytest.raises(AssertionError):
        log.ground_truth("the camera showed a live picture", False)


class _Node:
    def __init__(self, *markers, setup="passed", call="passed"):
        self.markers = set(markers)
        for phase, outcome in (("setup", setup), ("call", call)):
            if outcome is not None:
                setattr(self, f"rep_{phase}", type("Report", (), {
                    "passed": outcome == "passed", "failed": outcome == "failed", "skipped": outcome == "skipped",
                })())

    def get_closest_marker(self, name):
        return name if name in self.markers else None


@pytest.mark.parametrize(
    ("node", "log", "fails"),
    [
        (_Node("live"), "nothing", True),
        (_Node("live"), "seen", False),
        (_Node("live"), "seen-and-a-claim-failed", True),
        (_Node("live", "claim_only"), "seen-and-a-claim-failed", False),
        (_Node("live", "claim_only"), "nothing", False),
        (_Node(), "nothing", False),  # a unit test: the evidence check does not judge it
        (_Node("live", call="skipped"), "nothing", False),
        (_Node("live", setup="skipped", call=None), "nothing", False),
        (_Node("live", call="failed"), "seen", True),
        (_Node(setup="failed", call=None), "seen", True),
        (_Node("live", call=None), "nothing", True),  # torn down before a call report exists: judged on evidence
    ],
)
def test_will_fail_says_what_pytest_will_report(node, log, fails):
    """board_page's teardown runs before the evidence check, and pictures a board only if the test will fail (#83)."""
    evidence = EvidenceLog()
    if log.startswith("seen"):
        evidence.ground_truth("the board answered", True)
    if log.endswith("failed"):
        evidence.claim("the status box said so", False)
    assert will_fail(node, evidence) is fails
