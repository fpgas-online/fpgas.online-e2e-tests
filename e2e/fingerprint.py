"""Whether a failed test's full recording is already kept: one fingerprint per site and per test (issue 40).

A site whose job fails the same way at every scheduled run (ps1: a chosen board's camera never goes live, on a
different board each run, since 16 Dec 2026) uploaded about 160 MB of traces each time, and every new trace showed
what the first showed. GitHub may count this repository's artefact storage (issue 104). So the e2e job uploads a
failure in full once; while that full recording is kept, a run whose every failed test fails the same way uploads only
its screenshots, and its summary names, for each failed test, the board and the run that holds the full recording.
When that recording expires, the next run that fails so uploads in full again: a failure that still happens always
has one full recording alive.

A test's fingerprint is its site, its id and its reason: the first line of the failure message, and each indented
line under it up to its first " (" (pytest's "no usable board." names each board and what was wrong on those lines).
Times, durations, seeds, run numbers and addresses are taken out, and so are the boards' names: the same failure on
another board is the same failure (the coordinator's word, 25 Dec 2026), and the board is never lost: it is in the
summary line and on the screenshots every failed run still uploads.

Every way this can go wrong ends in the full upload, never in none: no report, a report with no failed test in it
(the job failed outside the tests), an unreadable record, or an error here. A disruptive run never asks.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import hashlib
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from e2e.quote import masked

# How long the e2e job keeps a full upload (.github/workflows/e2e.yml, retention-days).
RETENTION_DAYS = 3

# A board as the suite names it (e2e.picker.named: "<label> on <Pi label> at <hostname>", or the hostname alone):
# board labels, Pi labels and hostnames of both sites.
_BOARD = re.compile(
    r"\b(?:[a-z0-9]+-[a-z]+ 0x[0-9a-f]{16}"
    r"|TT FPGA [0-9a-f]{16}"
    r"|Pi \d+(?: Model [AB]\+?)?(?: Rev [\d.]+)? \d+ GB [0-9a-f]{8,16}"
    r"|pi-sw\d+-p\d+"
    r"|pi\d+)\b"
)
_NAMED = re.compile(rf"(?:{_BOARD.pattern})(?: on (?:{_BOARD.pattern}))?(?: at (?:{_BOARD.pattern}))?")

_SCRUB = [
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?(\.\d+)?(Z|[+-]\d{2}:?\d{2})?"), "<when>"),
    (re.compile(r"(?<![\w:])\d{1,2}:\d{2}:\d{2}(\.\d+)?(?![\w:])|\b\d{1,2}:\d{2}(?= UTC)"), "<time>"),
    (re.compile(r"\bseed \d+\b"), "seed <n>"),
    (re.compile(r"\b\d{8,}\b"), "<n>"),  # run and job numbers, epoch times
    (re.compile(r"\b\d+(\.\d+)?\s?(ms|s|min|h|%)(?![A-Za-z])"), "<amount>"),
    (re.compile(r"\b\d{1,2}:\d{2}\s?(am|pm)\b", re.IGNORECASE), "<time>"),
    # Every number left: window numbers, login counts, tmux session numbers change from run to run. Two failures
    # that differ only in a number are taken as one; their screenshots and logs still carry it.
    (re.compile(r"(?<![A-Za-z_])\d+(?![A-Za-z_])"), "<n>"),  # not inside a name ("e2e")
]


def boards(message: str) -> list[str]:
    """The boards a failure message names, as it names them, in order, each once."""
    found: list[str] = []
    for match in _NAMED.finditer(masked(message)):
        name = match.group(0)
        if not any(name in seen for seen in found):  # a hostname alone, after the full name that holds it
            found.append(name)
    return found


def scrubbed(text: str) -> str:
    """`text` with addresses, boards, times, durations, seeds and run numbers taken out, its spaces collapsed."""
    text = _NAMED.sub("<board>", masked(text))
    for pattern, mark in _SCRUB:
        text = pattern.sub(mark, text)
    return " ".join(text.split())


def _clause(line: str) -> str:
    """A line's first clause: up to its first " (" or "; ", where measurements and detail begin."""
    return re.split(r" \(|; ", line.strip(), maxsplit=1)[0]


def reason(message: str) -> str:
    """A failure's reason, scrubbed: its first line's first clause, and the first clause of each line indented one
    step under it. Deeper lines are detail (measurements, quoted page text) and are left out. A Playwright timeout
    names only the action on its first line ("Page.click: Timeout 30000ms exceeded."); what it waited for is the
    first "waiting for" line of its call log, which is kept too."""
    lines = message.splitlines() or [""]
    parts = [_clause(lines[0])]
    step = None
    for line in lines[1:]:
        if not line.strip() or not line[:1].isspace():
            break
        indent = len(line) - len(line.lstrip())
        step = indent if step is None else step
        if indent == step:
            parts.append(_clause(line))
    if any(line.strip() == "Call log:" for line in lines):
        waited = next((line.strip() for line in lines if line.strip().startswith(("waiting for", "- waiting for"))), "")
        if waited:
            parts.append(_clause(waited.lstrip("- ")))
    return scrubbed(" | ".join(parts))


_SUB_START = re.compile(r"^\s*\+[-+]*-+ \d+ -+")


