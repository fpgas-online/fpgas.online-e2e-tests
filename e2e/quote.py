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
# An octet, also written with leading zeros: an address written that way is still one to whoever reads it.
_OCTET = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d|0\d{1,2})"
_IPV4_CORE = rf"{_OCTET}(?:\.{_OCTET}){{3}}"
# Where an address may start: not inside a word ("std::fmt", "Class::add" are not addresses), and not inside a run
# of hex groups joined by single colons ("MD5:ab:cd:..."). After "addr:" it may ("r" is no hex digit), and right
# after an escape a repr writes ("\n", "\t", "\r"), which ends in a letter. ANSI codes are split off first (_ANSI).
_START = rf"(?:(?<=\\[ntr])|(?<![0-9A-Za-z_])(?<!{_HEX}:))"
_END = rf"(?![0-9A-Za-z_])(?!:{_HEX})"

# Colon or hyphen MACs (02:00:00:01:02:03) and Cisco's dotted form (0200.0001.0203). First: a MAC is also shaped
# like a short IPv6 address.
_MAC = re.compile(
    rf"{_START}(?<![:.-])(?:{_HEX}{{2}}[:-]){{5}}{_HEX}{{2}}{_END}(?![-.]{_HEX})"
    rf"|{_START}(?<![:.-]){_HEX}{{4}}\.{_HEX}{{4}}\.{_HEX}{{4}}{_END}(?!\.{_HEX})"
)
# IPv6, optionally in brackets with a port, with a zone, or with WebSSH's bracketless port after all eight groups.
# Only the forms that are addresses: eight groups; fewer with "::" ("2001:db8::5", "::1", "fe80::"); six groups or a
# "::" form with an IPv4 tail ("::ffff:192.0.2.1"). Groups joined by single colons without "::" and fewer than eight
# are not an address, so a clock ("12:13:14"), GPIO pins ("10:9:11:8") and "a:b:c:d" are left alone.
_IPV6 = re.compile(
    rf"\[?{_START}"
    rf"(?:(?:{_HEX}{{1,4}}:){{6}}{_IPV4_CORE}"
    rf"|(?:{_HEX}{{1,4}}:){{7}}{_HEX}{{1,4}}(?::\d{{1,5}})?"
    rf"|(?:{_HEX}{{1,4}}:){{0,6}}{_HEX}{{0,4}}::(?:{_HEX}{{1,4}}:){{0,5}}{_IPV4_CORE}"
    rf"|(?:{_HEX}{{1,4}}:){{1,7}}:{_HEX}{{1,4}}(?::{_HEX}{{1,4}}){{0,6}}"
    rf"|(?:{_HEX}{{1,4}}:){{2,7}}:"
    rf"|::{_HEX}{{1,4}}(?::{_HEX}{{1,4}}){{0,6}})"
    rf"(?:%[0-9A-Za-z.]+)?{_END}(?:\](?::\d+)?)?"
)
# What an IPv6 match leaves of an IPv4 tail its groups took the first octet of ("<address>.0.2.5").
_V4_TAIL = re.compile(rf"{re.escape(MASK)}(?:\.\d{{1,3}}){{1,3}}(?!\.?\d)")
# IPv4 with an optional port or prefix; a full stop after it ends a sentence and is not part of it.
_IPV4 = re.compile(rf"(?<![0-9.]){_IPV4_CORE}(?::\d{{1,5}}|/\d{{1,2}})?(?!\.?\d)")

# An ANSI control sequence, as the terminal sends it or as a repr writes it ("\x1b[01;32m", "\x1b[K"). It ends
# in a letter, so the text is split on these and each piece masked by itself.
_ANSI = re.compile(r"(\x1b\[[0-9;?]*[A-Za-z]|\\x1b\[[0-9;?]*[A-Za-z])")

# The connection form WebSSH shows around its error: its field labels and buttons, none of which is a diagnosis.
_FORM = {
    "hostname", "port", "username", "password", "private key", "passphrase",
    "totp (time-based one-time password)", "connect reset", "connect", "reset",
}


def masked(text: str) -> str:
    """`text` with every IPv4, IPv6 and MAC address replaced by "<address>"."""
    pieces = _ANSI.split(text)  # the codes at the odd places, kept as they are
    for n in range(0, len(pieces), 2):
        for pattern in (_MAC, _IPV6, _V4_TAIL, _IPV4):
            pieces[n] = pattern.sub(MASK, pieces[n])
    return "".join(pieces)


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
