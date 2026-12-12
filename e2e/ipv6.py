"""Whether ssh to a site can be tried over IPv6 from this machine.

Two things can be missing that say nothing about a board: the site may publish
no IPv6 address, and the machine running the tests may have no IPv6 (GitHub's
hosted runners had none in December 2026). Both are reasons to skip, told apart. Anything else,
such as a name server that does not answer, is an error and is raised.
"""

from __future__ import annotations

import socket

_NO_ADDRESS = (socket.EAI_NONAME, socket.EAI_NODATA)


def why_not(host: str, port: int) -> str:
    """Why an ssh login to `host` over IPv6 cannot be tried from here; "" when it can."""
    try:
        found = socket.getaddrinfo(host, port, socket.AF_INET6, socket.SOCK_DGRAM)
    except socket.gaierror as exc:
        if exc.errno in _NO_ADDRESS:
            return f"{host} has no IPv6 address"
        raise
    with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(found[0][4])  # a datagram socket: asks for a route and sends nothing
        except OSError as exc:
            return f"this machine has no IPv6 route to {host} ({found[0][4][0]}): {exc}"
    return ""


def over_ipv6(command: str) -> str:
    """The printed ssh command with -6, as a visitor adds it; ValueError when the page's own says -4 or is no ssh."""
    words = command.split()
    if words[:1] != ["ssh"] or "-4" in words:
        raise ValueError(f"cannot be tried over IPv6: {command!r}")
    return command if "-6" in words else command.replace("ssh", "ssh -6", 1)
