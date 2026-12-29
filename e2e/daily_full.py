"""The daily full run (issue 96): the whole suite, the Reset and an Acorn load included, on the first idle board of
e2e/daily_boards.toml, at welland only.

Nothing scheduled ran the disruptive tests: a site change of 12 Dec 2026 broke the Reset test and nothing noticed
until a dispatch on 24 Dec, which found two more faults only a disruptive run reaches. So once a day,
`.github/workflows/daily-full.yml` runs this.

For each board on the list, in order, it first asks whether someone is using the board, by the agents' tool's
definition (e2e.inuse, issue 145): a board that reads in use, or unknown, is not disrupted, and is named with what
decided it; the next is tried. On a board that reads idle it runs
`pytest tests/shared --site welland --disruptive --boards <label>`. A board is also passed over when every disruptive
test skipped because a visitor was on its terminal (the suite's own check, so a busy board is a skip, never a Reset)
and nothing else failed there. The first board not passed over decides the day, and no board after it is run:

* a failure of any test there fails the day;
* both disruptive tests ran and passed: the day passed;
* a disruptive test skipped because a visitor came or a deploy began (the suite re-reads the hold before each
  disruptive action): not tested, said by a step of its own (NOT_TESTED_STEP), which e2e.run_alarm counts so;
* a disruptive test skipped for any other reason, or missing from the report: the day failed, as its purpose,
  the Reset and the load, was not met.

A visitor's own design loaded on an Acorn takes the card off the PCIe bus until the next Reset, so the load's check
before it finds no card, and the load is skipped (run 52429374087, issue 143). The suite runs the load before the
Reset, so when that is the only thing that kept the day from passing (the load skipped with "no card on the bus",
the Reset passed, nothing failed) the load is run once more on the same board, on the card the Reset brought back,
and its result stands for the load's: "card absent at start: Reset first" is said in the summary, so that issue
132's count can tell a board a visitor had used from a load that failed. The Reset is not repeated. The in-use
check is asked again before that load: the Pi has just rebooted, and a visitor may be back. Just after the Reset the
board's own state can read in use for a few minutes (the suite's own terminal, until its browser has gone; tmux's
help window, made by the first login after boot), so that check is repeated every RECHECK_EVERY_S for up to
RECHECK_FOR_S, and the load runs at the first read of idle. A visitor who logs in in those minutes still stops it:
nothing is treated as ours. After the bound the day is not tested, said with the last check's deciding kind.

If no board on the list reads idle, the day is not tested: neither a pass nor a failure, and the alarm's 48 hours
handles a long run of those. The check comes before the suite starts, minutes before the press (issue 146), so the
summary gives the time of each check and of each press (e2e.presslog), for a visitor's complaint to be matched with.

usage (in the workflow, under xvfb-run, with GITHUB_OUTPUT set):
    python -m e2e.daily_full
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
import tomllib
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

from e2e import board_names, hold_plugin, inuse, observed, presslog
from e2e.acorn import NO_CARD
from e2e.protection import http_get, load_protected
from e2e.site import Site

SITE = "welland"
BOARDS_FILE = Path(__file__).with_name("daily_boards.toml")
# The step daily-full.yml runs when no board on the list was idle, read by name by e2e.run_alarm.
NOT_TESTED_STEP = "The Reset and the load did not both run: not tested"
# The two disruptive tests (pytest.mark.disruptive in tests/shared).
DISRUPTIVE = ("test_bitstream_upload", "test_power_cycle")
SUITE = "tests/shared"
# The load alone, run again after the Reset when the card was absent at the start (issue 143).
UPLOAD_TEST = "tests/shared/test_bitstream_upload.py"
RESET_FIRST = "card absent at start: Reset first"
BUSY = "in use by a visitor"
# A skip e2e.hold_plugin made of a failure while the site is held: a deploy began during the run.
HELD = hold_plugin.PREFIX
# The re-check before the load after a Reset (issue 146, part 1). 360 s: the first login after boot, which is the
# Reset test's own, makes tmux's help window, whose utmp entry reads as an ssh terminal for 5 minutes
# (fpgas.online-mcp issue 36), and the pane is made before the suite ends, so it reads idle within 300 s (plus the
# few seconds of the tty's time steps) of the first check; the rest of the bound is margin for the checks' own time
# (every check starts within RECHECK_FOR_S of the first, so with checks of about 10 s the last starts about 320 s in).
# 30 s: half of who's one-minute granularity; checking more often reads nothing new. Each check is an ssh login with
# no terminal (e2e.inuse), which makes no utmp entry and no tmux pane, so it cannot keep the board in use itself.
RECHECK_EVERY_S = 30
RECHECK_FOR_S = 360
# The file in a run's output folder where e2e.presslog writes the time of each press.
PRESSES = "presses.txt"
EVERY_BOARD_IN_USE = "not tested: every board of the list in use"
# A generated Acorn label: "acorn-<name> 0x<16 hex digits>".
_ACORN_LABEL = re.compile(r"^acorn-[a-z]+ 0x[0-9a-f]{16}$")


def load_boards(path: Path = BOARDS_FILE) -> list[str]:
    """The labels to try, in order. A list that breaks a rule stops the run: never a shorter or a guessed list."""
    entries = tomllib.loads(path.read_text()).get("board", [])
    labels = [str(entry.get("label", "")).strip() for entry in entries]
    if not labels:
        raise ValueError(f"{path}: no [[board]] entries")
    protected = {p.label for p in load_protected().values()}
    for label in labels:
        if not _ACORN_LABEL.match(label):
            raise ValueError(f"{path}: {label!r} is not an Acorn's generated label (acorn-<name> 0x<16 hex digits>)")
        if label.split()[0] in protected:
            raise ValueError(f"{path}: {label!r} is a protected board (e2e/protected_boards.toml)")
    if len(set(labels)) != len(labels):
        raise ValueError(f"{path}: a label is listed twice")
    return labels


def disruptive_results(junit: Path) -> dict[str, tuple[str, str]]:
    """test file -> (outcome, message) of each disruptive test in a pytest junit report: passed, failed or skipped."""
    found: dict[str, tuple[str, str]] = {}
    for case in ET.parse(junit).getroot().iter("testcase"):
        module = case.get("classname", "").rsplit(".", 1)[-1]
        if module not in DISRUPTIVE:
            continue
        outcome, message = "passed", ""
        for child in case:
            if child.tag in ("failure", "error"):
                outcome, message = "failed", child.get("message", "")
            elif child.tag == "skipped" and outcome == "passed":
                outcome, message = "skipped", child.get("message", "")
        found[module] = (outcome, message)
    return found


def passed_over(results: dict[str, tuple[str, str]], rc: int) -> bool:
    """Whether a board was left untouched because a visitor was on it, and nothing failed there: try the next."""
    busy = set(results) == set(DISRUPTIVE) and all(o == "skipped" and BUSY in m for o, m in results.values())
    return busy and rc in (0, observed.EXIT_CODE)


def run_board(label: str, out: Path, tests: str = SUITE) -> tuple[int, Path]:
    """Run the suite, or the tests named, on one board; its exit code and its junit report."""
    out.mkdir(parents=True, exist_ok=True)
    junit = out / "junit.xml"
    command = [
        sys.executable, "-m", "pytest", tests, "-v", "-s",
        "--site", SITE, "--disruptive", "--boards", label,
        "--screenshot", "only-on-failure", "--video", "retain-on-failure", "--tracing", "retain-on-failure",
        "--output", str(out), "--junitxml", str(junit),
    ]
    print(f"[daily] {label}: {' '.join(command)}", flush=True)
    presses = out / PRESSES
    presses.unlink(missing_ok=True)
    env = {**os.environ, presslog.ENV: str(presses.resolve())}
    return subprocess.run(command, check=False, env=env).returncode, junit


def check_in_use(label: str) -> inuse.Verdict:
    """The in-use verdict of the board with this label: where it is now from welland's registry, then e2e.inuse.

    A label the registry cannot place raises board_names.BoardNameError, as the suite's own lookup would: an absent
    board stops the run, it is not idle. A registry that cannot be read is unknown, never idle.
    """
    site = Site.from_name(SITE)
    try:
        text = http_get(site.url("/fleet/registry.json"))
    except Exception as exc:  # noqa: BLE001 - an unreadable registry is a reason, not a crash
        return inuse.Verdict(inuse.UNKNOWN, (f"welland's registry could not be read ({type(exc).__name__})",),
                             inuse.now_utc())
    resolved = board_names.resolve({label}, text, datetime.now(UTC))
    (hostname,) = resolved.hostnames
    return inuse.check(site.base_url, hostname, http_get)


def _ask(in_use, label: str) -> inuse.Verdict:
    """`in_use(label)`; any error but a label the registry cannot place is a verdict of unknown, never idle, and never
    a crash that would lose the summary's lines so far (the times of the presses among them)."""
    try:
        return in_use(label)
    except board_names.BoardNameError:
        raise
    except Exception as exc:  # noqa: BLE001 - whatever stops the check is the reason it is unknown
        return inuse.Verdict(inuse.UNKNOWN, (f"the in-use check failed ({type(exc).__name__})",), inuse.now_utc())


