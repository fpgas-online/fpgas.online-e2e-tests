import re

import pytest

from e2e import sshclient
from e2e.sshclient import banner_from, printed_command_argv

# What OpenSSH prints, first connection to ps1 pi7, up to the password prompt.
FIRST_CONNECTION = (
    "The authenticity of host '[ps1.fpgas.online]:10722 ([203.0.113.7]:10722)' can't be established.\r\n"
    "ED25519 key fingerprint is SHA256:abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG.\r\n"
    "This key is not known by any other names.\r\n"
    "Are you sure you want to continue connecting (yes/no/[fingerprint])? yes\r\n"
    "Warning: Permanently added '[ps1.fpgas.online]:10722' (ED25519) to the list of known hosts.\r\n"
    "ship7ohT\r\n"
    "pi@ps1.fpgas.online's password:"
)


def test_the_page_command_is_run_as_printed():
    assert printed_command_argv("ssh -p 10722 pi@ps1.fpgas.online") == ["ssh", "-p", "10722", "pi@ps1.fpgas.online"]


def test_the_page_command_with_dash_4_is_run_as_printed():
    assert printed_command_argv("ssh -4 -p 24422 pi@welland.fpgas.online") == [
        "ssh", "-4", "-p", "24422", "pi@welland.fpgas.online"]


@pytest.mark.parametrize("bad", ["scp -P 10722 * pi@ps1.fpgas.online:Uploads", "scp -4 -P 24422 * pi@h:Uploads",
                                 "ssh -o ProxyCommand=x -p 1 pi@h", "ssh -4 pi@host",
                                 "ssh -p 1 -oProxyCommand=x@h", "ssh -p 1 -Jx@h", "ssh pi@host", "rm -rf /", ""])
def test_anything_but_the_printed_ssh_command_is_refused(bad):
    with pytest.raises(ValueError):
        printed_command_argv(bad)


def test_the_banner_is_what_the_server_said_and_nothing_the_client_added():
    assert banner_from(FIRST_CONNECTION) == "ship7ohT"


def test_the_banner_survives_a_known_host_with_no_question():
    assert banner_from("ship7ohT\r\npi@ps1.fpgas.online's password:") == "ship7ohT"


def test_an_empty_banner_is_empty():
    assert banner_from("pi@ps1.fpgas.online's password:") == ""


def _bar(text):
    """tmux's status line as tmux draws it on the login's pty: the last row, painted, the cursor kept."""
    rows, cols = sshclient.PTY_SIZE
    return f"\x1b7\x1b[{rows};1H\x1b[30;42m{text.ljust(cols)}\x1b[0m\x1b8"


BAR = _bar("[default-10:h- 1:bash*                       pi7 03:29AM")
BAR_AFTER = _bar("[default-10:h*                              pi7 03:29AM")
# setup-pi's login shows its join hint in the bar's place first (onpi/tmux/zprofile): the window is its own (#74).
HINT = _bar("Shared session: everybody on this board sees this window. Leave: Ctrl-b d.").replace("30;42", "30;43")


def test_an_empty_prompt_line_after_login_is_free():
    from e2e.sshclient import refuse_if_line_busy, screen_of

    refuse_if_line_busy(screen_of("Last login: Sat Sep 12 from 192.0.2.1\r\n06:25:33 pi@pi2:~/Demos $ " + BAR))


def test_a_half_typed_command_after_login_is_refused_before_anything_is_sent():
    from e2e.sshclient import refuse_if_line_busy, screen_of
    from e2e.terminal import TerminalBusy

    with pytest.raises(TerminalBusy, match="sudo apt install pipx"):
        refuse_if_line_busy(screen_of("06:25:33 pi@pi2:~/Demos $ sudo apt install pipx"))


class _FakeChild:
    """A pexpect child that is a shell behind ssh: `login_screen` is what the login paints after the password.

    on_leave: what the board sends after the guarded exit's echo; alive=False: the connection ends on it.
    """

    def __init__(self, login_screen, on_leave="", alive=True):
        self.login_screen = login_screen
        self.on_leave, self.alive = on_leave, alive
        self.sent = []
        self.pending = []
        self.before = "ship7ohT\r\npi@ps1.fpgas.online's "
        self.after = "password:"

    def expect(self, patterns, **_kwargs):
        return 1  # the password prompt

    def sendline(self, line):
        self.sent.append(line)
        if line == "ship7ohT":
            self.pending.append(self.login_screen)
        elif line == "hostname":
            self.pending.append("hostname\r\npi7\r\n03:30:00 pi@pi7:~ $ ")
        elif line == sshclient.WebTerminal.LEAVE_COMMAND:
            self.pending.append(line + "\r\n" + self.on_leave)

    def isalive(self):
        return self.alive or sshclient.WebTerminal.LEAVE_COMMAND not in self.sent

    def read_nonblocking(self, size=4096, timeout=0.5):
        if self.pending:
            return self.pending.pop(0)
        if not self.isalive():
            raise sshclient.pexpect.EOF("the connection closed")
        raise sshclient.pexpect.TIMEOUT("nothing more")

    def close(self, force=False):
        pass


