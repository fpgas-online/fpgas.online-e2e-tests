"""Session-wide fixtures: CLI options, the browser, and evidence enforcement."""

from __future__ import annotations

import os
import random
from pathlib import Path

import pytest

from e2e import board_names, deploy_hold, known_failures, observed, protection
from e2e.audit import NEEDS_DISRUPTIVE
from e2e.evidence import EvidenceLog, checked
from e2e.hold_plugin import DeployHoldPlugin
from e2e.picker import OnDead
from e2e.protection import DisruptionGuard, parse_boards_option, require_named_boards
from e2e.site import Site

# What --boards resolved to (e2e.board_names), set at collection.
BOARDS_RESOLVED = pytest.StashKey[board_names.Resolved]()


def pytest_addoption(parser):
    parser.addoption("--site", default="welland", help="welland or ps1")
    parser.addoption("--seed", type=int, default=None, help="replay a previous run's board choice")
    parser.addoption("--on-dead", default="fail", choices=[m.value for m in OnDead])
    parser.addoption(
        "--disruptive",
        action="store_true",
        help="also run what changes a public board others may be using: the bitstream upload (reprograms the "
        "FPGA) and the power cycle (cuts PoE). Without it the audit's cells read 'skipped: needs --disruptive' "
        "and tests marked @pytest.mark.disruptive are skipped with that reason",
    )
    parser.addoption(
        "--quick",
        action="store_true",
        help="accepted for compatibility, changes nothing: skipping the upload and power cycle is now the default",
    )
    parser.addoption(
        "--boards",
        default="",
        help="run only on these boards, by label, a board's or its Pi's (comma separated; looked up in the "
        "site's registry when the run starts): the audit audits only them, and the "
        "shared tests choose only among them (and fail if the site lists none of them); no test opens any "
        "other board. Required with --disruptive, which never chooses its board",
    )
    parser.addoption(
        "--deploy-hold",
        default="obey",
        choices=["obey", "ignore"],
        help="obey (the default): a live test that fails while the site's deploy hold says a deploy is in "
        "progress is skipped with the hold's text (e2e.hold_plugin, #66). ignore: failures stand, for a canary "
        "run during a deploy",
    )


def pytest_collection_modifyitems(config, items):
    """Mark known failures (e2e/known_failures.py); skip every test marked `disruptive` unless --disruptive was given.

    The one place the option gates tests, so a new disruptive test needs only
    the marker. Skipping at collection means the test never starts: it does
    not even open the board's page. The reason is the audit's wording
    (e2e.audit.NEEDS_DISRUPTIVE), and -ra (pyproject addopts) lists it in the
    summary, so a skipped test is never mistaken for a passed one.
    """
    try:
        names = parse_boards_option(config.getoption("--boards"))
        require_named_boards(bool(config.getoption("--disruptive")), names)
    except ValueError as exc:
        raise pytest.UsageError(str(exc)) from exc
    # --boards names hardware by its label (#62): resolved here, once, so a name that is not exactly one present
    # machine stops the run before any test starts. The registry is read through e2e.protection.http_get.
    resolved = board_names.Resolved(frozenset())
    if names:
        try:
            base_url = Site.from_name(config.getoption("--site")).base_url
            resolved = board_names.wanted(names, base_url, protection.http_get)
        except (board_names.BoardNameError, ValueError) as exc:  # ValueError: an unknown --site
            raise pytest.UsageError(str(exc)) from exc
    for line in resolved.lines:
        print(f"\n[e2e] {line}")
    config.stash[BOARDS_RESOLVED] = resolved
    known_failures.apply(items, config.getoption("--site"))
    if config.getoption("--disruptive"):
        return
    skip = pytest.mark.skip(reason=NEEDS_DISRUPTIVE)
    for item in items:
        if item.get_closest_marker("disruptive"):
            item.add_marker(skip)


@pytest.fixture(scope="session")
def site(pytestconfig) -> Site:
    return Site.from_name(pytestconfig.getoption("--site"))


@pytest.fixture(scope="session")
def seed(pytestconfig) -> int:
    chosen = pytestconfig.getoption("--seed")
    if chosen is None:
        chosen = random.randrange(2**31)
    print(f"\n[e2e] board-selection seed: {chosen}  (replay with --seed {chosen})")
    return chosen


@pytest.fixture(scope="session")
def on_dead(pytestconfig) -> OnDead:
    return OnDead(pytestconfig.getoption("--on-dead"))


@pytest.fixture(scope="session")
def disruptive(pytestconfig) -> bool:
    return bool(pytestconfig.getoption("--disruptive"))


@pytest.fixture(scope="session")
def boards_resolved(pytestconfig) -> board_names.Resolved:
    """What --boards resolved to when the run started (#62): empty when it was not given."""
    resolved = pytestconfig.stash.get(BOARDS_RESOLVED, None)
    if resolved is None:
        raise RuntimeError("--boards was not resolved at collection (tests/conftest.py pytest_collection_modifyitems)")
    return resolved


@pytest.fixture(scope="session")
def boards_wanted(boards_resolved) -> set[str]:
    """The hostnames where the machines named by --boards were when the run started (#62); empty: no restriction.

    --boards names hardware by its label (a hostname is a switch port, and another Pi can take it); each name is
    looked up once, at collection, and what was found is printed with the time it was read.
    """
    return set(boards_resolved.hostnames)


@pytest.fixture(scope="session")
def disruption_guard(pytestconfig, site, boards_resolved) -> DisruptionGuard:
    """Says whether a board may be disrupted: not a protected device, whatever hostname it has now, for a board
    --boards named still the machine (by serial) it named, and, unless --deploy-hold ignore, no deploy in progress at
    the site just now (issue 96). A refusal for a hold fails the test, and e2e.hold_plugin makes that a skip."""
    obey = pytestconfig.getoption("--deploy-hold") == "obey"
    return DisruptionGuard(
        site,
        pinned={h: m.serial for h, m in boards_resolved.machines.items()},
        hold=(lambda: deploy_hold.read(site.name)) if obey else None,
    )


