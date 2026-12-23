"""Quoted page and terminal text carries no addresses into the public logs (#79).

Every address here is from the documentation ranges (192.0.2.0/24, 198.51.100.0/24, 2001:db8::/32) or a
locally administered example MAC (02:00:00:...); test_no_file_carries_an_address_outside_them checks that.
"""

import re
from pathlib import Path

import pytest

from e2e.quote import iframe_said, masked, quoted

ROOT = Path(__file__).resolve().parents[2]

# WebSSH's iframe when the terminal cannot reach the board: its form, then its error.
FORM_WITH_ERROR = (
    "Hostname\nPort\nUsername\nPassword\nPrivate Key\nPassphrase\nTotp (time-based one-time password)\n"
    "Connect Reset\nUnable to connect to 192.0.2.105:22"
)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Unable to connect to 192.0.2.105:22", "Unable to connect to <address>"),
        ("Unable to connect to 192.0.2.105.", "Unable to connect to <address>."),
        ("Connected to 198.51.100.7...", "Connected to <address>..."),
        ("from 198.51.100.5 port 50022", "from <address> port 50022"),
        ("inet 192.0.2.9/24 brd", "inet <address> brd"),
        ("ssh -p 22 pi@2001:db8:0:1::43", "ssh -p 22 pi@<address>"),
        ("[2001:db8::1]:2222 refused", "<address> refused"),
        ("2001:db8::5 and ::1 and fe80::1%eth0", "<address> and <address> and <address>"),
        ("2001:DB8:1:2:3:4:5:6", "<address>"),
        ("Unable to connect to 2001:db8:1:2:3:4:5:6:22", "Unable to connect to <address>"),
        ("inet6 addr:2001:db8::1/64", "inet6 addr:<address>/64"),
        ("pi@2001:db8::5:~ $", "pi@<address>:~ $"),
        ("connect to 2001:db8::5: refused", "connect to <address>: refused"),
        ("::ffff:192.0.2.5 mapped", "<address> mapped"),
        ("64:ff9b::198.51.100.1", "<address>"),
        ("ether 02:00:00:01:02:03 brd", "ether <address> brd"),
        ("02-00-00-01-02-03", "<address>"),
        ("Cisco 0200.0001.0203 seen", "Cisco <address> seen"),
        ("\x1b[32m2001:db8::5\x1b[0m", "\x1b[32m<address>\x1b[0m"),
        (
            "dnsmasq-dhcp: DHCPACK(eth1) 192.0.2.40 02:00:00:aa:bb:cc pi-sw2-p43",
            "dnsmasq-dhcp: DHCPACK(eth1) <address> <address> pi-sw2-p43",
        ),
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
        "Chrome 159.0.8154.112",
        "999.999.999.999",
        "pi@pi-sw2-p43:~ $",
        "Authentication failed.",
        "0001:01:00.0 Memory controller: Xilinx Corporation Device 7022 (Subsystem: 10ee:0007) [10ee:7022]",
        "MD5:16:27:ac:a5:76:28:2d:36:63:1b:56:4d:eb:df:a6:48",
        "deadbeef:cafe and std::vector",
    ],
)
def test_text_with_no_address_is_left_as_it_is(text):
    assert masked(text) == text


def test_quoted_masks_before_it_cuts_so_no_part_of_an_address_is_left():
    text = "... login from 192.0.2.105 on pts/0 ..."
    assert quoted(text, tail=26) == repr("... login from <address> on pts/0 ..."[-26:])
    assert "192" not in quoted(text, head=20) and "105" not in quoted(text, tail=20)


def test_quoted_masks_before_repr_so_an_escape_does_not_hide_an_address():
    assert quoted("it's 192.0.2.1") == repr("it's <address>")
    assert quoted(OSError("refused:\n2001:db8::5")) == "OSError('refused:\\n<address>')"
    assert quoted(OSError("ether\t02:00:00:01:02:03")) == "OSError('ether\\t<address>')"
    assert quoted(["from 192.0.2.1", "ok"]) == "['from <address>', 'ok']"