def _login(monkeypatch, tmp_path, login_screen, **child_args):
    child = _FakeChild(login_screen, **child_args)
    monkeypatch.setattr(sshclient.pexpect, "spawn", lambda *args, **kwargs: child)
    result = sshclient.log_in_with_the_printed_command(
        "ssh -p 10722 pi@ps1.fpgas.online", ["hostname"], tmp_path / "known_hosts", timeout=5
    )
    return child, result


def test_login_sends_the_command_and_closes_its_window(monkeypatch, tmp_path, capsys):
    screen = "Last login: Sat\r\n" + HINT + "03:29:00 pi@pi7:~ $ " + BAR
    child, result = _login(monkeypatch, tmp_path, screen, on_leave=BAR_AFTER)
    said = capsys.readouterr().out
    assert "[e2e] the ssh login is in its own window: setup-pi's join hint came on tmux's status row\n" in said
    assert "[default" not in said.split("own window")[1].split("\n")[0]
    assert child.sent == ["ship7ohT", "hostname", sshclient.WebTerminal.LEAVE_COMMAND]
    assert result.outputs["hostname"] == "pi7"
    assert result.left.closed and result.left.said.startswith("closed window 1")


def test_a_login_without_tmux_ends_with_the_connection(monkeypatch, tmp_path, capsys):
    child, result = _login(monkeypatch, tmp_path, "03:29:00 pi@pi7:~ $ ", alive=False)
    assert "[e2e] the ssh login is in its own shell: tmux never started on this connection\n" in capsys.readouterr().out
    assert result.left[:2] == (True, "exited its shell (no tmux); the connection closed")


def test_a_login_that_is_not_its_own_tmux_window_fails_and_says_it_was_kept(monkeypatch, tmp_path):
    """The marker on a line of its own, not inside the echoed command, means the guard kept the shell."""
    from e2e.terminal import WindowLeftBehind

    with pytest.raises(WindowLeftBehind, match="kept window 1"):
        _login(
            monkeypatch, tmp_path, HINT + "03:29:00 pi@pi7:~ $ " + BAR,
            on_leave="e2e-kept-its-shell\r\n03:31:00 pi@pi7:~ $ ",
        )


def test_a_login_whose_window_is_still_listed_fails(monkeypatch, tmp_path):
    """Typed and hoped is not closed: the bar still lists the window, so the test fails, saying so."""
    from e2e.terminal import WindowLeftBehind

    with pytest.raises(WindowLeftBehind, match="window 1 is still there"):
        _login(monkeypatch, tmp_path, HINT + "03:29:00 pi@pi7:~ $ " + BAR)


def test_login_checks_the_line_before_its_first_sendline(monkeypatch, tmp_path):
    """Delete the refuse_if_line_busy call in log_in_with_the_printed_command and this fails."""
    from e2e.terminal import TerminalBusy

    child = _FakeChild("Last login: Sat\r\n03:29:00 pi@pi7:~ $ sudo apt install pipx")
    monkeypatch.setattr(sshclient.pexpect, "spawn", lambda *args, **kwargs: child)

    with pytest.raises(TerminalBusy, match="a visitor is using the terminal: 'sudo apt install pipx'"):
        sshclient.log_in_with_the_printed_command(
            "ssh -p 10722 pi@ps1.fpgas.online", ["hostname"], tmp_path / "known_hosts", timeout=5
        )

    assert child.sent == ["ship7ohT"]  # only the password; the command never reached the shared shell


def test_a_login_that_reaches_no_prompt_at_all_is_still_an_ssh_failure_not_a_busy_skip(monkeypatch, tmp_path):
    from e2e.terminal import TerminalBusy

    child = _FakeChild("Permission denied, please try again.\r\n")
    monkeypatch.setattr(sshclient.pexpect, "spawn", lambda *args, **kwargs: child)

    with pytest.raises(sshclient.SshFailed) as caught:
        sshclient.log_in_with_the_printed_command(
            "ssh -p 10722 pi@ps1.fpgas.online", ["hostname"], tmp_path / "known_hosts", timeout=2
        )

    assert not isinstance(caught.value, TerminalBusy)
    assert child.sent == ["ship7ohT"]


