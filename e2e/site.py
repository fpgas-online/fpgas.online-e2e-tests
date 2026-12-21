"""A deployment of the /fpgas/ application, and the boards it lists."""

from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import Callable

from bs4 import BeautifulSoup

from e2e.board import Board

SITES = {
    "welland": "https://welland.fpgas.online",
    "ps1": "https://ps1.fpgas.online",
}

# The sites whose name has an IPv6 address. e2e.ipv6 fails a site that is here and has none, and one that has one and
# is not here.
IPV6_SITES = {"welland"}

# welland's card is headed with the board's own name ("acorn-sycamore") and carries its
# host name as data-hostname (fpgas.online-site, December 2026). Older builds head it
# with the host name: "pi-sw2-p46", and ps1, still on the pre-split build, "FPGA pi2".
# Each links <hostname>.html.
_HOSTNAME_PREFIX = re.compile(r"^\s*FPGA\s+", re.IGNORECASE)
_PAGE_HREF = re.compile(r"^[\w.-]+\.html$")
_PLAYER_ID = re.compile(r"^video-player(\d+)$")


@dataclasses.dataclass(frozen=True)
class Site:
    name: str
    base_url: str

    @classmethod
    def from_name(cls, name: str) -> "Site":
        try:
            return cls(name, SITES[name])
        except KeyError:
            raise ValueError(f"unknown site {name!r}; known: {', '.join(sorted(SITES))}") from None

    @property
    def index_url(self) -> str:
        return f"{self.base_url}/fpgas/"

    @property
    def has_ipv6(self) -> bool:
        return self.name in IPV6_SITES

    def url(self, path: str) -> str:
        return f"{self.base_url}{path}"


def parse_boards(html: str) -> list[Board]:
    """Read the board cards off a rendered /fpgas/ page.

    Each card links to its board's <hostname>.html page. On current builds it is an
    element with data-hostname, whose <h1> is the board's name and whose <p class="type">,
    when there is one, its type: together, the FPGA. On older ones it
    is a table whose <h1> holds the hostname with the FPGA name as trailing text; PS1's
    heading reads "FPGA pi2" and names no FPGA at all.
    """
    soup = BeautifulSoup(html, "html.parser")
    boards: list[Board] = []
    for link in soup.find_all("a", href=_PAGE_HREF):
        named = link.find_parent(attrs={"data-hostname": True})
        card = named or link.find_parent("table")
        if card is None:
            continue
        heading = card.find("h1")
        if heading is None:
            if named is not None:  # a board card by its own word, and nothing on it names the board
                raise ValueError(f"the card for {named['data-hostname']!r} has no <h1>")
            continue
        if named is not None:
            hostname = named["data-hostname"]
            if link["href"] != f"{hostname}.html":
                raise ValueError(f"the card for {hostname!r} links {link['href']!r}")
            kind = card.find("p", class_="type")
            fpga = " ".join(e.get_text(" ", strip=True) for e in (heading, kind) if e is not None)
        else:
            hostname = _HOSTNAME_PREFIX.sub("", heading.get_text()).strip()
            fpga = "".join(s for s in heading.next_siblings if isinstance(s, str)).strip()
        # The page is named by hostname, but the page's element ids carry the
        # switch port, which the card's own player id states.
        player = card.find(id=_PLAYER_ID)
        if player is None:
            raise ValueError(f"the card for {hostname!r} has no video-player<port> element to take the port from")
        port = int(_PLAYER_ID.match(player["id"]).group(1))
        boards.append(Board(hostname=hostname, port=port, fpga_board=fpga))
    return boards


def cameras_by_hostname(text: str) -> dict[str, bool | None]:
    """Hostname -> whether its newest registration lists a camera, from the site's /fleet/registry.json.

    Machines the registry calls "missing" are not at their hostname and are left out.
    True if `cameras` lists one or more, False if it is an empty list, None if
    the site does not say (null, or not a list). None is never read as "no
    camera". A text that is not the registry document gives {}: it says
    nothing about any camera.
    """
    try:
        machines = json.loads(text)["machines"]
    except (ValueError, KeyError, TypeError):
        return {}
    found: dict[str, bool | None] = {}
    for machine in machines if isinstance(machines, list) else []:
        if not isinstance(machine, dict) or not isinstance(machine.get("hostname"), str):
            continue
        if machine.get("condition") == "missing":
            continue  # gone: the registry keeps it under its last hostname, where another machine may be now
        cameras = machine.get("cameras")
        hostname, says = machine["hostname"].strip(), bool(cameras) if isinstance(cameras, list) else None
        # two machines on one hostname that disagree say nothing certain: "not known", never "no camera"
        found[hostname] = says if found.get(hostname, says) == says else None
    return found


def detect_cameras(boards: list[Board], fetch: Callable[[str], str]) -> list[Board]:
    """Each board with `has_camera` set from the site's fleet registry.

    `fetch(path)` returns the text at a site path and raises when it cannot
    be read. Anything unreadable (the registry, a board it does not name, a
    board it says nothing of) leaves `has_camera` None, which the suite treats
    as a camera board: only the registry saying "no cameras" removes the camera
    step, so a camera board whose feed died still fails it. Cameras the Pi
    reports are what is connected, not whether the feed is live.

    Each board's `label` comes from the same registry (labels_by_hostname).
    """
    try:
        text = fetch("/fleet/registry.json")
    except Exception:  # noqa: BLE001 - an unreadable registry says nothing about any camera
        text = ""
    cameras, labels = cameras_by_hostname(text), labels_by_hostname(text)
    return [
        dataclasses.replace(board, has_camera=cameras.get(board.hostname), label=labels.get(board.hostname))
        for board in boards
    ]


def labels_by_hostname(text: str) -> dict[str, str]:
    """Hostname -> its labels, from the site's /fleet/registry.json: the boards' labels on the Pi's.

    "acorn-olive 0x0054e48664b04854 on Pi 5 2 GB 285df3f84af242d0"; only the
    Pi's when it lists no board label. Missing machines are left out, and so is
    a hostname two machines claim with different labels: no label is better
    than the wrong one. A text that is not the registry gives {}.
    """
    try:
        machines = json.loads(text)["machines"]
    except (ValueError, KeyError, TypeError):
        return {}
    found: dict[str, str | None] = {}
    for machine in machines if isinstance(machines, list) else []:
        if not isinstance(machine, dict) or not isinstance(machine.get("hostname"), str):
            continue
        if machine.get("condition") == "missing":
            continue
        pi = machine.get("label") if isinstance(machine.get("label"), str) else ""
        boards = machine.get("boards") if isinstance(machine.get("boards"), list) else []
        names = [b["label"].strip() for b in boards if isinstance(b, dict) and isinstance(b.get("label"), str)]
        label = " on ".join(part for part in ("; ".join(n for n in names if n), pi.strip()) if part)
        if not label:
            continue
        hostname = machine["hostname"].strip()
        found[hostname] = label if found.get(hostname, label) == label else None
    return {hostname: label for hostname, label in found.items() if label}


def page_fetcher(page, site: Site) -> Callable[[str], str]:
    """A `fetch(path)` for detect_cameras that reads the site through the browser's request context."""

    def fetch(path: str) -> str:
        response = page.request.get(site.url(path))
        if not response.ok:
            raise RuntimeError(f"{site.url(path)} answered {response.status}")
        return response.text()

    return fetch