def test_the_iframe_quote_keeps_only_the_error_without_the_form_or_the_address():
    assert iframe_said(FORM_WITH_ERROR) == "'Unable to connect to <address>'"
    assert iframe_said("Hostname\nPort\nAuthentication failed.\n") == "'Authentication failed.'"
    assert iframe_said("Hostname\nPort\nUsername\nConnect Reset") == "'' (the connection form, no error on it)"
    assert iframe_said("") == "''"
    assert len(iframe_said("x" * 500)) == 202  # cut to 200 characters, then quoted


# -- the guard: no address outside the documentation ranges in this repository's code and tests -------------------

# What is allowed: the documentation ranges, loopback, the unspecified address, link-local and NAT64 prefixes, and
# locally administered MACs (second hex digit 2, 6, A or E); a MAC is checked as a MAC, not as IPv6.
# Hostnames (welland.fpgas.online,
# pi-sw2-p43) are not addresses and are not looked at.
_SCANNED = ("e2e", "tests", "fixtures/json")
_IPV4 = re.compile(r"(?<![0-9.])(?:\d{1,3}\.){3}\d{1,3}(?![0-9])(?!\.\d)")
_IPV6 = re.compile(
    r"(?<![0-9A-Za-z:])(?:[0-9A-Fa-f]{1,4}:){1,7}:?[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{1,4})*(?![0-9A-Za-z:])"
)
_MAC = re.compile(r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:])")
_ALLOWED_V4 = ("192.0.2.", "198.51.100.", "203.0.113.", "127.", "0.0.0.0")


def _v6_allowed(text: str) -> bool:
    low = text.lower()
    if low.startswith(("2001:db8:", "fe80::", "64:ff9b::")) or low in ("::", "::1") or _MAC.fullmatch(low):
        return True
    if len(re.sub("[^0-9a-f]", "", low)) < 4:
        return True  # "1::2" is a slice, not an address
    return low.count(":") < 2 or "::" not in low and low.count(":") < 4  # not an address (a clock, a PCI id)


def _real_ipv4(text: str) -> bool:
    return all(int(part) <= 255 for part in text.split("."))


def test_no_file_carries_an_address_outside_the_documentation_ranges():
    """A guard for next time (#79): an address copied from a log into code or a test would be public."""
    found = []
    for top in _SCANNED:
        for path in sorted((ROOT / top).rglob("*")):
            if not path.is_file() or path.suffix not in (".py", ".json", ".toml", ".txt", ".md", ".html", ".yml"):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            rel = path.relative_to(ROOT)
            for m in _IPV4.finditer(text):
                if _real_ipv4(m.group()) and not m.group().startswith(_ALLOWED_V4):
                    found.append(f"{rel}: IPv4 {m.group()}")
            for m in _IPV6.finditer(text):
                if not _v6_allowed(m.group()):
                    found.append(f"{rel}: IPv6 {m.group()}")
            for m in _MAC.finditer(text):
                if m.group()[1].lower() not in "26ae":
                    found.append(f"{rel}: MAC {m.group()}")
    assert not found, "addresses outside the documentation ranges:\n  " + "\n  ".join(found)


def _addresses_in(text: str) -> list[str]:
    found = [f"IPv4 {m.group()}" for m in _IPV4.finditer(text)
             if _real_ipv4(m.group()) and not m.group().startswith(_ALLOWED_V4)]
    found += [f"IPv6 {m.group()}" for m in _IPV6.finditer(text) if not _v6_allowed(m.group())]
    return found + [f"MAC {m.group()}" for m in _MAC.finditer(text) if m.group()[1].lower() not in "26ae"]