@pytest.mark.parametrize("under", ["Connection to pi7 closed.", "bash: /usr/bin/ls: Stale file handle"])
def test_a_login_that_lands_on_a_fault_under_the_prompt_fails_and_sends_nothing(monkeypatch, tmp_path, under):
    from e2e.terminal import TerminalBusy, TerminalLost

    child = _FakeChild(f"03:29:00 pi@pi7:~ $ \r\n{under}\r\n")
    monkeypatch.setattr(sshclient.pexpect, "spawn", lambda *args, **kwargs: child)

    with pytest.raises(TerminalLost, match=under.split(":")[-1].strip()) as caught:
        sshclient.log_in_with_the_printed_command(
            "ssh -p 10722 pi@ps1.fpgas.online", ["hostname"], tmp_path / "known_hosts", timeout=5
        )

    assert not isinstance(caught.value, TerminalBusy)
    assert child.sent == ["ship7ohT"]


# -- the prompt the client waits for ------------------------------------------------------------------------------


BANNER_WITH_A_PASSWORD_LINE = (
    "This board is public: the login is the same for everyone.\r\n"
    "user: pi\r\n"
    "password: ship7ohT\r\n"
    "pi@welland.fpgas.online's password: "
)


def test_the_prompt_waited_for_is_ssh_s_own_not_a_banner_line_that_says_password():
    import re

    match = re.search(sshclient._SSH_PASSWORD_PROMPT, BANNER_WITH_A_PASSWORD_LINE)
    assert match is not None
    # it stops at the real prompt, so everything the server said is in front of it
    assert BANNER_WITH_A_PASSWORD_LINE[: match.start()].endswith("password: ship7ohT\r\n")
    assert re.search(sshclient._SSH_PASSWORD_PROMPT, "user: pi\r\npassword: ship7ohT\r\n") is None


def test_a_banner_with_a_password_line_gives_that_password():
    from e2e.sshbanner import password_from_banner

    banner = banner_from(BANNER_WITH_A_PASSWORD_LINE)
    assert "pi@welland" not in banner
    assert password_from_banner(banner) == "ship7ohT"


def test_the_login_waits_with_ssh_s_own_prompt(monkeypatch, tmp_path):
    seen = []

    class Child:
        before, after = "", ""

        def expect(self, patterns, **_kwargs):
            seen.append(list(patterns))
            return len(patterns) - 1  # TIMEOUT: nothing printed

        def close(self, force=False):
            pass

    monkeypatch.setattr(sshclient.pexpect, "spawn", lambda *args, **kwargs: Child())
    COMMAND = "ssh -p 23722 pi@welland.fpgas.online"
    with pytest.raises(sshclient.SshUnreachable):
        sshclient.log_in_with_the_printed_command(COMMAND, [], tmp_path / "kh", timeout=1)
    assert sshclient._SSH_PASSWORD_PROMPT in seen[0]
    assert sshclient._PASSWORD_PROMPT not in seen[0]


def test_after_the_host_key_question_the_login_also_waits_with_ssh_s_own_prompt(monkeypatch, tmp_path):
    # The suite's known_hosts is fresh on every run, so this is the path a real run always takes.
    seen = []

    class Child:
        before, after = "The authenticity of host ... (yes/no/[fingerprint])?", ""

        def expect(self, patterns, **_kwargs):
            seen.append(list(patterns))
            return 0 if len(seen) == 1 else len(patterns) - 1  # the question, then TIMEOUT

        def sendline(self, line):
            pass

        def close(self, force=False):
            pass

    monkeypatch.setattr(sshclient.pexpect, "spawn", lambda *args, **kwargs: Child())
    with pytest.raises(sshclient.SshFailed):
        sshclient.log_in_with_the_printed_command(
            "ssh -p 23722 pi@welland.fpgas.online", [], tmp_path / "kh", timeout=1
        )
    assert sshclient._SSH_PASSWORD_PROMPT in seen[1]
    assert sshclient._PASSWORD_PROMPT not in seen[1]


