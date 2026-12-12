"""The ssh login over IPv6: when it can be tried, with which command, and what the journey makes of it."""

import errno
import socket
from types import SimpleNamespace

import pytest

from e2e import ipv6, journeys
from e2e.board import Board
from e2e.evidence import EvidenceLog
from e2e.site import Site
from e2e.sshclient import SshUnreachable, printed_command_argv
from tests.unit.test_direct_ssh_journey import _Page
from tests.unit.test_sshbanner import PAGE_DASH4

PAGE = PAGE_DASH4.replace("ssh -4 -p", "ssh -p")
FOUND = [(socket.AF_INET6, socket.SOCK_DGRAM, 17, "", ("2001:db8::1", 24422, 0, 0))]


@pytest.fixture
def network(monkeypatch):
    """network(found or an exception, no route or no IPv6 at all): what the name server and the kernel say."""

    def set_to(found, no_route=None, no_socket=None):
        def getaddrinfo(host, port, family, kind):
            assert (host.endswith(".fpgas.online"), family) == (True, socket.AF_INET6)
            if isinstance(found, Exception):
                raise found
            return found

        class Probe:
            def __init__(self, family, kind):
                assert (family, kind) == (socket.AF_INET6, socket.SOCK_DGRAM)
                if no_socket:
                    raise no_socket

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def connect(self, address):
                assert address == FOUND[0][4]
                if no_route:
                    raise no_route

        monkeypatch.setattr(ipv6.socket, "getaddrinfo", getaddrinfo)
        monkeypatch.setattr(ipv6.socket, "socket", Probe)

    return set_to


WELLAND, PS1 = Site.from_name("welland"), Site.from_name("ps1")
GONE = socket.gaierror(socket.EAI_NONAME, "no address")


def test_only_what_says_nothing_of_the_site_is_a_reason_to_skip(network):
    network(FOUND)
    assert ipv6.why_not(WELLAND) == ""
    network(FOUND, no_route=OSError(errno.ENETUNREACH, "Network is unreachable"))
    assert "this machine has no IPv6 route to welland.fpgas.online (2001:db8::1)" in ipv6.why_not(WELLAND)
    network(FOUND, no_socket=OSError(errno.EAFNOSUPPORT, "Address family not supported"))
    assert "this machine has no IPv6 route" in ipv6.why_not(WELLAND), "IPv6 switched off in the kernel"
    for code in (socket.EAI_NONAME, socket.EAI_NODATA):
        network(socket.gaierror(code, "no address"))
        assert ipv6.why_not(PS1).startswith("ps1.fpgas.online has no IPv6 address")


def test_what_is_wrong_at_the_site_is_raised(network):
    network(GONE)
    with pytest.raises(ipv6.IPv6AddressWrong, match="welland.fpgas.online has no IPv6 address any more"):
        ipv6.why_not(WELLAND)
    network(FOUND)
    with pytest.raises(ipv6.IPv6AddressWrong, match="add 'ps1' to IPV6_SITES"):
        ipv6.why_not(PS1)
    network(socket.gaierror(socket.EAI_AGAIN, "the name server does not answer"))
    with pytest.raises(socket.gaierror):
        ipv6.why_not(WELLAND)
    network(FOUND, no_route=OSError(errno.EINVAL, "Invalid argument"))  # as for a link-local address
    with pytest.raises(OSError, match="Invalid argument"):
        ipv6.why_not(WELLAND)


def test_the_command_is_the_pages_with_dash_6():
    command = ipv6.over_ipv6("ssh -p 24422 pi@welland.fpgas.online")
    assert command == "ssh -6 -p 24422 pi@welland.fpgas.online"
    assert printed_command_argv(command)[:2] == ["ssh", "-6"], "the client takes it"
    assert ipv6.over_ipv6(command) == command
    for other in ("ssh -4 -p 24422 pi@welland.fpgas.online", "telnet welland.fpgas.online", ""):
        with pytest.raises(ValueError):
            ipv6.over_ipv6(other)


def _run(monkeypatch, page=PAGE, hostname="pi-sw2-p44", error=None):
    handed = []

    def login(command, commands, known_hosts, timeout):
        handed.append(command)
        if error:
            raise error
        return SimpleNamespace(banner="example1\n", outputs={"hostname": hostname + "\n"})

    monkeypatch.setattr(journeys, "log_in_with_the_printed_command", login)
    log = EvidenceLog()
    session = SimpleNamespace(board=Board("pi-sw2-p44", 44, "Arty"), page=_Page(page))
    journeys.direct_ssh_works_over_ipv6(session, log, known_hosts=None)
    return log, handed


def test_one_login_over_ipv6_that_must_reach_the_same_board(monkeypatch):
    log, handed = _run(monkeypatch)
    assert (handed, log.failures) == (["ssh -6 -p 24422 pi@welland.fpgas.online"], [])
    with pytest.raises(AssertionError, match="ssh reached the board the page said it would"):
        _run(monkeypatch, hostname="pi-sw2-p46")


def test_a_port_closed_over_ipv6_only_is_a_failure(monkeypatch):
    with pytest.raises(journeys.SshPortUnreachable, match="ssh -6 -p 24422"):
        _run(monkeypatch, error=SshUnreachable("connect to host: Connection refused"))


def test_a_page_that_prints_dash_4_is_a_failed_claim_that_quotes_it(monkeypatch):
    log, handed = _run(monkeypatch, page=PAGE_DASH4)
    assert handed == []
    assert [e.description for e in log.failures] == ["the page prints an ssh command that can use IPv6"]
    assert "ssh -4 -p 24422" in log.failures[0].detail
