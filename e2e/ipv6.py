"""Whether ssh to a site can be tried over IPv6 from this machine.

Two things can be missing that say nothing about a board: the site may be one
without IPv6 (e2e.site.IPV6_SITES says which have it), and the machine running
the tests may have none (GitHub's hosted runners had none in December 2026).
Only those are reasons to skip. A site whose address is gone, a site that has
one the table does not know of, an address that cannot be one, and a name
server that does not answer are raised.
"""

from __future__ import annotations

import errno
import socket
from urllib.parse import urlsplit

from e2e.quote import masked, quoted
from e2e.site import Site

_NO_ADDRESS = (socket.EAI_NONAME, socket.EAI_NODATA)
_NO_ROUTE = (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EADDRNOTAVAIL, errno.EAFNOSUPPORT)


class IPv6AddressWrong(AssertionError):
    """The site's name has no IPv6 address although the site has IPv6, or the other way round."""


def why_not(site: Site) -> str:
    """Why an ssh login to `site` over IPv6 cannot be tried from here; "" when it can. Sends nothing to the site."""
    host = urlsplit(site.base_url).hostname
    try:
        found = socket.getaddrinfo(host, 22, socket.AF_INET6, socket.SOCK_DGRAM)
    except socket.gaierror as exc:
        if exc.errno not in _NO_ADDRESS:
            raise
        if site.has_ipv6:
            raise IPv6AddressWrong(f"{host} has no IPv6 address any more: nobody reaches the site over IPv6") from exc
        return f"{host} has no IPv6 address, as e2e.site.IPV6_SITES says"
    address = found[0][4]
    if not site.has_ipv6:
        raise IPv6AddressWrong(
            f"{host} has an IPv6 address ({masked(address[0])}) now: add {site.name!r} to IPV6_SITES"
        )
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as probe:
            probe.connect(address)  # a datagram socket: asks for a route and sends nothing
    except OSError as exc:
        if exc.errno not in _NO_ROUTE:
            raise
        return f"this machine has no IPv6 route to {host} ({masked(address[0])}): {masked(str(exc))}"
    return ""


def over_ipv6(command: str) -> str:
    """The printed ssh command with -6, as a visitor adds it; ValueError when the page's own says -4 or is no ssh."""
    words = command.split()
    if words[:1] != ["ssh"] or "-4" in words:
        raise ValueError(f"cannot be tried over IPv6: {quoted(command)}")
    return command if "-6" in words else command.replace("ssh", "ssh -6", 1)