class _TranscriptChild(_FakeChild):
    """Plays back what ssh printed, and finds in it what the caller waits for, as pexpect does."""

    def __init__(self, transcript):
        super().__init__("")
        self.rest = transcript

    def expect(self, patterns, **_kwargs):
        found = [(m.start(), i, m) for i, p in enumerate(patterns) if isinstance(p, str)
                 if (m := re.search(p, self.rest))]
        assert found, f"nothing the caller waits for is in {self.rest!r}"
        _start, which, match = min(found, key=lambda f: f[:2])
        self.before, self.after, self.rest = self.rest[:match.start()], match.group(), self.rest[match.end():]
        return which


def _log_in_to(monkeypatch, tmp_path, transcript):
    child = _TranscriptChild(transcript)
    monkeypatch.setattr(sshclient.pexpect, "spawn", lambda *args, **kwargs: child)
    with pytest.raises(sshclient.SshNoBannerPassword) as caught:
        sshclient.log_in_with_the_printed_command("ssh -p 10722 pi@ps1.fpgas.online", [], tmp_path / "known_hosts")
    return child, str(caught.value)


@pytest.mark.parametrize("prompt", ["pi@ps1.fpgas.online's password:", "(pi@ps1.fpgas.online) Password:"])
def test_a_server_without_a_banner_is_told_nothing_but_yes(monkeypatch, tmp_path, prompt):
    without_banner = FIRST_CONNECTION.replace("ship7ohT\r\n", "").replace("pi@ps1.fpgas.online's password:", prompt)

    child, said = _log_in_to(monkeypatch, tmp_path, without_banner + " ")

    assert child.sent == ["yes"]
    assert said.endswith("it read ''")


def test_the_prompt_of_a_keyboard_interactive_login_is_not_part_of_the_banner():
    assert banner_from("ship7ohT\r\n(pi@ps1.fpgas.online) Password:") == "ship7ohT"


# -- a window the login did not make (#74): the ssh login sends nothing into it --

PS1_BAR = _bar("[default-10:bash*" + " " * 52 + "pi3 06:50pm")


@pytest.mark.parametrize("typed", ["", "make"])
def test_a_login_that_joined_a_window_sends_nothing_after_the_password(monkeypatch, tmp_path, typed):
    from e2e.terminal import TerminalNotOwn, WindowLeftBehind

    child = _FakeChild("\x1b[?1049h03:29:00 pi@pi3:~ $ " + typed + PS1_BAR)
    monkeypatch.setattr(sshclient.pexpect, "spawn", lambda *args, **kwargs: child)
    with pytest.raises(TerminalNotOwn, match="the login joined a window that is not its own") as raised:
        sshclient.log_in_with_the_printed_command(
            "ssh -p 10722 pi@ps1.fpgas.online", ["hostname"], tmp_path / "known_hosts", timeout=5
        )
    assert not isinstance(raised.value, WindowLeftBehind)
    assert child.sent == ["ship7ohT"]  # the password, to ssh; nothing to the shell


def test_leave_shell_sends_nothing_into_a_joined_window():
    child = _FakeChild("")
    left = sshclient.leave_shell(child, "\x1b[?1049h03:29:00 pi@pi3:~ $ " + PS1_BAR, timeout=0.1, bar_wait=0.1)
    assert left.closed and left.said.startswith("has no window of its own to close: the login joined")
    assert child.sent == []


# -- a visitor's terminal type (#122): the login meets the shared session, logs what the Pi printed first --


def test_the_login_sends_a_visitor_s_terminal_type(monkeypatch, tmp_path):
    """Without TERM setup-pi gives a plain bash, so the test never met the shared session (#122)."""
    seen = {}
    child = _FakeChild(HINT + "03:29:00 pi@pi7:~ $ " + BAR, on_leave=BAR_AFTER)

    def spawn(*args, **kwargs):
        seen.update(kwargs)
        return child

    monkeypatch.delenv("TERM", raising=False)
    monkeypatch.setattr(sshclient.pexpect, "spawn", spawn)
    sshclient.log_in_with_the_printed_command(
        "ssh -p 10722 pi@ps1.fpgas.online", ["hostname"], tmp_path / "known_hosts", timeout=5
    )
    assert seen["env"]["TERM"] == sshclient.VISITOR_TERM == "xterm-256color"
    assert "PATH" in seen["env"]  # the rest of the environment is kept