def sub_exceptions(text: str) -> list[str]:
    """The message of each sub-exception in an exception group's traceback (pytest's report and log print it as a
    "|"-framed block per sub-exception), indentation kept relative to the frame."""
    messages: list[str] = []
    block: list[str] | None = None
    for raw in text.splitlines():
        if _SUB_START.match(raw):
            block = []
            messages.append("")
            continue
        if block is None:
            continue
        bar = raw.find("| ")
        if bar < 0:
            continue
        body = raw[bar + 2 :]
        if messages[-1]:
            if body[:1].isspace():
                messages[-1] += "\n" + body
                continue
            block = None  # the message ended; a nested group or the next frame follows
            continue
        if body and not body[:1].isspace() and not body.startswith("Traceback ("):
            messages[-1] = body
    return [m for m in messages if m]


@dataclasses.dataclass(frozen=True)
class Failure:
    test: str
    message: str
    text: str = ""  # the report's traceback text: an exception group's sub-exceptions are read from it
    named: tuple[str, ...] = ()  # the boards the test recorded (junit property "board"), as the suite names them

    def reason(self) -> str:
        """The reason, with an exception group's sub-exceptions: the group's own line is the same for every teardown
        failure of a test ("errors while tearing down ... (2 sub-exceptions)")."""
        own = reason(self.message)
        first = self.message.splitlines()[0] if self.message else ""
        if "ExceptionGroup" not in first:
            return own
        return " || ".join([own, *(reason(sub) for sub in sub_exceptions(self.text))])

    def fingerprint(self, site: str) -> str:
        return hashlib.sha256(f"{site}\n{self.test}\n{self.reason()}".encode()).hexdigest()[:16]

    def where(self) -> str:
        found = list(self.named) or boards(self.message + "\n" + self.text)
        return f"{self.test} on {', '.join(found)}" if found else f"{self.test} (no board named)"


def failures_from_junit(path: Path) -> list[Failure]:
    """Every failed or errored test in pytest's junit report, with its message, traceback text and boards."""
    failures = []
    for case in ET.parse(path).getroot().iter("testcase"):
        named = tuple(p.get("value", "") for p in case.iter("property") if p.get("name") == "board")
        for bad in [*case.findall("failure"), *case.findall("error")]:
            test = f"{case.get('classname')}::{case.get('name')}"
            failures.append(Failure(test, bad.get("message") or "", bad.text or "", named))
    if not failures:
        raise ValueError(f"{path} has no failed test: the job failed outside the tests, so it uploads in full")
    return failures


def live(record: dict, now: datetime.datetime) -> dict:
    """The record's entries whose full recording is still kept."""
    return {key: entry for key, entry in record.items() if datetime.datetime.fromisoformat(entry["until"]) > now}


def decide(site: str, failures: list[Failure], record: dict, now: datetime.datetime) -> tuple[bool, list[str]]:
    """(screenshots only?, the summary's lines): screenshots only when every failed test's full recording is kept."""
    kept = live(record, now)
    same = all(f.fingerprint(site) in kept for f in failures)
    lines = []
    for f in failures:
        entry = kept.get(f.fingerprint(site))
        if same:
            until = datetime.datetime.fromisoformat(entry["until"]).strftime("%Y-%m-%d %H:%M UTC")
            lines.append(
                f"{f.where()}: same failure as run {entry['run_id']}; its full recording is there until {until}."
            )
        else:
            lines.append(f"{f.where()}: this run uploads its full recording.")
    return same, lines


def recorded(site: str, failures: list[Failure], record: dict, run_id: str, now: datetime.datetime) -> dict:
    """The record after this run's full upload: the live entries, and this run's failed tests kept until it expires.

    GitHub counts the retention from the upload, which ended before this is written: an hour short, never past it.
    """
    until = (now + datetime.timedelta(days=RETENTION_DAYS) - datetime.timedelta(hours=1)).isoformat()
    updated = live(record, now)
    for f in failures:
        updated[f.fingerprint(site)] = {"run_id": run_id, "until": until, "test": f.test}
    return updated


def _read(path: Path) -> dict:
    """The record; raises if it cannot be read, so `check` fails and the job uploads in full."""
    record = json.loads(path.read_text()) if path.exists() else {}
    for entry in record.values():
        datetime.datetime.fromisoformat(entry["until"])  # raises on a record this code cannot read
        str(entry["run_id"])
    return record


def _read_or_start_again(path: Path) -> dict:
    """The record for `record`: one that cannot be read is replaced, and the log says so. Kept, it would be restored
    at every run and make every later check fail, so every failure would upload in full with nothing saying why."""
    try:
        return _read(path)
    except Exception as exc:  # noqa: BLE001 - any unreadable record is replaced the same way
        print(f"::warning title=Fingerprint record replaced::the record of full uploads could not be read ({exc!r}); "
              "this run starts a new one")
        return {}


def _append(variable: str, text: str) -> None:
    path = os.environ.get(variable)
    if path:
        with open(path, "a", encoding="utf-8") as out:
            out.write(text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["check", "record"])
    parser.add_argument("--site", required=True)
    parser.add_argument("--junit", type=Path, required=True)
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--run-id", help="with record: this run's id")
    args = parser.parse_args(argv)
    now = datetime.datetime.now(datetime.UTC)
    failures = failures_from_junit(args.junit)
    record = _read(args.record) if args.command == "check" else _read_or_start_again(args.record)
    if args.command == "check":
        same, lines = decide(args.site, failures, record, now)
        for line in lines:
            print(f"[fingerprint] {line}")
        _append("GITHUB_STEP_SUMMARY", "".join(f"- {line}\n" for line in lines))
        _append("GITHUB_OUTPUT", f"same={'true' if same else 'false'}\n")
    else:
        if not args.run_id:
            parser.error("record needs --run-id")
        args.record.parent.mkdir(parents=True, exist_ok=True)
        args.record.write_text(json.dumps(recorded(args.site, failures, record, args.run_id, now), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