@pytest.fixture(scope="session")
def output_dir(pytestconfig) -> Path:
    """Where pytest-playwright puts screenshots and videos; reports go there too."""
    path = Path(pytestconfig.getoption("--output"))
    path.mkdir(parents=True, exist_ok=True)
    return path


@pytest.fixture(scope="session")
def known_hosts(output_dir) -> Path:
    """A known_hosts for this run only, so every run meets each board for the first time.

    That is what a new visitor's ssh does, and it is what the site's
    instructions are written for. Deleted afterwards so the next run is a
    first connection too.
    """
    path = output_dir / "known_hosts"
    path.unlink(missing_ok=True)
    yield path
    path.unlink(missing_ok=True)


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args):
    """The browser a person has: Google Chrome, with a window.

    Not Playwright's bundled Chromium, and not headless. Measured on
    2026-09-14: pytest-playwright's default is a headless Chromium build that
    announces itself as "HeadlessChrome/151", which no user runs. The
    --autoplay-policy flag the suite used to carry is not needed by any of
    the four combinations (bundled or Chrome, headless or headed): the page's
    <video> is muted and autoplays under the default policy, as it does for a
    user. The flag was added on a measurement taken through the player-start
    bug this suite later found, and it papered over nothing real.

    Without a display, run under xvfb: `xvfb-run -a uv run pytest ...`.
    """
    return {**browser_type_launch_args, "channel": "chrome", "headless": False}


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    """Grant clipboard access: copying the terminal is one of the three readings."""
    return {
        **browser_context_args,
        "permissions": ["clipboard-read", "clipboard-write"],
        "viewport": {"width": 1600, "height": 1000},
    }


@pytest.fixture(scope="session")
def browser_identity(browser, site) -> str:
    """Refuse to test the site with anything but the browser a user has.

    What the site sees is what is checked: the brands the browser reports to
    it (Google Chrome, not merely Chromium) and a user agent that is not the
    headless variant. Read on the site's own index page, because the brands
    are only exposed to a secure context -- a blank page reports none.
    Printed so every run's log says what ran.
    """
    page = browser.new_page()
    try:
        page.goto(site.index_url, wait_until="domcontentloaded")
        identity = page.evaluate(
            """() => ({
                brands: (navigator.userAgentData ? navigator.userAgentData.brands : []).map(b => b.brand),
                userAgent: navigator.userAgent,
            })"""
        )
    finally:
        page.close()
    described = f"{'/'.join(identity['brands'])} {browser.version}; {identity['userAgent']}"
    print(f"\n[e2e] browser: {described}")
    assert "Google Chrome" in identity["brands"], f"not Google Chrome: {described}"
    assert "HeadlessChrome" not in identity["userAgent"], f"headless, which no user runs: {described}"
    return described


@pytest.fixture
def evidence() -> EvidenceLog:
    return EvidenceLog()


@pytest.fixture(autouse=True)
def _require_ground_truth(request, evidence):
    """A test may assert on the site's claims, but may not pass on them alone."""
    yield
    # Unit tests assert directly, only live journeys carry evidence, and a claim_only test is exempt. The same
    # rule (e2e.evidence.checked) tells board_page's teardown whether this check will fail the test (#83).
    if not request.node.get_closest_marker("live") or request.node.get_closest_marker("claim_only"):
        return
    # The ledger is printed whether the test passed or failed. A failing run is
    # the one where knowing which claims held and which did not matters most,
    # and printing it only on success meant every failure arrived with the
    # evidence discarded.
    print(f"\n[evidence] {request.node.name}\n{evidence.summary()}")

    # Do not pile a second error on top of a real one. A setup error leaves no
    # rep_call at all, so both phases have to be checked or the true traceback
    # gets buried under "passed without observing anything".
    if not checked(request.node):
        return
    # Claims are recorded rather than raised as they happen, so that a test
    # always gets as far as observing reality. They still have to hold: a
    # status box that never said what it should is a real finding, it is just
    # not a reason to stop watching the board.
    assert not evidence.failures, (
        f"{request.node.name} recorded evidence that did not hold:\n"
        + "\n".join(f"  [{e.kind.value}] {e.description}\n    {e.detail}" for e in evidence.failures)
    )
    assert evidence.has_ground_truth, (
        f"{request.node.name} passed without observing anything outside the web application.\n"
        f"Add a ground-truth assertion, or mark the test "
        f"@pytest.mark.claim_only('why no ground truth is possible').\n"
        f"{evidence.summary()}"
    )


@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    setattr(item, f"rep_{call.when}", outcome.get_result())


def pytest_configure(config):
    # A pytest started by a unit test never runs: tests/unit/conftest.py sets this for every unit test, so the live
    # suite started from one (e2e.daily_full.run_board, say) stops here, before it reaches a site (29 Dec 2026).
    if os.environ.get("E2E_UNIT_TEST_GUARD"):
        raise pytest.UsageError("a pytest session started from a unit test (E2E_UNIT_TEST_GUARD is set): refused")
    # A session that ran live tests and passed none ends "nothing observed", not green (#56).
    config.pluginmanager.register(observed.Observed(), "e2e-observed")
    # A deploy that starts during the run: its failures are skips with the hold's text, unless told to ignore (#66).
    if config.getoption("--deploy-hold") == "obey":
        config.pluginmanager.register(DeployHoldPlugin(config.getoption("--site")), "e2e-deploy-hold")
