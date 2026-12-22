"""--boards names hardware by its label, and finds where it is now through the site's registry (#62).

A hostname is the switch port a Pi is plugged into, not the hardware: another
Pi can take it, and the welland registry already lists hostnames that changed
machine. So `--boards` takes a label, either a board's ("acorn-sycamore
0x0058cc8664b04854") or its Pi's ("Pi 5 2 GB a01e40441f959c20"), and the
machine's hostname is looked up in /fleet/registry.json when the run starts.
The hostname found is an observation, printed with the time it was read.

A name that matches no machine, more than one, or only machines the registry
marks missing, stops the run, naming it: a run aimed at a label must never test
whatever is at a port. A hostname is still accepted, but only for a machine the
registry lists as present there, and its label is printed beside it.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone


class BoardNameError(ValueError):
    """A name in --boards cannot be resolved to exactly one present machine. The run stops."""


@dataclass(frozen=True)
class Machine:
    hostname: str
    pi: str  # the Pi's label
    boards: tuple[str, ...]  # its boards' labels
    missing: bool

    @property
    def label(self) -> str:
        """The board labels on the Pi's, as e2e.site.labels_by_hostname writes them."""
        names = "; ".join(self.boards)
        return " on ".join(part for part in (names, self.pi) if part)


@dataclass(frozen=True)
class Resolved:
    hostnames: frozenset[str]
    lines: list[str] = field(default_factory=list)  # one observation per name, for the run's output


def machines(text: str) -> list[Machine]:
    """Every machine in the registry document, present or missing. Raises BoardNameError if it is not one."""
    try:
        listed = json.loads(text)["machines"]
    except (ValueError, KeyError, TypeError) as exc:
        raise BoardNameError(f"the site's registry is not the registry document ({exc!r})") from None
    found = []
    for m in listed if isinstance(listed, list) else []:
        if not isinstance(m, dict) or not isinstance(m.get("hostname"), str):
            continue
        boards = m.get("boards") if isinstance(m.get("boards"), list) else []
        found.append(Machine(
            hostname=m["hostname"].strip(),
            pi=m["label"].strip() if isinstance(m.get("label"), str) else "",
            boards=tuple(b["label"].strip() for b in boards if isinstance(b, dict) and isinstance(b.get("label"), str)
                         and b["label"].strip()),
            missing=m.get("condition") == "missing",
        ))
    return found


def _named(name: str, machine: Machine) -> bool:
    return name in (machine.pi, machine.label) or name in machine.boards


def resolve(names: set[str], text: str, read_at: datetime) -> Resolved:
    """The hostname of each name in --boards, from the registry `text` read at `read_at`; BoardNameError if not one."""
    listed = machines(text)
    when = f"{read_at:%Y-%m-%d %H:%M:%S} UTC"
    hostnames, lines = set(), []
    for name in sorted(names):
        by_label = [m for m in listed if _named(name, m)]
        by_hostname = [m for m in listed if m.hostname == name]
        matched, what = (by_label, "label") if by_label else (by_hostname, "hostname")
        present = [m for m in matched if not m.missing]
        if not matched:
            raise BoardNameError(f"--boards {name!r} matches no machine's label or hostname in the site's registry "
                                 f"(read {when})")
        if not present:
            gone = "; ".join(f"{m.label} (last at {m.hostname})" for m in matched)
            raise BoardNameError(f"--boards {name!r} matches only a machine the registry marks missing (read {when}): "
                                 f"{gone}")
        if len(present) > 1:
            many = "; ".join(f"{m.label} at {m.hostname}" for m in present)
            raise BoardNameError(f"--boards {name!r} matches {len(present)} machines by {what} (read {when}): {many}; "
                                 f"name one by a label that is only its own")
        machine = present[0]
        hostnames.add(machine.hostname)
        if what == "label":
            lines.append(f"--boards {name!r}: {machine.label} is at {machine.hostname} "
                         f"(the site's registry, read {when})")
        else:
            lines.append(f"--boards {name!r} is a hostname, a switch port: {machine.label} is at it (the site's "
                         f"registry, read {when}); name the hardware by its label instead")
    return Resolved(frozenset(hostnames), lines)


def wanted(
    names: set[str], base_url: str, fetch: Callable[[str], str], now: Callable[[], datetime] | None = None,
) -> Resolved:
    """Resolve the names of --boards against the registry at `base_url`, read once now. BoardNameError if not.

    No names, no read: the option was not given.
    """
    if not names:
        return Resolved(frozenset())
    url = f"{base_url}/fleet/registry.json"
    read_at = (now or (lambda: datetime.now(timezone.utc)))()
    try:
        text = fetch(url)
    except Exception as exc:  # noqa: BLE001 - whatever stopped the read is the reason the run stops
        raise BoardNameError(f"--boards needs the site's registry to find its boards, and {url} could not be read: "
                             f"{exc}") from exc
    return resolve(names, text, read_at)
