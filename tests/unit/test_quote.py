"""Quoted page and terminal text carries no addresses into the public logs (#79).

Every address here is from the documentation ranges (192.0.2.0/24, 198.51.100.0/24, 2001:db8::/32) or a
locally administered example MAC (02:00:00:...); test_no_file_carries_an_address_outside_them checks that.
"""

import ipaddress
import re
import subprocess
from pathlib import Path

import pytest

from e2e import quote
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
        ("192.000.002.005 and 192.0.2.05", "<address> and <address>"),
        ("OSError('refused:\\n2001:db8::5')", "OSError('refused:\\n<address>')"),
        ("2001:db8:1:2:3:4:192.0.2.1", "<address>"),
        ("Cisco 0200.0001.0203 seen", "Cisco <address> seen"),
        ("\x1b[32m2001:db8::5\x1b[0m", "\x1b[32m<address>\x1b[0m"),
        ("\x1b[01;31m\x1b[K2001:db8::5\x1b[m\x1b[K", "\x1b[01;31m\x1b[K<address>\x1b[m\x1b[K"),
        ("\x1b[38;5;208m02:00:00:01:02:03", "\x1b[38;5;208m<address>"),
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
        "rust std::fmt, Class::add, Foo::bar and \"::error",
        "load --pins 10:9:11:8 and 26:16:5:6",
        "1:02:03:04 and a:b:c:d and aa:bb:cc:dd",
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
    assert quoted(OSError("\x1b[01;31m2001:db8::5\x1b[0m")) == "OSError('\\x1b[01;31m<address>\\x1b[0m')"


def test_the_iframe_quote_keeps_only_the_error_without_the_form_or_the_address():
    assert iframe_said(FORM_WITH_ERROR) == "'Unable to connect to <address>'"
    assert iframe_said("Hostname\nPort\nAuthentication failed.\n") == "'Authentication failed.'"
    assert iframe_said("Hostname\nPort\nUsername\nConnect Reset") == "'' (the connection form, no error on it)"
    assert iframe_said("") == "''"
    assert len(iframe_said("x" * 500)) == 202  # cut to 200 characters, then quoted


# -- the guard: no address outside the documentation ranges in any file of this repository ---------------------

# Every file git tracks, read as text (a file that is not UTF-8, such as an image, is skipped). Addresses are found
# with e2e.quote's own patterns. Allowed: the documentation ranges (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24,
# 2001:db8::/32), loopback, the unspecified address, link-local addresses whose interface id is small (fe80::1, not one
# made from a board's MAC), the NAT64 prefix with a documentation IPv4 in it, and locally administered MACs (second
# hex digit 2, 6, A or E). Hostnames (welland.fpgas.online, pi-sw2-p43) are not addresses and are not looked at.
_DOCS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")]


def _allowed(found: str) -> bool:
    text = found.strip("[]").split("%")[0]
    if quote._MAC.fullmatch(found):
        return int(re.sub("[^0-9A-Fa-f]", "", found)[1], 16) & 2 == 2
    if text.count(":") <= 1:
        text = re.sub(r"(?::\d+|/\d+)$", "", text)  # an IPv4 port or prefix
    elif text.count(":") == 8 and "::" not in text:
        text = text.rsplit(":", 1)[0]  # WebSSH's bracketless port after eight groups
    text = re.sub(r"\]:\d+$", "", text)
    try:
        if ":" in text:
            ip = ipaddress.IPv6Address(text)
        else:
            ip = ipaddress.IPv4Address(".".join(str(int(part)) for part in text.split(".")))
    except ValueError:
        return False  # address-shaped but not parseable (a port glued on, say): flag it for a person to look at
    if ip.is_loopback or ip.is_unspecified or any(ip in net for net in _DOCS):
        return True
    if isinstance(ip, ipaddress.IPv6Address) and len(re.sub("[^0-9A-Fa-f]", "", text)) < 4:
        return True  # a Python slice such as [1::2]: no address has fewer than four hex digits
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.is_link_local and int(ip) & ((1 << 64) - 1) < (1 << 16):
            return True
        if ip in ipaddress.ip_network("64:ff9b::/96"):
            tail = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
            return tail == ipaddress.IPv4Address(0) or any(tail in net for net in _DOCS)  # bare prefix, or a doc one
        if ip.ipv4_mapped is not None:
            return any(ip.ipv4_mapped in net for net in _DOCS)
    return False