def test_the_login_refuses_a_window_that_is_not_its_own_with_the_visitor_terminal_too(monkeypatch, tmp_path):
    """The refusal of #74 under the new terminal type: tmux started, no join hint, so nothing is typed."""
    from e2e.terminal import TerminalNotOwn

    child = _FakeChild("tmux found!\r\n\x1b[?1049h03:29:00 pi@pi3:~ $ " + PS1_BAR)
    monkeypatch.setattr(sshclient.pexpect, "spawn", lambda *args, **kwargs: child)
    with pytest.raises(TerminalNotOwn, match="the login joined a window that is not its own"):
        sshclient.log_in_with_the_printed_command(
            "ssh -p 10722 pi@ps1.fpgas.online", ["hostname"], tmp_path / "known_hosts", timeout=5
        )
    assert child.sent == ["ship7ohT"]  # the password only: no command, no exit, no resize request


def test_first_lines_stop_where_tmux_takes_the_screen_and_leave_out_last_login():
    text = "Last login: Sat Dec 26 from 192.0.2.9\r\ntmux found!\r\n\x1b[?1049h\x1b[Hwindow text\r\n"
    assert sshclient.first_lines(text) == ("tmux found!",)


def test_first_lines_keep_setup_pi_s_message_on_a_terminal_the_pi_does_not_know():
    text = (
        "tmux found!\r\n"
        "This machine does not know the terminal 'xterm-kitty', so you are not in the shared tmux session.\r\n"
        "To join it, log in with: TERM=xterm-256color ssh ...\r\n"
        "03:29:00 pi@pi7:~ $ "
    )
    assert sshclient.first_lines(text) == (
        "tmux found!",
        "This machine does not know the terminal 'xterm-kitty', so you are not in the shared tmux session.",
        "To join it, log in with: TERM=xterm-256color ssh ...",
        "03:29:00 pi@pi7:~ $",
    )


def test_first_lines_are_bounded():
    text = "".join(f"line {n} " + "x" * 300 + "\r\n" for n in range(30))
    lines = sshclient.first_lines(text)
    assert len(lines) == sshclient.FIRST_LINES
    assert all(len(line) == sshclient.FIRST_LINE_CHARS for line in lines)


def test_the_login_logs_what_the_pi_printed_first(monkeypatch, tmp_path, capsys):
    screen = "tmux found!\r\n\x1b[?1049h" + HINT + "03:29:00 pi@pi7:~ $ " + BAR
    _child, result = _login(monkeypatch, tmp_path, screen, on_leave=BAR_AFTER)
    assert "[e2e] the Pi printed first: 'tmux found!'\n" in capsys.readouterr().out
    assert result.first_lines == ("tmux found!",)


class _VersionChild(_FakeChild):
    def sendline(self, line):
        if line == sshclient.SETUP_PI_VERSION:
            self.sent.append(line)
            self.pending.append(line + "\r\n1.2.3+45\r\n03:30:01 pi@pi7:~ $ ")
            return
        super().sendline(line)


def test_the_setup_pi_version_is_read_in_the_same_login(monkeypatch, tmp_path):
    child = _VersionChild(HINT + "03:29:00 pi@pi7:~ $ " + BAR, on_leave=BAR_AFTER)
    monkeypatch.setattr(sshclient.pexpect, "spawn", lambda *args, **kwargs: child)
    result = sshclient.log_in_with_the_printed_command(
        "ssh -p 10722 pi@ps1.fpgas.online",
        ["hostname", sshclient.SETUP_PI_VERSION],
        tmp_path / "known_hosts",
        timeout=5,
    )
    assert result.outputs[sshclient.SETUP_PI_VERSION] == "1.2.3+45"
    assert child.sent == ["ship7ohT", "hostname", sshclient.SETUP_PI_VERSION, sshclient.WebTerminal.LEAVE_COMMAND]
    assert result.left.closed


def test_the_version_command_is_dpkg_s_for_the_setup_pi_package():
    assert sshclient.SETUP_PI_VERSION == "dpkg-query -W -f='${Version}\\n' fpgas-online-setup-pi"


def test_the_board_journey_asks_for_the_setup_pi_version_and_logs_it(monkeypatch, tmp_path, capsys):
    from types import SimpleNamespace

    from e2e import journeys

    asked = []

    def login(command, commands, known_hosts, timeout=30.0):
        asked.extend(commands)
        return sshclient.SshLogin(
            command=command, banner="b", password="p", transcript="",
            outputs={"hostname": "pi7", sshclient.SETUP_PI_VERSION: "1.2.3+45"},
        )

    facts = []
    evidence = SimpleNamespace(ground_truth=lambda what, ok, **kw: facts.append((what, ok)))
    monkeypatch.setattr(journeys, "log_in_with_the_printed_command", login)
    session = SimpleNamespace(board=SimpleNamespace(hostname="pi7"))
    journeys._logs_in_to_the_board("ssh -p 10722 pi@ps1.fpgas.online", session, evidence, tmp_path / "kh", 5)
    assert asked == ["hostname", sshclient.SETUP_PI_VERSION]
    assert "[e2e] setup-pi on the board: '1.2.3+45'\n" in capsys.readouterr().out
    assert all(ok for _what, ok in facts)


