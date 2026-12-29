"""Unit tests never reach a site or a board, nor anything else off this machine.

On 29 Dec 2026 a unit-test run of e2e.daily_full, before its tests had a fake for the daily run's new in-use check
(e2e.inuse, issue 145), read welland's registry and board page and logged in by ssh to acorn-olive's and
acorn-willow's Pis, for real. A guard that names the functions that reach out depends on someone remembering them, so
this one does not: in every unit test,

* a socket connect, or a name lookup, to anything but this machine (loopback, or a Unix socket) fails at once;
* starting ssh, scp, sftp, curl, wget or gh fails at once, by subprocess or by pexpect.

Each fails with the same AssertionError, saying what was tried, and is recorded: code under test that catches the
error (a check that turns any failure into "unknown") cannot hide the attempt, as the session then fails, listing
every test that tried. A test that needs one of these passes its own fake.
The opt-out marker, `reaches_network`, exists only so that its absence can be checked: no unit test may carry it
(tests/unit/test_no_network.py, and the collection hook below).
"""

import ipaddress
import os
import socket
import subprocess

import pexpect
import pytest

OPT_OUT = "reaches_network"
REFUSED_PROGRAMS = {"ssh", "scp", "sftp", "curl", "wget", "gh"}


class NetworkRefused(AssertionError):
    """A unit test tried to reach something off this machine."""


# (test, what it tried), for every refusal in this session, caught by the code under test or not.
TRIED: list[tuple[str, str]] = []
_current = {"test": "?"}


def _local(host) -> bool:
    if host in (None, "", "localhost"):
        return True
    try:
        return ipaddress.ip_address(str(host).split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _refuse(what: str):
    TRIED.append((_current["test"], what))
    raise NetworkRefused(
        f"a unit test tried to reach off this machine: {what}; pass a fake instead (tests/unit/conftest)"
    )


def _program(argv) -> str:
    first = argv if isinstance(argv, str) else (argv[0] if argv else "")
    first = str(first).split()[0] if isinstance(argv, str) and first else str(first)
    return os.path.basename(first)


def pytest_configure(config):
    config.addinivalue_line("markers", f"{OPT_OUT}: never used: a unit test must not reach off this machine")


def pytest_collection_modifyitems(config, items):
    carrying = [item.nodeid for item in items if item.get_closest_marker(OPT_OUT) and "tests/unit" in item.nodeid]
    if carrying:
        raise pytest.UsageError(f"unit tests may not carry @pytest.mark.{OPT_OUT}: {', '.join(carrying)}")


def pytest_terminal_summary(terminalreporter):
    if TRIED:
        terminalreporter.section("unit tests that tried to reach off this machine")
        for test, what in TRIED:
            terminalreporter.write_line(f"{test}: {what}")


def pytest_sessionfinish(session, exitstatus):
    if TRIED and session.exitstatus == 0:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture(autouse=True)
def no_network(monkeypatch, request):
    _current["test"] = request.node.nodeid
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex
    real_getaddrinfo, real_popen, real_spawn = socket.getaddrinfo, subprocess.Popen, pexpect.spawn

    def address_ok(sock, address) -> bool:
        if sock.family == getattr(socket, "AF_UNIX", None):
            return True
        return _local(address[0] if isinstance(address, tuple) else address)

    def connect(sock, address):
        if not address_ok(sock, address):
            _refuse(f"a socket connect to {address!r}")
        return real_connect(sock, address)

    def connect_ex(sock, address):
        if not address_ok(sock, address):
            _refuse(f"a socket connect to {address!r}")
        return real_connect_ex(sock, address)

    def getaddrinfo(host, *args, **kwargs):
        if not _local(host):
            _refuse(f"a name lookup of {host!r}")
        return real_getaddrinfo(host, *args, **kwargs)

    class Popen(real_popen):
        def __init__(self, args, *rest, **kwargs):
            if _program(args) in REFUSED_PROGRAMS:
                _refuse(f"starting {_program(args)}")
            super().__init__(args, *rest, **kwargs)

    def spawn(command, args=(), *rest, **kwargs):
        if _program(command) in REFUSED_PROGRAMS:
            _refuse(f"starting {_program(command)}")
        return real_spawn(command, args, *rest, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(subprocess, "Popen", Popen)
    monkeypatch.setattr(pexpect, "spawn", spawn)
