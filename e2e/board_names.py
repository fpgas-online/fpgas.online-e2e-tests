"""--boards names hardware by its label, and finds where it is now through the site's registry (#62).

A hostname is the switch port a Pi is plugged into, not the hardware: another
Pi can take it, and the welland registry already lists hostnames that changed
machine. So `--boards` takes a label, either a board's ("acorn-sycamore
0x0058cc8664b04854") or its Pi's ("Pi 5 2 GB a01e40441f959c20"), and the
machine's hostname is looked up in /fleet/registry.json when the run starts.
The hostname found is an observation, printed with the time it was read.

A name that matches no machine, more than one, or only machines the registry
marks missing, stops the run, naming it; so does a machine found at a hostname
another present machine also claims, or at none: a run aimed at a label must
never test whatever is at a port. A hostname is still accepted, but only for a
machine the registry lists as present there, and its label is printed beside
it.

What was found is kept (`Resolved.machines`): before a board is tested, its
label as read then must still be the one resolved (`mismatch`), and before a
disruptive action the machine at its hostname must still have the resolved
serial (e2e.protection.DisruptionGuard's `pinned`).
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
    hostname: str  # "" when the registry gives none
    pi: str  # the Pi's label
    boards: tuple[str, ...]  # its boards' labels
    serial: str  # lower case; "" when the registry gives none
    missing: bool

    @property
    def label(self) -> str:
        """The board labels on the Pi's, as e2e.site.labels_by_hostname writes them; "" if it has none."""
        names = "; ".join(self.boards)
        return " on ".join(part for part in (names, self.pi) if part)

    @property
    def described(self) -> str:
        """The label, or what stands in for it in a message when the registry gives none."""
        return self.label or f"a machine with no label (serial {self.serial or 'not given'})"


@dataclass(frozen=True)
class Resolved:
    hostnames: frozenset[str]
    lines: list[str] = field(default_factory=list)  # one observation per name, for the run's output
    machines: dict[str, Machine] = field(default_factory=dict)  # hostname -> the machine resolved there


def machines(text: str) -> list[Machine]:
    """Every machine in the registry document, present or missing. Raises BoardNameError if it is not one.

    A machine with no hostname is kept (hostname ""): it still carries its labels, and dropping it could
    make a label two machines carry look like one machine's.
    """
    try:
        listed = json.loads(text)["machines"]
    except (ValueError, KeyError, TypeError) as exc:
        raise BoardNameError(f"the site's registry is not the registry document ({exc!r})") from None
    found = []
    for m in listed if isinstance(listed, list) else []:
        if not isinstance(m, dict):
            continue
        boards = m.get("boards") if isinstance(m.get("boards"), list) else []
        found.append(Machine(
            hostname=m["hostname"].strip() if isinstance(m.get("hostname"), str) else "",
            pi=m["label"].strip() if isinstance(m.get("label"), str) else "",
            boards=tuple(b["label"].strip() for b in boards if isinstance(b, dict) and isinstance(b.get("label"), str)
                         and b["label"].strip()),
            serial=m["serial"].strip().lower() if isinstance(m.get("serial"), str) else "",
            missing=m.get("condition") == "missing",
        ))
    return found


def _named(name: str, machine: Machine) -> bool:
    return name in (machine.pi, machine.label) or name in machine.boards


def resolve(names: set[str], text: str, read_at: datetime) -> Resolved:
    """The hostname of each name in --boards, from the registry `text` read at `read_at`; BoardNameError if not one."""
    listed = machines(text)
    when = f"{read_at:%Y-%m-%d %H:%M:%S} UTC"
    hostnames, lines, found = set(), [], {}
    for name in sorted(names):
        by_label = [m for m in listed if _named(name, m)]
        by_hostname = [m for m in listed if m.hostname and m.hostname == name]
        matched, what = (by_label, "label") if by_label else (by_hostname, "hostname")
        present = [m for m in matched if not m.missing]
        if not matched:
            raise BoardNameError(f"--boards {name!r} matches no machine's label or hostname in the site's registry "
                                 f"(read {when}); a label must be spelled exactly as on the hardware")
        if not present:
            gone = "; ".join(f"{m.described} (last at {m.hostname or 'no hostname'})" for m in matched)
            raise BoardNameError(f"--boards {name!r} matches only a machine the registry marks missing (read {when}): "
                                 f"{gone}")
        if len(present) > 1:
            many = "; ".join(f"{m.described} at {m.hostname or 'no hostname'}" for m in present)
            raise BoardNameError(f"--boards {name!r} matches {len(present)} machines by {what} (read {when}): {many}; "
                                 f"name one by a label that is only its own")
        machine = present[0]
        if not machine.hostname:
            raise BoardNameError(f"--boards {name!r} is {machine.described}, which the site's registry gives no "
                                 f"hostname (read {when}), so where it is cannot be told")
        others = [m for m in listed if m is not machine and not m.missing and m.hostname == machine.hostname]
        if others:
            also = "; ".join(m.described for m in others)
            raise BoardNameError(f"--boards {name!r} is {machine.described}, at {machine.hostname}, which the site's "
                                 f"registry also gives to {also} (read {when}): which one is there cannot be told")
        hostnames.add(machine.hostname)
        found[machine.hostname] = machine
        if what == "label":
            lines.append(f"--boards {name!r}: {machine.described} is at {machine.hostname} "
                         f"(the site's registry, read {when})")
        else:
            lines.append(f"--boards {name!r} is a hostname, a switch port: {machine.described} is at it (the site's "
                         f"registry, read {when}); name the hardware by its label instead")
    return Resolved(frozenset(hostnames), lines, found)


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


def mismatch(resolved: Resolved, hostname: str, label_now: str | None) -> str:
    """Why the board at `hostname` is not the machine --boards named, or "" if it is.

    `label_now` is the label the site's registry gives that hostname when the board is about to be tested
    (Board.label, None when it gives none or two machines claim it). Not a hostname --boards resolved: "".
    """
    machine = resolved.machines.get(hostname)
    if machine is None or (label_now or "") == machine.label:
        return ""
    now = repr(label_now) if label_now else "no single label"
    return (f"--boards named {machine.described}, at {hostname} when the run started; the site's registry now gives "
            f"{hostname} {now}, so it is not tested as that machine")


def mismatch_now(resolved: Resolved, hostname: str, fetch: Callable[[str], str]) -> str:
    """`mismatch` against the site's registry read now through `fetch(path)`, for a board about to be opened.

    Not a hostname --boards resolved: "" and no read. A registry that cannot be read refuses the board.
    """
    if hostname not in resolved.machines:
        return ""
    from e2e.site import labels_by_hostname  # here: e2e.site imports the browser side

    try:
        text = fetch("/fleet/registry.json")
    except Exception as exc:  # noqa: BLE001 - whatever stopped the read is the reason the board is refused
        return (f"the site's registry could not be read to check that {hostname} is still "
                f"{resolved.machines[hostname].described}: {exc}")
    return mismatch(resolved, hostname, labels_by_hostname(text).get(hostname))
