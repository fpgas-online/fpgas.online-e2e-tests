"""Text read from a page or a terminal, made fit to quote in a public log line (#79).

The run's `[e2e]` lines, its evidence details and its failure messages quote
what the board's page and terminal showed, and the job logs are public. That
text can carry addresses: WebSSH's error names the address it tried ("Unable to
connect to 10.21.0.105:22"), and a site's boards sit on a private network. So
quoted text goes through `masked` (IPv4, IPv6 and MAC addresses become
"<address>"), and the terminal iframe's text through `iframe_said`, which
keeps only what WebSSH says went wrong and leaves out its connection form.
"""

from __future__ import annotations

import re

MASK = "<address>"

# A MAC first: it is also shaped like a short IPv6 address.
_MAC = re.compile(r"(?<![0-9A-Za-z])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Za-z])")
# IPv6, optionally in brackets with a port or with a zone: compressed ("fd00::5", "::1") or 4 to 8 groups. Three
# groups with no "::" are left alone, so a clock ("12:13:14") is not taken for an address.
_IPV6 = re.compile(
    r"\[?(?<![0-9A-Za-z:])"
    r"(?:(?:[0-9A-Fa-f]{1,4}:){1,7}:(?:[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{1,4}){0,6})?"
    r"|::(?:[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{1,4}){0,6})?"
    r"|(?:[0-9A-Fa-f]{1,4}:){3,7}[0-9A-Fa-f]{1,4})"
    r"(?:%[0-9A-Za-z.]+)?(?![0-9A-Za-z:])(?:\](?::\d+)?)?"
)
_IPV4 = re.compile(r"(?<![0-9.])(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?![0-9.])")

# The connection form WebSSH shows around its error: its field labels and buttons, none of which is a diagnosis.
_FORM = {
    "hostname", "port", "username", "password", "private key", "passphrase",
    "totp (time-based one-time password)", "connect reset", "connect", "reset",
}


def masked(text: str) -> str:
    """`text` with every IPv4, IPv6 and MAC address replaced by "<address>"."""
    for pattern in (_MAC, _IPV6, _IPV4):
        text = pattern.sub(MASK, text)
    return text


def quoted(value: object) -> str:
    """`value` quoted as Python's repr does, for a message, with its addresses masked.

    A string is masked before it is quoted, so the quote is still exact; anything else (an exception, a list
    of lines) is quoted first, then masked.
    """
    return repr(masked(value)) if isinstance(value, str) else masked(repr(value))


def iframe_said(text: str, limit: int = 200) -> str:
    """What the terminal iframe says went wrong, masked and quoted: its form's labels left out.

    "Hostname\\nPort\\n...\\nConnect Reset\\nUnable to connect to 10.0.0.5:22" gives
    "'Unable to connect to <address>'". Only the form: "'' (the connection form, no error on it)".
    """
    lines = [line.strip() for line in text.splitlines()]
    said = " ".join(line for line in lines if line and line.lower() not in _FORM)
    if not said:
        return "'' (the connection form, no error on it)" if any(lines) else "''"
    return quoted(said[:limit])
