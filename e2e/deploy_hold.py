"""Is a deploy in progress at a site? If so, the browser test does not test it (#66).

While a deploy restarts a site's boards, a test there fails on boards that are
restarting, and the alarm blames the site. The site says when a deploy is in
progress at /fleet/deploy-hold.json (fpgas.online-site #277). It derives that
from the two facts a root update leaves in the boards' root, read with the fleet
watchdog's own code, so the site, the watchdog and this test agree on what "in
progress" means:

    {"site", "state": "held" | "not held" | "unknown", "held": true | false | null,
     "until": null | ISO, "why": null | text, "alarm": bool, "error": null | text, ...}

Three answers, and nothing in between:

* held: the site is not tested in this run, and the run says why.
* not held, or 404 (a site without the feature, such as ps1 today): tested.
* anything else (state "unknown", an error, a timeout, a body that is not that
  document, a document for another site, state and held that disagree) fails
  loud. A hold that cannot be read must never silence the test, and must never
  let it run into a deploy either: it is not "not held".

Standard library only: the plan job runs this with the runner's bare python3.

usage (in the workflow's plan job, after e2e.schedule_due, with DUE, REASON,
SITES (a JSON list) and IGNORE ("true" or empty) set):
    python3 -m e2e.deploy_hold
prints `due=`, `reason=`, `sites=` (the sites to test, JSON), `held=` (the held
sites, JSON) and `held_why=` (JSON, site -> reason) for $GITHUB_OUTPUT, and
writes what it read to $GITHUB_STEP_SUMMARY.
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone

from e2e.sites import SITES

PATH = "/fleet/deploy-hold.json"
TIMEOUT = 30.0


class HoldUnreadable(Exception):
    """Whether the site is held cannot be told: never read as "not held"."""


@dataclass(frozen=True)
class Hold:
    site: str
    held: bool
    # One line: why it is held, or why it is not ("not held", "no deploy hold at this site").
    why: str


def url(site: str) -> str:
    return SITES[site] + PATH


def parse(site: str, status: int, body: str) -> Hold:
    """The hold that this answer from `site` states, or HoldUnreadable."""
    where = url(site)
    if status == 404:
        return Hold(site, False, f"{site} publishes no deploy hold ({where} is 404): tested")
    if status != 200:
        raise HoldUnreadable(f"{where} answered HTTP {status}")
    try:
        doc = json.loads(body)
    except ValueError as exc:
        raise HoldUnreadable(f"{where} did not answer JSON: {exc}") from None
    if not isinstance(doc, dict):
        raise HoldUnreadable(f"{where} answered {type(doc).__name__}, not the hold's document")
    if doc.get("site") != site:
        raise HoldUnreadable(f"{where} answered for site {doc.get('site')!r}, not {site!r}")
    state, held = doc.get("state"), doc.get("held")
    if state == "unknown":
        error = doc.get("error") or "no reason given"
        raise HoldUnreadable(f"{site} cannot tell whether a deploy is in progress: {error}")
    if state == "not held" and held is False:
        return Hold(site, False, f"{site} is not held: tested")
    if state == "held" and held is True:
        return Hold(site, True, _held_words(site, doc))
    raise HoldUnreadable(f"{where} answered state {state!r} with held {held!r}: not a hold this reader knows")


def _held_words(site: str, doc: dict) -> str:
    until = doc.get("until")
    if until:
        try:
            end = datetime.fromisoformat(until)
        except (TypeError, ValueError):
            raise HoldUnreadable(f"{url(site)} gave an end it is not a time: {until!r}") from None
        if end.utcoffset() is None:
            raise HoldUnreadable(f"{url(site)} gave an end with no offset: {until!r}")
        when = f"until {end.astimezone(timezone.utc):%Y-%m-%d %H:%M} UTC"
    else:
        when = "until the root update ends"
    why = " ".join(str(doc.get("why") or "no reason given").split())
    words = f"{site}: not tested, a deploy is in progress {when} ({why})"
    if doc.get("alarm"):
        words += "; the fleet watchdog alarms on it"
    return words


def fetch(site: str) -> tuple[int, str]:
    """(HTTP status, body) of the site's hold, or HoldUnreadable when there is no answer at all."""
    request = urllib.request.Request(url(site), headers={"User-Agent": "fpgas-online-e2e-tests deploy hold"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return response.status, response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        raise HoldUnreadable(f"{url(site)} could not be read: {exc}") from None


def read(site: str) -> Hold:
    return parse(site, *fetch(site))


# The start of a simulated hold's text, in the held job's step and summary: no one may read it as a real hold.
# e2e.run_alarm counts a held job whose step begins "<site>: " SIMULATED as no hold (#66).
SIMULATED = "SIMULATED hold, no deploy is in progress"


class BadSimulation(ValueError):
    """A dispatch asked to simulate a hold in a way that cannot show the held path. The plan job fails."""


def simulated(site: str) -> Hold:
    """The hold a dispatch with simulate_hold_at=<site> gives that site, without reading it (#66)."""
    return Hold(site, True, f"{site}: {SIMULATED} (simulate_hold_at, a dispatched run that shows the held path): "
                            f"not tested")


def decide(
    due: bool, reason: str, sites: list[str], ignore: bool, reader=None, simulate: str = "", event: str = "",
    audit: bool = False,
) -> dict:
    """The plan's outputs and summary lines, given what e2e.schedule_due decided. HoldUnreadable propagates.

    `simulate`, a site the run tests, is held without reading its hold (simulated()), for a dispatch that shows the
    held path on GitHub without a deploy and without touching a board. With `ignore` it is BadSimulation.
    """
    reader = reader or read
    out = {"due": due, "reason": reason, "sites": list(sites), "held": [], "held_why": {}, "lines": []}
    if simulate:
        if event != "workflow_dispatch":
            raise BadSimulation(
                f"simulate_hold_at={simulate} on a {event or 'unknown'} run: only a dispatch may simulate a hold"
            )
        if audit:
            raise BadSimulation("simulate_hold_at and audit together: an audit does not read holds")
        if ignore:
            raise BadSimulation("simulate_hold_at and ignore_deploy_hold together: a held site cannot be ignored")
        if simulate not in sites:
            raise BadSimulation(f"simulate_hold_at={simulate}, but this run tests only {', '.join(sites)}")
        if not due:
            raise BadSimulation(f"simulate_hold_at={simulate}, but the run is not due ({reason})")
    if not due:
        out["lines"].append("not read: the run is not due, so it tests nothing anyway")
        return out
    if ignore:
        out["lines"].append("ignored: this dispatch was asked to test whatever a deploy holds (ignore_deploy_hold)")
        return out
    kept = []
    for site in sites:
        hold = simulated(site) if site == simulate else reader(site)
        out["lines"].append(hold.why)
        if hold.held:
            out["held"].append(site)
            out["held_why"][site] = hold.why
        else:
            kept.append(site)
    out["sites"] = kept
    if not kept:
        out["due"] = False
        out["reason"] = "every site wanted is held by a deploy: " + "; ".join(out["held_why"].values())
    return out


def main() -> int:
    due = os.environ.get("DUE") == "true"
    reason = os.environ.get("REASON", "")
    sites = json.loads(os.environ["SITES"])
    ignore = os.environ.get("IGNORE") == "true"
    simulate = os.environ.get("SIMULATE", "none")
    simulate = "" if simulate in ("", "none") else simulate
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    try:
        out = decide(
            due, reason, sites, ignore, simulate=simulate, event=os.environ.get("GITHUB_EVENT_NAME", ""),
            audit=os.environ.get("AUDIT") == "true",
        )
    except BadSimulation as exc:
        print(f"::error title=Simulated deploy hold::{exc}", file=sys.stderr)
        if summary:
            with open(summary, "a") as f:
                f.write(f"## Deploy hold\n\n- **simulate_hold_at cannot be used so, and this run stops**: {exc}\n")
        return 1
    except HoldUnreadable as exc:
        message = " ".join(str(exc).split())
        print(f"::error title=Deploy hold unreadable::{message}", file=sys.stderr)
        if summary:
            with open(summary, "a") as f:
                f.write(f"## Deploy hold\n\n- **cannot be read, so this run stops**: {message}\n")
        return 1
    print(f"due={'true' if out['due'] else 'false'}")
    print("reason=" + " ".join(out["reason"].split()))
    print("sites=" + json.dumps(out["sites"]))
    print("held=" + json.dumps(out["held"]))
    print("held_why=" + json.dumps(out["held_why"]))
    if summary:
        with open(summary, "a") as f:
            f.write("## Deploy hold\n\n" + "".join(f"- {line}\n" for line in out["lines"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
