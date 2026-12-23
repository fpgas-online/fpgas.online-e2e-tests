"""Quoted page and terminal text carries no addresses into the public logs (#79)."""

import pytest

from e2e.quote import iframe_said, masked, quoted

# What WebSSH's iframe read in scheduled run 51205153506 at ps1, with a documentation address in place of the real one.
FORM_WITH_ERROR = (
    "Hostname\nPort\nUsername\nPassword\nPrivate Key\nPassphrase\nTotp (time-based one-time password)\n"
    "Connect Reset\nUnable to connect to 192.0.2.105:22"
)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Unable to connect to 192.0.2.105:22", "Unable to connect to <address>"),
        ("from 10.21.0.5 port 50022", "from <address> port 50022"),
        ("ssh -p 22 pi@2001:db8:0:1::43", "ssh -p 22 pi@<address>"),
        ("[2001:db8::1]:2222 refused", "<address> refused"),
        ("fd00::5 and ::1 and fe80::1%eth0", "<address> and <address> and <address>"),
        ("2a01:4f8:1:2:3:4:5:6", "<address>"),
        ("ether dc:a6:32:01:02:03 brd", "ether <address> brd"),
        ("DC-A6-32-01-02-03", "<address>"),
    ],
)
def test_every_kind_of_address_is_masked(text, expected):
    assert masked(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "tmux's bar reads '[default-60:h*   pi-sw2-p43 12:22am'",
        "the Pi's clock read 12:13:14 at 2026-12-23",
        "acorn-sycamore 0x0058cc8664b04854 on Pi 5 2 GB a01e40441f959c20",
        "version 1.2.3 and 10.5 seconds",
        "pi@pi-sw2-p43:~ $",
        "Authentication failed.",
    ],
)
def test_text_with_no_address_is_left_as_it_is(text):
    assert masked(text) == text


def test_quoted_is_the_masked_texts_repr():
    assert quoted("it's 10.0.0.1") == repr("it's <address>")


def test_the_iframe_quote_keeps_only_the_error_without_the_form_or_the_address():
    assert iframe_said(FORM_WITH_ERROR) == "'Unable to connect to <address>'"
    assert iframe_said("Hostname\nPort\nAuthentication failed.\n") == "'Authentication failed.'"
    assert iframe_said("Hostname\nPort\nUsername\nConnect Reset") == "'' (the connection form, no error on it)"
    assert iframe_said("") == "''"
    assert len(iframe_said("x" * 500)) == 202  # cut to 200 characters, then quoted


def test_a_pci_address_and_lspci_output_are_not_taken_for_addresses():
    line = "0001:01:00.0 Memory controller: Xilinx Corporation Device 7022 (Subsystem: 10ee:0007)"
    assert masked(line) == line


def test_a_failure_message_from_the_terminal_carries_no_address():
    """The path of scheduled run 51205153506: the iframe's text, quoted by the terminal's own message."""
    from e2e.terminal import WebTerminal

    class Body:
        def inner_text(self, timeout):
            return FORM_WITH_ERROR

    class Frame:
        def locator(self, selector):
            return Body()

    class Page:
        def frame_locator(self, selector):
            return Frame()

    from e2e.screen import TextScreen

    terminal = WebTerminal.__new__(WebTerminal)
    terminal.page, terminal.frame_selector = Page(), "iframe"
    said = terminal._shows(TextScreen([], (0, 0)))
    assert said == "nothing; the iframe reads 'Unable to connect to <address>'"
    assert "192.0.2" not in said and "Hostname" not in said
