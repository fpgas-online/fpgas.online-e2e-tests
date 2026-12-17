"""The mirror shows what a terminal fed tmux's bytes shows: checked against tmux's own idea of its pane.

A private tmux server (its socket under tmp_path) runs a shell; a client
attaches through a pty, and every byte tmux sends that client is fed to a
ScreenMirror of the same size. After each step the mirror's rows above the
status line must equal `tmux capture-pane`, and its cursor tmux's cursor. The
steps are the ones that went wrong in pyte 0.8.2: a long output, `clear`
(tmux scrolls the region with SU, which pyte ignored), and a resize.

The two are compared once, when tmux has done the step: its pane shows the
step's marker and holds still, and the client's bytes have stopped. Never by
polling until they match: tmux redraws the whole client some seconds later,
which would make a wrong mirror right again.
Skipped where tmux is not installed.
"""

import os
import shutil
import subprocess
import time

import pexpect
import pytest

from e2e.screen import ScreenMirror

pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is not installed")

ROWS, COLS = 24, 80


class Attached:
    def __init__(self, tmp_path):
        self.sock = str(tmp_path / "tmux.sock")
        conf = tmp_path / "tmux.conf"
        conf.write_text("")
        self.base = ["tmux", "-S", self.sock, "-f", str(conf)]
        env = {**os.environ, "TERM": "xterm-256color", "PS1": "$ "}
        self.tmux("new-session", "-d", "-s", "t", "-x", str(COLS), "-y", str(ROWS), "bash --norc --noprofile")
        self.client = pexpect.spawn(
            self.base[0], [*self.base[1:], "attach", "-t", "t"], dimensions=(ROWS, COLS), env=env
        )
        self.mirror = ScreenMirror(cols=COLS, rows=ROWS)

    def tmux(self, *args):
        return subprocess.run([*self.base, *args], capture_output=True, text=True, check=True).stdout

    def pump(self, quiet=0.5):
        """Feed the mirror every byte the client has, until none comes for `quiet` seconds."""
        while True:
            try:
                self.mirror.received(self.client.read_nonblocking(size=65536, timeout=quiet))
            except pexpect.TIMEOUT:
                return

    def tmux_view(self):
        rows = [line.rstrip() for line in self.tmux("capture-pane", "-p", "-t", "t").split("\n")]
        x, y = self.tmux("display", "-p", "-t", "t", "#{cursor_x} #{cursor_y}").split()
        return rows[: self.rows - 1], (int(x), int(y))

    def mirror_view(self):
        screen = self.mirror.text()
        return [row.rstrip() for row in screen.rows[:-1]], screen.cursor

    rows = ROWS

    def agree(self, marker, timeout=5.0):
        """Once tmux's pane shows `marker` and holds still, the mirror shows the same pane."""
        deadline = time.monotonic() + timeout
        before = None
        while True:
            now = self.tmux_view()
            if now == before and any(marker in row for row in now[0]):
                break
            assert time.monotonic() < deadline, f"tmux's pane never showed {marker!r}: {now}"
            before = now
            time.sleep(0.2)
        self.pump()
        assert self.mirror_view() == self.tmux_view()

    def type(self, command, marker):
        """Run `command` in the pane, then print `marker`, which the pane then shows."""
        self.tmux("send-keys", "-t", "t", f"{command}; echo {marker}", "Enter")

    def close(self):
        self.client.close(force=True)
        subprocess.run([*self.base, "kill-server"], capture_output=True, check=False)


@pytest.fixture
def attached(tmp_path):
    a = Attached(tmp_path)
    yield a
    a.close()


def test_the_mirror_shows_the_pane_after_a_long_output_and_clear(attached):
    attached.agree("$")
    attached.type("seq 1 200", "counted")
    attached.agree("counted")
    attached.type("clear", "cleared")
    attached.agree("cleared")
    assert attached.mirror.text().status_line


def test_the_mirror_shows_the_pane_after_a_resize(attached):
    attached.type("seq 1 50", "counted")
    attached.agree("counted")
    attached.client.setwinsize(32, 119)  # what the board page asks for, as WebSSH's {"resize": [119, 32]}
    attached.mirror.sent('{"resize": [119, 32]}')
    attached.rows = 32
    attached.agree("counted")
    attached.type("seq 1 5", "again")
    attached.agree("again")