def test_the_guard_finds_a_private_or_public_address_and_allows_the_documentation_ranges():
    # Built from parts, so this file itself passes the guard.
    private_v4, private_v6 = ".".join(["10", "9", "8", "7"]), "fd" + "00::5"
    mac = ":".join(["dc", "a6", "32", "01", "02", "03"])
    for text in (f"to {private_v4}:22", f"pi@{private_v6}", f"ether {mac}", "from " + ".".join(["8", "8", "4", "4"])):
        assert _addresses_in(text), text
    allowed = "192.0.2.1 198.51.100.2 127.0.0.1 2001:db8::1 ::1 02:00:00:01:02:03 12:13:14 edges[1::2] 1.2.3"
    assert _addresses_in(allowed) == []


# -- each place that quotes board text masks it (review of #79: the sites themselves, not only the helper) ----------

FAKE_PRIVATE = ".".join(["192", "0", "2", "77"])  # a documentation address, standing for a site's private one


def test_wait_for_terminal_quotes_only_the_iframes_error_masked():
    from e2e.terminal import WebTerminal

    class Locator:
        def __init__(self, selector):
            self.selector = selector

        def wait_for(self, state, timeout):
            raise TimeoutError("not visible")

        def inner_text(self, timeout):
            return FORM_WITH_ERROR

    class Frame:
        def locator(self, selector):
            return Locator(selector)

    class Page:
        def frame_locator(self, selector):
            return Frame()

    terminal = WebTerminal.__new__(WebTerminal)
    terminal.page, terminal.frame_selector = Page(), "iframe"
    with pytest.raises(TimeoutError) as caught:
        terminal.wait_for_terminal(timeout=1)
    assert str(caught.value) == "no terminal within 1s; the iframe reads 'Unable to connect to <address>'"


def test_the_terminals_own_text_and_a_visitors_line_are_masked():
    from e2e.screen import TextScreen
    from e2e.terminal import WebTerminal

    terminal = WebTerminal.__new__(WebTerminal)
    said = terminal._shows(TextScreen([f"Last login from {FAKE_PRIVATE}", "pi@pi:~ $"], (1, 9)))
    assert FAKE_PRIVATE not in said and "<address>" in said
    reason = WebTerminal.busy_reason(f"ping {FAKE_PRIVATE}", f"pi@pi:~ $ ping {FAKE_PRIVATE}")
    assert FAKE_PRIVATE not in reason and reason.count("<address>") == 2


def test_the_ssh_logins_line_is_masked_when_nothing_is_sent():
    from e2e.sshclient import refuse_if_line_busy, screen_of
    from e2e.terminal import TerminalBusy, TerminalLost

    with pytest.raises(TerminalBusy) as caught:
        refuse_if_line_busy(screen_of(f"pi@pi:~ $ ssh {FAKE_PRIVATE}"))
    assert FAKE_PRIVATE not in str(caught.value) and "<address>" in str(caught.value)
    # A fault under the prompt: the line is broken, and the login's whole screen is quoted.
    with pytest.raises(TerminalLost) as caught:
        refuse_if_line_busy(screen_of(f"03:29:00 pi@pi7:~ $ \r\nConnection to {FAKE_PRIVATE} closed.\r\n"))
    assert FAKE_PRIVATE not in str(caught.value) and "<address>" in str(caught.value)


def test_the_status_box_text_is_masked():
    from e2e.statuslog import StatusLog

    class Locator:
        def input_value(self):
            return f"dnsmasq-dhcp: DHCPACK(eth1) {FAKE_PRIVATE} 02:00:00:aa:bb:cc pi-sw2-p43\n"

    class Page:
        def locator(self, selector):
            return Locator()

        def wait_for_timeout(self, ms):
            pass

    seen, detail = StatusLog(Page(), 43).wait_for_new("never", baseline="", timeout=0.01)
    assert not seen and FAKE_PRIVATE not in detail and "02:00:00:aa:bb:cc" not in detail
    seen, detail = StatusLog(Page(), 43).wait_for("never", timeout=0.01)
    assert not seen and FAKE_PRIVATE not in detail


def test_lspci_output_quoted_by_identify_is_masked():
    from e2e.acorn import identify

    ok, detail = identify(f"0001:01:00.0 Ethernet controller {FAKE_PRIVATE}")
    assert not ok and FAKE_PRIVATE not in detail and "0001:01:00.0" in detail
