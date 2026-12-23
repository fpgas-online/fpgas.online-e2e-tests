"""The 'use your own ssh client' instructions, and the password in the banner.

The board page tells the user a host, a port and that the password is in the
login banner. This module reads those instructions off the page the way a
person reads them; e2e.sshclient then follows them with a real ssh client.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable

from e2e.quote import quoted

_DETAILS = re.compile(
    r"user:\s*(?P<user>\S+?),\s*host:\s*(?P<host>[\w.-]+),\s*port\s*(?P<port>\d+)",
    re.IGNORECASE,
)
# `-4`/`-6` may come before the port: since fpgas.online-site #63 the board
# pages print `ssh -4 -p <port> pi@<site>` (board ssh is IPv4 only, #19).
_SSH_COMMAND = re.compile(r"ssh(?:\s+-[46])?\s+-p\s*\d+\s+\S+@[\w.-]+")
# A credential printed on a line of its own: one token, no spaces, not prose.
_BARE_PASSWORD = re.compile(r"[\w.@:+/=-]{6,64}")
# `?+` and `*+` never give back what they took, so in a bare "Password:" the colon is not read as the password.
_PASSWORD = re.compile(
    r"password(?:\s+is|:)?+\s*+[\"']?(?P<pw>[^\"'\r\n]+?)[\"']?\s*$",
    re.IGNORECASE | re.MULTILINE,
)


@dataclasses.dataclass(frozen=True)
class SshInstructions:
    user: str
    host: str
    port: int
    ssh_command: str


def command_from_blocks(blocks: Iterable[str]) -> str:
    """The ssh command among the page's command blocks (<pre>): the first whose whole text is one; "" if none is."""
    for block in blocks:
        text = block.strip()
        if _SSH_COMMAND.fullmatch(text):
            return text
    return ""


def parse_instructions(page_text: str, blocks: Iterable[str] = ()) -> SshInstructions:
    """What the page says about direct ssh: user, host and port from its text, the command from its blocks.

    The command is taken from the block that holds it, not from the page's
    text: the board pages put a "copy" button right after each command, and
    in the rendered text its label runs into the host name
    ("pi@welland.fpgas.onlinecopy", #34). The text is searched only when the
    page has no blocks at all. A page with blocks but no ssh command among them
    is an error: its text would give a host with the button's label glued on (#36).
    """
    match = _DETAILS.search(page_text)
    if match is None:
        raise ValueError("the page does not state a user, host and port for direct ssh")
    blocks = list(blocks)
    command = command_from_blocks(blocks)
    if not command and blocks:
        raise ValueError(f"none of the page's {len(blocks)} command blocks is an ssh command: {quoted(blocks)}")
    if not command:
        found = _SSH_COMMAND.search(page_text)
        command = found.group(0) if found else ""
    return SshInstructions(
        user=match.group("user"),
        host=match.group("host"),
        port=int(match.group("port")),
        ssh_command=command,
    )


def password_from_banner(banner: str) -> str | None:
    """Pull the password out of a login banner.

    Two shapes are accepted. Some servers spell it out ("the password is X");
    the fpgas.online Pis just print the password on a line by itself, which is
    why a lone short token counts. A line of several words is prose, not a
    credential.
    """
    match = _PASSWORD.search(banner)
    if match:
        return match.group("pw").strip()

    lines = [line.strip() for line in banner.splitlines() if line.strip()]
    if len(lines) == 1 and _BARE_PASSWORD.fullmatch(lines[0]) and not lines[0].lower().endswith("password:"):
        return lines[0]
    return None