def _presses(label: str, out: Path) -> list[str]:
    """The summary's lines for the presses a run noted in `out` (e2e.presslog), and the in-use check before each."""
    path = out / PRESSES
    if not path.exists():
        return []
    return [f"{label}: {line}" if line.startswith(presslog.CHECK) else f"{label}: pressed: {line}"
            for line in path.read_text().splitlines() if line]


def card_absent_at_start(results: dict[str, tuple[str, str]], rc: int) -> bool:
    """Whether the only thing between this board and a passed day is a card that was off the bus before the load
    (a visitor's design, most likely), with the Reset after it passed: then the load is run again (issue 143)."""
    load, reset = results.get("test_bitstream_upload"), results.get("test_power_cycle")
    return rc == 0 and load is not None and load[0] == "skipped" and NO_CARD in load[1] and reset == ("passed", "")


def _slug(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")


def _recheck(in_use, label: str, lines: list[str], wait, now) -> tuple[inuse.Verdict, int, float]:
    """The in-use check before the load after the Reset, repeated every RECHECK_EVERY_S until it reads idle or
    RECHECK_FOR_S have passed since the first: (the last verdict, how many checks, seconds from the first to the last).

    The same check as everywhere else, read by the same rules: no line is treated as ours. Each check is one line of
    the summary, with its time and what decided it.
    """
    started = now()
    checks = 0
    while True:
        verdict = _ask(in_use, label)
        checks += 1
        lines.append(f"{label}: in use before the load after the Reset? (check {checks}) {verdict.said()}")
        print(f"[daily] {lines[-1]}", flush=True)  # now, too: these minutes would otherwise print nothing
        waited = now() - started
        if verdict.idle or waited + RECHECK_EVERY_S > RECHECK_FOR_S:
            return verdict, checks, waited
        wait(RECHECK_EVERY_S)


def decide(
    labels: list[str], *, run, in_use, wait, now, results_of=disruptive_results
) -> tuple[int, dict[str, str], list[str]]:
    """Try each board in order: (exit code for the step, outputs for GITHUB_OUTPUT, lines for the summary).

    `run` runs the suite on a board and `in_use` asks whether one is in use: both reach the boards, so neither has a
    default, and only main() passes the real ones (run_board, check_in_use). `wait(seconds)` and `now()` pace the
    re-check after a Reset (time.sleep and time.monotonic in main()). A call without them is an error, never a
    login (the incident of 29 Dec 2026, tests/unit/conftest.py).
    """
    lines, in_use_boards = [], []
    for label in labels:
        try:
            verdict = _ask(in_use, label)
        except board_names.BoardNameError as exc:
            lines.append(f"{label}: {exc}: this board decides, as a failure")
            return 1, {"tested": "true", "board": label}, lines
        lines.append(f"{label}: in use? {verdict.said()}")
        if not verdict.idle:
            lines.append(f"{label}: not disrupted: someone may be using it")
            in_use_boards.append(label)
            continue
        out = Path("test-results") / _slug(label)
        rc, junit = run(label, out)
        lines += _presses(label, out)
        if not junit.exists():
            lines.append(f"{label}: the suite wrote no report (exit {rc}): this board decides, as a failure")
            return (rc or 1), {"tested": "true", "board": label}, lines
        results = results_of(junit)
        if passed_over(results, rc):
            lines.append(f"{label}: a visitor was on its terminal, so it was not disrupted: "
                         + "; ".join(m for _, m in results.values()))
            continue
        said = "; ".join(f"{t}: {o}" + (f" ({m})" if m else "") for t, (o, m) in sorted(results.items()))
        lines.append(f"{label}: exit {rc}; {said or 'no disruptive test in the report'}")
        done = {"tested": "true", "board": label}
        if card_absent_at_start(results, rc):
            lines.append(f"{label}: {RESET_FIRST}: the load found {results['test_bitstream_upload'][1]!r} before "
                         "it began and the Reset after it passed, so the load runs now, on the card the Reset brought "
                         "back")
            try:
                again_verdict, checks, waited = _recheck(in_use, label, lines, wait, now)
            except board_names.BoardNameError as exc:
                lines.append(f"{label}: not tested: the Reset ran, and the load after it was not made, as the board "
                             f"could not be placed again: {exc}")
                return 0, {"tested": "false", "board": label}, lines
            if not again_verdict.idle:
                lines.append(f"{label}: not tested: the Reset ran, and the load after it was not made, as the board "
                             f"still read in use after {checks} checks over {waited:.0f} s "
                             f"(last: {'; '.join(again_verdict.why) or again_verdict.state})")
                return 0, {"tested": "false", "board": label}, lines
            out = out / "after-reset"
            rc, junit = run(label, out, UPLOAD_TEST)
            lines += _presses(label, out)
            if not junit.exists():
                lines.append(f"{label}: the load after the Reset wrote no report (exit {rc}): a failure")
                return (rc or 1), done, lines
            again = results_of(junit).get("test_bitstream_upload")
            results = {t: r for t, r in results.items() if t != "test_bitstream_upload"}
            if again is not None:
                results["test_bitstream_upload"] = again
            # The load alone: skipped, it is every live test of that run, which pytest ends as "nothing observed".
            rc = 0 if rc == observed.EXIT_CODE else rc
            outcome, message = again if again is not None else ("missing", "")
            said = f"{outcome} ({message})" if message else outcome
            lines.append(f"{label}: the load after the Reset: exit {rc}; {said}")
        skipped = {t: m for t, (o, m) in results.items() if o == "skipped"}
        for_a_reason = bool(skipped) and all(BUSY in m or HELD in m for m in skipped.values())
        if rc == observed.EXIT_CODE:
            if set(skipped) == set(DISRUPTIVE) and for_a_reason:
                # Every live test skipped, the Reset and the load for a visitor or a deploy: not tested, not failed.
                lines.append(f"{label}: not tested: every live test skipped (a visitor or a deploy)")
                return 0, {"tested": "false", "board": label}, lines
            return 0, {**done, "observed": "false"}, lines
        if rc != 0:
            return rc, done, lines
        missing = set(DISRUPTIVE) - set(results)
        if missing:
            lines.append(f"{label}: the report lacks {', '.join(sorted(missing))}: the day's purpose was not met")
            return 1, done, lines
        if not skipped:
            return 0, done, lines
        if for_a_reason:
            lines.append(f"{label}: not tested: {', '.join(sorted(skipped))} skipped for a visitor or a deploy")
            return 0, {"tested": "false", "board": label}, lines
        lines.append(f"{label}: {', '.join(sorted(skipped))} skipped for another reason: the day's purpose was not met")
        return 1, done, lines
    if in_use_boards == labels:
        lines.append(f"{EVERY_BOARD_IN_USE}: nothing was disrupted")
    else:
        lines.append("no board on the list was idle: nothing was disrupted and nothing tested")
    return 0, {"tested": "false"}, lines


def main() -> int:
    labels = load_boards()
    rc, outputs, lines = decide(labels, run=run_board, in_use=check_in_use, wait=time.sleep, now=time.monotonic)
    for line in lines:
        print(f"[daily] {line}")
    if path := os.environ.get("GITHUB_OUTPUT"):
        with open(path, "a") as f:
            f.writelines(f"{k}={v}\n" for k, v in outputs.items())
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a") as f:
            f.write("## Daily full run at welland\n\n" + "".join(f"- {line}\n" for line in lines))
    return rc


if __name__ == "__main__":
    sys.exit(main())
