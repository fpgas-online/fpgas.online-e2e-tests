"""The direct-ssh journey reads the page's `ssh -4 -p` command and checks it against the page (#19).

Since fpgas.online-site #63 the board page prints `ssh -4 -p <port> pi@<site>`;
the old pattern read an empty command from it and the scheduled runs failed.
The ssh client itself is stubbed: what is under test is what the journey reads
off the page and what it hands the client.
"""

from types import SimpleNamespace

from e2e import journeys
from e2e.board import Board
from e2e.evidence import EvidenceLog
from tests.unit.test_sshbanner import PAGE_DASH4


class _Page:
    def __init__(self, text, blocks=()):
        self.text = text
        self.blocks = list(blocks)

    def inner_text(self, selector):
        assert selector == "body"
        return self.text

    def locator(self, selector):
        assert selector == "pre"
        return self

    def all_inner_texts(self):
        return self.blocks


def _run(monkeypatch, page_text, hostname="pi-sw2-p44", blocks=()):
    handed = []

    def fake_login(command, commands, known_hosts, timeout):
        handed.append(command)
        return SimpleNamespace(banner="example1\n", outputs={"hostname": hostname + "\n"})

    monkeypatch.setattr(journeys, "log_in_with_the_printed_command", fake_login)
    session = SimpleNamespace(board=Board(hostname, 44, "Arty"), page=_Page(page_text, blocks))
    log = EvidenceLog()
    journeys.direct_ssh_works(session, log, known_hosts=None)
    return log, handed


def test_the_dash_4_command_is_read_and_run(monkeypatch):
    log, handed = _run(monkeypatch, PAGE_DASH4)
    assert handed == ["ssh -4 -p 24422 pi@welland.fpgas.online"]
    assert log.failures == []


def test_a_command_that_disagrees_with_the_stated_port_is_a_failed_claim(monkeypatch):
    page = PAGE_DASH4.replace("ssh -4 -p 24422", "ssh -4 -p 24423")
    log, _ = _run(monkeypatch, page)
    assert [e.description for e in log.failures] == [
        "the printed command uses the port, user and host the page states"]


def test_the_port_check_reads_the_command_as_ssh_does(monkeypatch):
    page = PAGE_DASH4.replace("ssh -4 -p 24422 pi@", "ssh -4 -p24422  pi@")
    log, handed = _run(monkeypatch, page)
    assert handed == ["ssh -4 -p24422  pi@welland.fpgas.online"]
    assert log.failures == []


def test_the_command_is_read_from_its_block_not_with_the_copy_buttons_label(monkeypatch):
    """The board pages put a "copy" button after each command; the text then reads "...onlinecopy" (#34)."""
    rendered = (
        "Use your own ssh client. user: pi, host: welland.fpgas.online, port 24422, password: x\n"
        "ssh -p 24422 pi@welland.fpgas.onlinecopy scp -P 24422 * pi@welland.fpgas.online:Uploadscopy\n"
    )
    blocks = ["ssh -p 24422 pi@welland.fpgas.online", "scp -P 24422 * pi@welland.fpgas.online:Uploads"]
    log, handed = _run(monkeypatch, rendered, blocks=blocks)
    assert handed == ["ssh -p 24422 pi@welland.fpgas.online"]
    assert log.failures == []


# -- a terminal the Pi does not know (#122, proposal 4) --

UNKNOWN_SAID = (
    "tmux found!\r\nThis machine does not know the terminal 'xterm-kitty', so you are not in the shared tmux "
    "session.\r\nTo join it, log in with: TERM=xterm-256color ssh ...\r\n03:29:00 pi@pi7:~ $ "
)


def _unknown(monkeypatch, transcript=UNKNOWN_SAID, shown="tmux:[] bash:[yes] login:yes\n", raises=None):
    handed = []

    def fake_login(command, commands, known_hosts, timeout, term):
        handed.append((command, commands, term))
        if raises:
            raise raises
        return SimpleNamespace(
            banner="example1\n", transcript=transcript, first_lines=("tmux found!",),
            outputs={journeys.PLAIN_SHELL_CHECK: shown},
        )

    monkeypatch.setattr(journeys, "log_in_with_the_printed_command", fake_login)
    session = SimpleNamespace(board=Board("pi-sw2-p44", 44, "Arty"), page=_Page(PAGE_DASH4))
    log = EvidenceLog()
    try:
        journeys.unknown_terminal_gets_a_plain_shell(session, log, known_hosts=None)
    except AssertionError:  # a ground-truth claim that fails raises at once, after recording it
        pass
    return log, handed


def test_an_unknown_terminal_logs_in_says_why_and_gets_a_plain_bash(monkeypatch):
    log, handed = _unknown(monkeypatch)
    assert handed == [("ssh -4 -p 24422 pi@welland.fpgas.online", [journeys.PLAIN_SHELL_CHECK], "xterm-kitty")]
    assert log.failures == []


def test_without_setup_pi_s_line_the_claim_fails(monkeypatch):
    log, _ = _unknown(monkeypatch, transcript="tmux found!\r\n03:29:00 pi@pi7:~ $ ")
    assert [e.description for e in log.failures] == ["setup-pi says the board does not know the terminal 'xterm-kitty'"]


def test_a_login_that_met_tmux_is_not_a_plain_shell(monkeypatch):
    tmux = "tmux:[/tmp/tmux-1000/default,1,0] bash:[yes] login:\n"
    log, _ = _unknown(monkeypatch, transcript=UNKNOWN_SAID + "\x1b[?1049h", shown=tmux)
    assert [e.description for e in log.failures] == ["the login is a plain bash, outside the shared tmux session"]


def test_a_bash_that_is_no_login_shell_is_not_the_fallback(monkeypatch):
    log, _ = _unknown(monkeypatch, shown="tmux:[] bash:[yes] login:\n")
    assert [e.description for e in log.failures] == ["the login is a plain bash, outside the shared tmux session"]


def test_a_login_that_lands_in_someone_s_tmux_window_is_a_failed_plain_shell_claim(monkeypatch):
    from e2e.terminal import TerminalNotOwn

    log, _ = _unknown(monkeypatch, raises=TerminalNotOwn("over ssh, the login joined a window that is not its own"))
    assert [e.description for e in log.failures] == ["the login is a plain bash, outside the shared tmux session"]


def test_a_failed_login_is_one_failed_claim(monkeypatch):
    from e2e.sshclient import SshFailed

    log, _ = _unknown(monkeypatch, raises=SshFailed("no shell prompt"))
    assert [e.description for e in log.failures] == [
        "`ssh -4 -p 24422 pi@welland.fpgas.online` logs in with TERM=xterm-kitty"]


def test_the_unknown_terminal_login_is_asked_only_where_setup_pi_s_fallback_is_known():
    from e2e.sites import UNKNOWN_TERMINAL_FALLBACK_SITES

    assert UNKNOWN_TERMINAL_FALLBACK_SITES == {"welland"}


def test_at_a_site_whose_setup_pi_is_not_known_it_skips_before_opening_a_board():
    import pytest

    from tests.shared.test_direct_ssh import (
        test_a_terminal_the_board_does_not_know_gets_a_plain_shell_and_says_why as t,
    )

    def board_page(*_args, **_kwargs):
        raise AssertionError("a board was opened")

    with pytest.raises(pytest.skip.Exception, match="not asked: ps1's setup-pi version is not known to us"):
        t(SimpleNamespace(name="ps1"), board_page, EvidenceLog(), None)
