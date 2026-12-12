"""The ssh login over IPv6: when it can be tried, with which command, and what the journey makes of it."""

import errno
import socket
from types import SimpleNamespace

import pytest

from e2e import ipv6, journeys
from e2e.board import Board
from e2e.evidence import EvidenceLog
from e2e.sshclient import SshUnreachable, printed_command_argv
from tests.unit.test_direct_ssh_journey import _Page
from tests.unit.test_sshbanner import PAGE_DASH4

PAGE = PAGE_DASH4.replace("ssh -4 -p", "ssh -p")
FOUND = [(socket.AF_INET6, socket.SOCK_DGRAM, 17, "", ("2001:db8::1", 24422, 0, 0))]


class _Probe:
    """A datagram socket with or without a route."""

    error = None

    def __init__(self, family, kind):
        assert (family, kind) == (socket.AF_INET6, socket.SOCK_DGRAM)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def connect(self, address):
        assert address == FOUND[0][4]
        if self.error:
            raise self.error


@pytest.fixture
def network(monkeypatch):
    """network(found or an exception, route error): what the name server and the routing table say."""

    def set_to(found, route=None):
        def getaddrinfo(host, port, family, kind):
            assert (host, port, family) == ("welland.fpgas.online", 24422, socket.AF_INET6)
            if isinstance(found, Exception):
                raise found
            return found

        monkeypatch.setattr(ipv6.socket, "getaddrinfo", getaddrinfo)
        monkeypatch.setattr(ipv6.socket, "socket", type("P", (_Probe,), {"error": route}))

    return set_to


def test_what_is_missing_is_told_apart(network):
    ask = ("welland.fpgas.online", 24422)
    network(FOUND)
    assert ipv6.why_not(*ask) == ""
    network(FOUND, OSError(errno.ENETUNREACH, "Network is unreachable"))
    assert "this machine has no IPv6 route to welland.fpgas.online (2001:db8::1)" in ipv6.why_not(*ask)
    for code in (socket.EAI_NONAME, socket.EAI_NODATA):
        network(socket.gaierror(code, "no address"))
        assert ipv6.why_not(*ask) == "welland.fpgas.online has no IPv6 address"
    network(socket.gaierror(socket.EAI_AGAIN, "the name server does not answer"))
    with pytest.raises(socket.gaierror):
        ipv6.why_not(*ask)


def test_the_command_is_the_pages_with_dash_6():
    command = ipv6.over_ipv6("ssh -p 24422 pi@welland.fpgas.online")
    assert command == "ssh -6 -p 24422 pi@welland.fpgas.online"
    assert printed_command_argv(command)[:2] == ["ssh", "-6"], "the client takes it"
    assert ipv6.over_ipv6(command) == command
    for other in ("ssh -4 -p 24422 pi@welland.fpgas.online", "telnet welland.fpgas.online", ""):
        with pytest.raises(ValueError):
            ipv6.over_ipv6(other)


def _run(monkeypatch, hostname="pi-sw2-p44", error=None):
    handed = []

    def login(command, commands, known_hosts, timeout):
        handed.append(command)
        if error:
            raise error
        return SimpleNamespace(banner="example1\n", outputs={"hostname": hostname + "\n"})

    monkeypatch.setattr(journeys, "log_in_with_the_printed_command", login)
    log = EvidenceLog()
    session = SimpleNamespace(board=Board("pi-sw2-p44", 44, "Arty"), page=_Page(PAGE))
    return journeys.direct_ssh_works_over_ipv6(session, log, known_hosts=None), log, handed


def test_one_login_over_ipv6_that_must_reach_the_same_board(monkeypatch, network):
    network(FOUND)
    reason, log, handed = _run(monkeypatch)
    assert (reason, handed, log.failures) == ("", ["ssh -6 -p 24422 pi@welland.fpgas.online"], [])
    with pytest.raises(AssertionError, match="ssh reached the board the page said it would"):
        _run(monkeypatch, hostname="pi-sw2-p46")


def test_a_port_closed_over_ipv6_only_is_a_failure_not_a_skip(monkeypatch, network):
    network(FOUND)
    with pytest.raises(journeys.SshPortUnreachable, match="ssh -6 -p 24422"):
        _run(monkeypatch, error=SshUnreachable("connect to host: Connection refused"))


def test_without_ipv6_no_login_is_made_and_the_reason_is_returned(monkeypatch, network):
    network(FOUND, OSError(errno.ENETUNREACH, "Network is unreachable"))
    reason, log, handed = _run(monkeypatch)
    assert "no IPv6 route" in reason and handed == [] and log.failures == []