# Address-shaped text that is not an address, by file, with why.
_NOT_ADDRESSES = {("docs/ROADMAP.md", "6::30" + ":58"): "OCR's misreading of a clock, quoted as such"}


def _addresses_in(text: str, rel: str = "") -> list[str]:
    found = []
    for kind, pattern in (("MAC", quote._MAC), ("IPv6", quote._IPV6), ("IPv4", quote._IPV4)):
        for m in pattern.finditer(text):
            if not _allowed(m.group()) and (rel, m.group()) not in _NOT_ADDRESSES:
                found.append(f"{kind} {m.group()}")
        text = pattern.sub(quote.MASK, text)
    return found


def _tracked_files() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [ROOT / name for name in out.split("\0") if name]


def test_no_file_carries_an_address_outside_the_documentation_ranges():
    """A guard for next time (#79): an address copied from a log into code, a fixture or a doc would be public."""
    files, scanned, found = _tracked_files(), 0, []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        scanned += 1
        rel = str(path.relative_to(ROOT))
        found += [f"{rel}: {what}" for what in _addresses_in(text, rel)]
    # It looked at the repository: its own file, the masking module and the workflow are among what it read.
    assert scanned > 100 and {"e2e/quote.py", "tests/unit/test_quote.py", ".github/workflows/e2e.yml"} <= {
        str(p.relative_to(ROOT)) for p in files
    }
    assert not found, "addresses outside the documentation ranges:\n  " + "\n  ".join(found)


def test_the_guard_finds_a_private_or_public_address_and_allows_the_documentation_ranges():
    # Built from parts, so this file itself passes the guard.
    private_v4, private_v6 = ".".join(["10", "9", "8", "7"]), "fd" + "00::5"
    mac = ":".join(["dc", "a6", "32", "01", "02", "03"])
    eui64 = "fe80::" + "dea6:32ff:fe01:203"
    for text in (
        f"to {private_v4}:22", f"pi@{private_v6}", f"ether {mac}", "from " + ".".join(["8", "8", "4", "4"]),
        f"inet6 addr:{private_v6}/64", f"'Hostname\\n{private_v6}'", "-".join(["dc", "a6", "32", "01", "02", "03"]),
        eui64, ".".join(["010", "000", "000", "005"]),
    ):
        assert _addresses_in(text), text
    allowed = ("192.0.2.1 198.51.100.2:22 127.0.0.1 2001:db8::1 [2001:db8::1]:22 ::1 fe80::1%eth0 02:00:00:01:02:03 "
               "12:13:14 1.2.3 ::ffff:192.0.2.5 64:ff9b::198.51.100.1 --pins 10:9:11:8")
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


def _status_box(text):
    from e2e.statuslog import StatusLog

    class Locator:
        def input_value(self):
            return text

    class Page:
        def locator(self, selector):
            return Locator()

        def wait_for_timeout(self, ms):
            pass

    return StatusLog(Page(), 43)


def test_the_status_box_text_is_masked_in_every_wait():
    box = f"dnsmasq-dhcp: DHCPACK(eth1) {FAKE_PRIVATE} 02:00:00:aa:bb:cc pi-sw2-p43\n"
    cases = [
        _status_box(box).wait_for_new("never", baseline="", timeout=0.01),
        _status_box(box).wait_for_new("DHCPACK", baseline="", timeout=0.01),
        _status_box(box).wait_for_reset_report(baseline="", timeout=0.01),
        _status_box(box + "reset: the power was cut and restored\n").wait_for_reset_report(baseline="", timeout=0.01),
        _status_box(box).wait_for_poe_state(baseline="", timeout=0.01),
        _status_box(box + "status: PoE on\n").wait_for_poe_state(baseline="", timeout=0.01),
    ]
    for _, detail in cases:
        assert FAKE_PRIVATE not in detail and "02:00:00:aa:bb:cc" not in detail, detail
        assert detail.count("<address>") == 2, detail  # the box was read, and both addresses masked
    seen, detail = _status_box(box).wait_for("never", timeout=0.01)
    assert not seen and FAKE_PRIVATE not in detail and "<address>" in detail


def test_lspci_output_quoted_by_identify_is_masked():
    from e2e.acorn import identify

    ok, detail = identify(f"0001:01:00.0 Ethernet controller {FAKE_PRIVATE}")
    assert not ok and FAKE_PRIVATE not in detail and "0001:01:00.0" in detail