@pytest.mark.parametrize(
    "line",
    [
        "Last login: Sat Dec 26 09:00:01 2026 from 192.0.2.9",
        "  Last login: Sat Dec 26",
        "STY='' SSH_CONNECTION='198.51.100.7 51234 192.0.2.44 22' TERM=''",
        "connected from 2001:db8:0:1:2:3:4:5",
        "connected from 2001:db8::7",
    ],
)
def test_first_lines_leave_out_any_line_that_names_an_address(line):
    assert sshclient.first_lines("tmux found!\r\n" + line + "\r\n03:29:00 pi@pi7:~ $ ") == (
        "tmux found!",
        "03:29:00 pi@pi7:~ $",
    )


class _RepaintChild(_FakeChild):
    """tmux repaints its bar (row 40, by cursor position) right after the answer, as on a Pi (#54)."""

    def sendline(self, line):
        if line == "hostname":
            self.sent.append(line)
            # tmux's clock repaint lands between the answer and its line end: the cursor to the bar's row, the bar,
            # and the cursor back after the answer, by position (as tmux moves it, without saving it).
            rows, cols = sshclient.PTY_SIZE
            text = "[default-10:h- 1:bash*".ljust(cols - 11) + "pi7 03:30AM"
            # "pi7" is on the login's third row (after the password prompt's row and the echo's).
            bar = f"\x1b[{rows};1H\x1b[30;42m{text}\x1b[0m\x1b[3;4H"
            self.pending.append("hostname\r\npi7" + bar + "\r\n03:30:00 pi@pi7:~ $ ")
            return
        super().sendline(line)


def test_a_bar_tmux_repaints_after_the_answer_is_not_glued_to_it(monkeypatch, tmp_path):
    child = _RepaintChild(HINT + "03:29:00 pi@pi7:~ $ " + BAR, on_leave=BAR_AFTER)
    monkeypatch.setattr(sshclient.pexpect, "spawn", lambda *args, **kwargs: child)
    result = sshclient.log_in_with_the_printed_command(
        "ssh -p 10722 pi@ps1.fpgas.online", ["hostname"], tmp_path / "known_hosts", timeout=5
    )
    assert result.outputs["hostname"] == "pi7"


# -- a terminal the Pi does not know (#122, proposal 4) --


def test_the_login_sends_the_terminal_type_it_is_given(monkeypatch, tmp_path):
    seen = {}
    # a plain bash, as setup-pi gives such a terminal: the guarded exit ends it, and the connection with it
    child = _FakeChild("03:29:00 pi@pi7:~ $ ", alive=False)

    def spawn(*args, **kwargs):
        seen.update(kwargs)
        return child

    monkeypatch.setattr(sshclient.pexpect, "spawn", spawn)
    login = sshclient.log_in_with_the_printed_command(
        "ssh -p 10722 pi@ps1.fpgas.online", [], tmp_path / "known_hosts", timeout=5, term=sshclient.UNKNOWN_TERM
    )
    assert login.left.closed
    assert seen["env"]["TERM"] == sshclient.UNKNOWN_TERM == "xterm-kitty"


def test_setup_pi_s_line_for_an_unknown_terminal_is_read_as_words():
    said = (
        "tmux 3.3a\r\ntmux found!\r\n"
        "This machine does not know the terminal 'xterm-kitty', so you are not\r\n in the shared tmux session.\r\n"
    )
    assert sshclient.said_unknown_terminal(said, "xterm-kitty")
    assert not sshclient.said_unknown_terminal(said, "foot")  # it must name the terminal the login sent
    assert not sshclient.said_unknown_terminal("tmux found!\r\n03:29:00 pi@pi7:~ $ ", "xterm-kitty")


def test_the_unknown_terminal_line_is_setup_pi_s_own():
    """fpgas.online-setup-pi onpi/tmux/zprofile, with $TERM in place: copied, not reworded."""
    assert sshclient.UNKNOWN_TERMINAL_SAID.format(term="$TERM") == (
        "This machine does not know the terminal '$TERM', so you are not in the shared tmux session."
    )
