"""Unit tests never reach a site or a board, nor anything else off this machine.

On 29 Dec 2026 a unit-test run of e2e.daily_full, before its tests had a fake for the daily run's new in-use check
(e2e.inuse, issue 145), read welland's registry and board page and logged in by ssh to acorn-olive's and
acorn-willow's Pis, for real. A guard that names the functions that reach out depends on someone remembering them, so
this one does not name functions. In every unit test, in this process:

* a socket connect, or a name lookup, to anything but this machine (loopback, or a Unix socket) fails at once;
* starting a program (subprocess, os.system, os.posix_spawn, pexpect.spawn or pexpect.run) fails at once when any
  word of its command is ssh, scp, sftp, curl, wget or gh, by itself or as a path (so `env ssh`, `timeout 5 ssh` and
  `sh -c "ssh ..."` are caught too), or is `--site` or names `tests/shared`, the live suite;

and in any process a unit test starts, which no monkeypatch reaches: E2E_UNIT_TEST_GUARD is set, and tests/conftest.py
refuses to start a pytest session under it, so `python -m pytest tests/shared --site welland` started from a unit
test stops before it collects anything. What it cannot catch: a child that is not pytest and reaches out by itself
in a way not named above (a Python child opening its own socket, say).

Each fails with the same AssertionError, saying what was tried, and is recorded: code under test that catches the
error (a check that turns any failure into "unknown") cannot hide the attempt, as the session then fails, listing
every test that tried. A test that needs one of these passes its own fake.
The opt-out marker, `reaches_network`, exists only so that its absence can be checked: no unit test may carry it
(tests/unit/test_no_network.py, and the collection hook below).
"""

import ipaddress
import os
import shlex
import socket
import subprocess
import sys

import pexpect
import pytest

OPT_OUT = "reaches_network"
REFUSED_PROGRAMS = {"ssh", "scp", "sftp", "curl", "wget", "gh"}
# Set for every unit test; tests/conftest.py refuses a pytest session started under it.
GUARD_ENV = "E2E_UNIT_TEST_GUARD"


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


def _words(command) -> list[str]:
    """Every word of a command, given as a string (split as a shell would, roughly) or as a list; bytes decoded."""
    if isinstance(command, (str, bytes, os.PathLike)):
        command = [command]
    words = []
    for part in command or ():
        part = os.fsdecode(part) if isinstance(part, (bytes, os.PathLike)) else str(part)
        try:
            words += shlex.split(part)
        except ValueError:
            words += part.split()
    return words


def _refused_word(command) -> str | None:
    for word in _words(command):
        if os.path.basename(word) in REFUSED_PROGRAMS or word == "--site" or "tests/shared" in word:
            return word
    return None


def _check_start(how: str, command) -> None:
    if (word := _refused_word(command)) is not None:
        _refuse(f"{how} with {word!r} in its command")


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
    real_system = os.system
    pexpect_run_module = sys.modules["pexpect.run"]
    real_run_spawn = pexpect_run_module.spawn
    real_posix_spawns = {name: getattr(os, name) for name in ("posix_spawn", "posix_spawnp") if hasattr(os, name)}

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
            _check_start("a subprocess", args)
            super().__init__(args, *rest, **kwargs)

    def spawn(command, args=(), *rest, **kwargs):
        _check_start("pexpect.spawn", [command, *args])
        return real_spawn(command, args, *rest, **kwargs)

    def run_spawn(command, args=(), *rest, **kwargs):
        _check_start("pexpect.run", [command, *args])
        return real_run_spawn(command, args, *rest, **kwargs)

    def system(command):
        _check_start("os.system", command)
        return real_system(command)

    def posix_spawn_of(name):
        def posix_spawn(path, argv, *rest, **kwargs):
            _check_start(f"os.{name}", [path, *argv])
            return real_posix_spawns[name](path, argv, *rest, **kwargs)

        return posix_spawn

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(subprocess, "Popen", Popen)
    monkeypatch.setattr(pexpect, "spawn", spawn)
    monkeypatch.setattr(pexpect_run_module, "spawn", run_spawn)
    monkeypatch.setattr(os, "system", system)
    for name in real_posix_spawns:
        monkeypatch.setattr(os, name, posix_spawn_of(name))
    monkeypatch.setenv(GUARD_ENV, "1")
