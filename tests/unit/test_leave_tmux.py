"""WebTerminal.LEAVE_COMMAND in a real tmux: it ends only a shell that is this login's own.

Each case builds the board's shape on a private tmux server (its socket under
tmp_path): session "default" with the help window 0, and logins as clients
attached through a pty. The command is typed into a pane, as a login types it,
and the test looks at whether that pane's window survived. Skipped where tmux
is not installed.
"""

import os
import shutil
import subprocess
import time

import pexpect
import pytest

from e2e.terminal import WebTerminal

pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is not installed")

BASH = "bash --norc --noprofile"


class Server:
    def __init__(self, tmp_path):
        self.sock = str(tmp_path / "tmux.sock")
        self.conf = tmp_path / "tmux.conf"
        self.conf.write_text("")
        self.clients = []
        # setup-pi's shape: the help window 0 in session "default" (a sleep stands in for the help text)
        self.tmux("new-session", "-d", "-s", "default", "-n", "h", "sleep 600")

    def tmux(self, *args, check=True):
        return subprocess.run(
            ["tmux", "-S", self.sock, "-f", str(self.conf), *args], capture_output=True, text=True, check=check
        )

    def attach(self, session):
        # tmux refuses to attach without a terminal type, and CI runners have no TERM
        env = {**os.environ, "TERM": "xterm-256color"}
        client = pexpect.spawn("tmux", ["-S", self.sock, "attach", "-t", session], dimensions=(24, 80), env=env)
        self.clients.append(client)
        self.wait(lambda: session in self.tmux("list-clients", "-F", "#{client_session}").stdout.split())

    def wait(self, done, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not done():
            if time.monotonic() > deadline:
                raise AssertionError("tmux did not get there in time")
            time.sleep(0.05)

    def window_ids(self):
        return set(self.tmux("list-windows", "-a", "-F", "#{window_id}", check=False).stdout.split())

    def leave(self, target):
        """Type the command into the pane at `target`; return whether its window survived."""
        window = self.tmux("display", "-p", "-t", target, "#{window_id}").stdout.strip()
        pane = self.tmux("display", "-p", "-t", target, "#{pane_id}").stdout.strip()
        time.sleep(0.3)  # let bash reach its prompt
        self.tmux("send-keys", "-t", pane, WebTerminal.LEAVE_COMMAND, "Enter")
        try:
            self.wait(lambda: window not in self.window_ids(), timeout=2.0)
            return False
        except AssertionError:
            out = self.tmux("capture-pane", "-p", "-t", pane).stdout
            assert any(line.strip() == WebTerminal.LEAVE_KEPT for line in out.splitlines()), out
            return True

    def close(self):
        for client in self.clients:
            client.close(force=True)
        self.tmux("kill-server", check=False)


@pytest.fixture
def server(tmp_path):
    s = Server(tmp_path)
    yield s
    s.close()


def _login(server, name):
    """setup-pi's login: a session in the group of default, a new window of its own, a client on it."""
    server.tmux("new-session", "-d", "-t", "default", "-s", name)
    server.tmux("new-window", "-t", name, BASH)
    server.attach(name)


def test_the_logins_own_window_is_closed(server):
    _login(server, "default-1")
    assert server.leave("default-1:1") is False


def test_window_0_is_never_closed(server):
    server.tmux("respawn-pane", "-k", "-t", "default:0", BASH)
    server.attach("default")
    assert server.leave("default:0") is True


def test_a_window_another_session_is_on_is_kept(server):
    _login(server, "default-1")
    server.tmux("select-window", "-t", "default:1")  # session "default" has window 1 current too
    assert server.leave("default-1:1") is True


def test_a_shell_started_inside_the_logins_window_is_kept(server):
    """A shell started inside the window is not the pane's own process: it must not exit, or its parent is left."""
    _login(server, "default-1")
    server.tmux("send-keys", "-t", "default-1:1", BASH, "Enter")
    assert server.leave("default-1:1") is True


def test_a_window_with_two_panes_is_kept(server):
    _login(server, "default-1")
    server.tmux("split-window", "-t", "default-1:1", BASH)
    assert server.leave("default-1:1.0") is True


def test_one_session_shared_by_two_clients_is_kept(server):
    """Logins that all attach to one session share its current window: two clients, one session."""
    server.tmux("new-window", "-t", "default", BASH)
    server.tmux("select-window", "-t", "default:1")
    server.attach("default")
    server.attach("default")
    assert server.leave("default:1") is True


def test_a_window_nobody_is_looking_at_is_kept(server):
    """No client on it: not a login that is typing, so not ours to end."""
    server.tmux("new-session", "-d", "-t", "default", "-s", "default-1")
    server.tmux("new-window", "-t", "default-1", BASH)
    assert server.leave("default-1:1") is True


def test_a_shell_outside_tmux_exits():
    r = subprocess.run(
        ["bash", "--norc", "--noprofile", "-i"],
        input=WebTerminal.LEAVE_COMMAND + "\necho still-here\n",
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert "still-here" not in r.stdout
