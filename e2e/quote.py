"""Text read from a page or a terminal, made fit to quote in a public log line (#79).

The run's `[e2e]` lines, its evidence details and its failure messages quote
what the board's page, its terminal, its ssh login and its commands showed, and
the job logs are public. That text can carry addresses: WebSSH's error names
the address it tried ("Unable to connect to 192.0.2.5:22"), dnsmasq lines name
IPs and MACs, and a site's boards sit on a private network. So quoted text goes
through `quoted` (IPv4, IPv6 and MAC addresses become "<address>", masked
before any cut, so a cut never leaves part of one), and the terminal iframe's
text through `iframe_said`, which keeps only what WebSSH says went wrong and
leaves out its connection form.

Examples here and in the tests use documentation addresses only (192.0.2.0/24,
2001:db8::/32), never a site's.
"""

from __future__ import annotations

import re

MASK = "<address>"

_HEX = "[0-9A-Fa-f]"
_OCTET = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
_IPV4_CORE = rf"{_OCTET}(?:\.{_OCTET}){{3}}"
# Not inside a longer run of hex digits, or of hex groups joined by single colons ("MD5:ab:cd:...", "addr:2001:db8::5"
# is still an address after "addr:" because "r" is not a hex digit). Letters that are not hex digits, "\n" and
# "\t" from a repr, ANSI codes and words may sit right against an address.
_NOT_AFTER_HEX = rf"(?<!{_HEX})(?<!{_HEX}:)"
_NOT_BEFORE_HEX = rf"(?!{_HEX})(?!:{_HEX})"

# Colon or hyphen MACs (02:00:00:01:02:03) and Cisco's dotted form (0200.0001.0203). First: a MAC is also shaped
# like a short IPv6 address.
_MAC = re.compile(
    rf"(?<![0-9A-Fa-f:.-])(?:{_HEX}{{2}}[:-]){{5}}{_HEX}{{2}}(?![0-9A-Fa-f])(?![:-]{_HEX})"
    rf"|(?<![0-9A-Fa-f.]){_HEX}{{4}}\.{_HEX}{{4}}\.{_HEX}{{4}}(?![0-9A-Fa-f])(?!\.{_HEX})"
)
# IPv6, optionally in brackets with a port, with a zone, with an IPv4 tail (::ffff:192.0.2.1), or with WebSSH's
# bracketless port after all eight groups. Compressed ("2001:db8::5", "::1") or 4 to 8 groups: three groups with no
# "::" are left alone, so a clock ("12:13:14") is not taken for an address.
_IPV6 = re.compile(
    rf"\[?{_NOT_AFTER_HEX}"
    rf"(?:(?:{_HEX}{{1,4}}:){{7}}{_HEX}{{1,4}}(?::\d{{1,5}})?"
    rf"|(?:{_HEX}{{1,4}}:){{1,7}}:{_HEX}{{1,4}}(?::{_HEX}{{1,4}}){{0,6}}"
    rf"|(?:{_HEX}{{1,4}}:){{2,7}}:"
    rf"|::{_HEX}{{1,4}}(?::{_HEX}{{1,4}}){{0,6}}"
    rf"|(?:{_HEX}{{1,4}}:){{3,6}}{_HEX}{{1,4}})"
    rf"(?::?{_IPV4_CORE})?(?:%[0-9A-Za-z.]+)?{_NOT_BEFORE_HEX}(?:\](?::\d+)?)?"
)
# What an IPv6 match leaves of an IPv4 tail its groups took the first octet of ("<address>.0.2.5").
_V4_TAIL = re.compile(rf"{re.escape(MASK)}(?:\.\d{{1,3}}){{1,3}}(?!\.?\d)")
# IPv4 with an optional port or prefix; a full stop after it ends a sentence and is not part of it.
_IPV4 = re.compile(rf"(?<![0-9.]){_IPV4_CORE}(?::\d{{1,5}}|/\d{{1,2}})?(?!\.?\d)")

# The connection form WebSSH shows around its error: its field labels and buttons, none of which is a diagnosis.
_FORM = {
    "hostname", "port", "username", "password", "private key", "passphrase",
    "totp (time-based one-time password)", "connect reset", "connect", "reset",
}


def masked(text: str) -> str:
    """`text` with every IPv4, IPv6 and MAC address replaced by "<address>"."""
    for pattern in (_MAC, _IPV6, _V4_TAIL, _IPV4):
        text = pattern.sub(MASK, text)
    return text


def quoted(value: object, head: int | None = None, tail: int | None = None) -> str:
    """`value` quoted as Python's repr does, for a message, with its addresses masked first.

    A value that is not a string (an exception, a list of lines) is quoted as its repr, masked. `head` keeps
    the first so many characters, `tail` the last; the cut is made after the masking, so it can never leave
    part of an address behind.
    """
    text = masked(value if isinstance(value, str) else repr(value))
    if head is not None:
        text = text[:head]
    if tail is not None:
        text = text[-tail:]
    return repr(text) if isinstance(value, str) else text


def iframe_said(text: str, limit: int = 200) -> str:
    """What the terminal iframe says went wrong, masked and quoted: its form's labels left out.

    "Hostname\\nPort\\n...\\nConnect Reset\\nUnable to connect to 192.0.2.5:22" gives
    "'Unable to connect to <address>'". Only the form: "'' (the connection form, no error on it)".
    """
    lines = [line.strip() for line in text.splitlines()]
    said = " ".join(line for line in lines if line and line.lower() not in _FORM)
    if not said:
        return "'' (the connection form, no error on it)" if any(lines) else "''"
    return quoted(said, head=limit)
