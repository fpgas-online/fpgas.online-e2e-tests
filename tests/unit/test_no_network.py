"""The unit tests' guard (tests/unit/conftest.py) refuses every way off this machine, and no test opts out of it."""

import os
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

import pexpect
import pytest

from tests.unit import conftest as guard


@pytest.fixture
def refused():
    """Each refusal a test provokes on purpose is taken back out of the session's record."""
    before = len(guard.TRIED)
    yield
    assert len(guard.TRIED) > before, "nothing was refused"
    del guard.TRIED[before:]


@pytest.mark.parametrize(
    "attempt",
    [
        lambda: socket.create_connection(("192.0.2.1", 22), timeout=1),
        lambda: socket.getaddrinfo("welland.fpgas.online", 443),
        lambda: urllib.request.urlopen("https://welland.fpgas.online/fleet/registry.json", timeout=1),
        lambda: subprocess.run(["ssh", "-p", "1", "pi@192.0.2.1", "true"], check=False),
        lambda: subprocess.run("curl https://example.invalid", shell=False, check=False),
        lambda: subprocess.run(["gh", "api", "user"], check=False),
        lambda: pexpect.spawn("ssh", ["-p", "1", "pi@192.0.2.1"]),
        lambda: subprocess.run(["env", "ssh", "pi@192.0.2.1"], check=False),
        lambda: subprocess.run(["timeout", "5", "/usr/bin/ssh", "pi@192.0.2.1"], check=False),
        lambda: subprocess.run(["sh", "-c", "ssh pi@192.0.2.1 true"], check=False),
        lambda: subprocess.run("ssh pi@192.0.2.1 true", shell=True, check=False),
        lambda: subprocess.run([b"ssh", b"pi@192.0.2.1"], check=False),
        lambda: subprocess.run([sys.executable, "-m", "pytest", "tests/shared", "--site", "welland"], check=False),
        lambda: os.system("curl https://example.invalid"),
        lambda: os.posix_spawn("/usr/bin/env", ["env", "ssh", "pi@192.0.2.1"], os.environ),
        lambda: pexpect.run("ssh -p 1 pi@192.0.2.1"),
    ],
)
def test_every_way_off_this_machine_is_refused(attempt, refused):
    with pytest.raises(guard.NetworkRefused):
        attempt()


def test_this_machine_is_allowed():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    try:
        socket.create_connection(server.getsockname(), timeout=1).close()
    finally:
        server.close()


def test_no_unit_test_carries_the_opt_out_marker():
    here = Path(__file__).parent
    marker = f"mark.{guard.OPT_OUT}"
    carrying = [p.name for p in here.glob("*.py") if p.name not in ("conftest.py", Path(__file__).name)
                and marker in p.read_text()]
    assert carrying == []


def test_a_pytest_started_from_a_unit_test_refuses_to_run(tmp_path):
    """The one guard that reaches a child process: tests/conftest.py refuses a session under E2E_UNIT_TEST_GUARD."""
    assert os.environ.get(guard.GUARD_ENV) == "1"
    root = Path(__file__).parents[2]
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:playwright", "--co", "-q",
         str(root / "tests" / "unit" / "test_presslog.py")],
        cwd=root, capture_output=True, text=True, check=False,
    )
    assert done.returncode != 0
    assert "started from a unit test" in done.stderr + done.stdout


def test_an_ordinary_local_program_still_runs():
    assert subprocess.run(["true"], check=False).returncode == 0
