"""The daily full run (issue 96): the whole suite, the Reset and an Acorn load included, on the first idle board of
e2e/daily_boards.toml, at welland only.

Nothing scheduled ran the disruptive tests: a site change of 12 Dec 2026 broke the Reset test and nothing noticed
until a dispatch on 24 Dec, which found two more faults only a disruptive run reaches. So once a day,
`.github/workflows/daily-full.yml` runs this.

For each board on the list, in order, it runs `pytest tests/shared --site welland --disruptive --boards <label>`.
A board is passed over only when every disruptive test skipped because a visitor was on its terminal (the suite's
in-use check, so a busy board is a skip, never a Reset) and nothing else failed there. The first board not passed
over decides the day, and no board after it is run:

* a failure of any test there fails the day;
* both disruptive tests ran and passed: the day passed;
* a disruptive test skipped because a visitor came or a deploy began (the suite re-reads the hold before each
  disruptive action): not tested, said by a step of its own (NOT_TESTED_STEP), which e2e.run_alarm counts so;
* a disruptive test skipped for any other reason, or missing from the report: the day failed, as its purpose,
  the Reset and the load, was not met.

usage (in the workflow, under xvfb-run, with GITHUB_OUTPUT set):
    python -m e2e.daily_full
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

from e2e import hold_plugin, observed
from e2e.protection import load_protected

SITE = "welland"
BOARDS_FILE = Path(__file__).with_name("daily_boards.toml")
# The step daily-full.yml runs when no board on the list was idle, read by name by e2e.run_alarm.
NOT_TESTED_STEP = "The Reset and the load did not both run: not tested"
# The two disruptive tests (pytest.mark.disruptive in tests/shared).
DISRUPTIVE = ("test_bitstream_upload", "test_power_cycle")
BUSY = "in use by a visitor"
# A skip e2e.hold_plugin made of a failure while the site is held: a deploy began during the run.
HELD = hold_plugin.PREFIX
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


def run_board(label: str, out: Path) -> tuple[int, Path]:
    """Run the suite on one board; its exit code and its junit report."""
    out.mkdir(parents=True, exist_ok=True)
    junit = out / "junit.xml"
    command = [
        sys.executable, "-m", "pytest", "tests/shared", "-v", "-s",
        "--site", SITE, "--disruptive", "--boards", label,
        "--screenshot", "only-on-failure", "--video", "retain-on-failure", "--tracing", "retain-on-failure",
        "--output", str(out), "--junitxml", str(junit),
    ]
    print(f"[daily] {label}: {' '.join(command)}", flush=True)
    return subprocess.run(command, check=False).returncode, junit


def _slug(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")


def decide(labels: list[str], run=run_board, results_of=disruptive_results) -> tuple[int, dict[str, str], list[str]]:
    """Try each board in order: (exit code for the step, outputs for GITHUB_OUTPUT, lines for the summary)."""
    lines = []
    for label in labels:
        rc, junit = run(label, Path("test-results") / _slug(label))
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
    lines.append("no board on the list was idle: nothing was disrupted and nothing tested")
    return 0, {"tested": "false"}, lines


def main() -> int:
    labels = load_boards()
    rc, outputs, lines = decide(labels)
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
