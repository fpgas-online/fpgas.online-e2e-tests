"""Do the ssh instructions printed on the board page actually work?

The page prints `ssh -p 23722 pi@welland.fpgas.online` and says the password
is in the login banner. A person copies that command into a terminal, answers
the first-connection question, reads the banner, types the password and gets
a shell. So does this test, with the real ssh client. The ground truth is a
shell on the Pi that agrees with the page about which board it is.
"""

import pytest

from e2e import ipv6, journeys
from e2e.sites import UNKNOWN_TERMINAL_FALLBACK_SITES
from tests.busy import on_an_idle_board


@pytest.mark.live
def test_ssh_instructions_on_the_page_let_you_log_in(board_page, evidence, known_hosts):
    # The ssh login lands in the shared tmux session; a visitor's text on the
    # line means nothing was sent, and the next idle board of its kind is tried.
    on_an_idle_board(board_page, evidence, lambda session: journeys.direct_ssh_works(session, evidence, known_hosts))


@pytest.mark.live
def test_the_same_command_logs_in_over_ipv6(site, board_page, evidence, known_hosts):
    """The page names the site, so ssh takes IPv6 wherever a visitor's network has it."""
    if reason := ipv6.why_not(site):  # before a board is opened: nothing of a visitor's is touched only to skip
        pytest.skip(f"ssh over IPv6 was not tried: {reason}")
    on_an_idle_board(
        board_page, evidence, lambda session: journeys.direct_ssh_works_over_ipv6(session, evidence, known_hosts)
    )


@pytest.mark.live
def test_a_terminal_the_board_does_not_know_gets_a_plain_shell_and_says_why(site, board_page, evidence, known_hosts):
    """kitty's TERM, which the Pi has no description of: setup-pi says so and gives a bash outside tmux (#122)."""
    # Before any board is chosen or opened. The browser fixtures board_page needs (the session's browser, which
    # loads the site's index page once a session) are set up first; they read no board.
    if site.name not in UNKNOWN_TERMINAL_FALLBACK_SITES:
        pytest.skip(
            f"not asked: {site.name}'s setup-pi version is not known to us, and setup-pi's fallback for an unknown "
            "terminal arrived in e95413d (e2e.sites.UNKNOWN_TERMINAL_FALLBACK_SITES)"
        )
    on_an_idle_board(
        board_page,
        evidence,
        lambda session: journeys.unknown_terminal_gets_a_plain_shell(session, evidence, known_hosts),
    )
