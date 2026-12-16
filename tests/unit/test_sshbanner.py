from html.parser import HTMLParser
from pathlib import Path

import pytest

from e2e.sshbanner import command_from_blocks, parse_instructions, password_from_banner

PAGE = """
      Use your own ssh client. user: pi, host: welland.fpgas.online, port 21622,
      (password is in login banner)
      click to copy:
ssh -p 21622 pi@welland.fpgas.online
scp -P 21622 * pi@welland.fpgas.online:Uploads
"""

# Captured from ps1.fpgas.online:10222 on 2026-09-12. OpenSSH sends this
# during authentication (SSH_MSG_USERAUTH_BANNER), so it is what a real ssh
# client prints just before prompting for a password -- and here it IS the
# password, nothing else. Confirmed 2026-09-14 with the real client on pi7.
REAL_BANNER = "ship7ohT\n"


def test_parse_instructions_reads_user_host_and_port():
    got = parse_instructions(PAGE)
    assert (got.user, got.host, got.port) == ("pi", "welland.fpgas.online", 21622)


def test_parse_instructions_reads_the_copyable_ssh_command():
    assert parse_instructions(PAGE).ssh_command == "ssh -p 21622 pi@welland.fpgas.online"


# The board page since fpgas.online-site #63 (read from pi-sw2-p44 on
# 2026-10-09, the password replaced): the command carries -4, and the page
# says why (#19).
PAGE_DASH4 = """
      Use your own ssh client. user: pi, host: welland.fpgas.online, port 24422,
      password: example1
      Board ssh is offered over IPv4 only; the -4 below makes your ssh client use it.
      click to copy:
             ssh -4 -p 24422 pi@welland.fpgas.online
             scp -4 -P 24422 * pi@welland.fpgas.online:Uploads
"""


def test_parse_instructions_reads_the_command_with_dash_4():
    got = parse_instructions(PAGE_DASH4)
    assert got.ssh_command == "ssh -4 -p 24422 pi@welland.fpgas.online"
    assert (got.user, got.host, got.port) == ("pi", "welland.fpgas.online", 24422)


def test_parse_instructions_raises_when_the_page_says_nothing():
    with pytest.raises(ValueError):
        parse_instructions("no instructions here")


def test_password_from_a_real_banner_that_is_only_the_password():
    assert password_from_banner(REAL_BANNER) == "ship7ohT"


@pytest.mark.parametrize(
    "banner, expected",
    [
        ("Welcome!\nThe password is hunter2\n", "hunter2"),
        ("password: swordfish", "swordfish"),
        ("Login with password 'let me in'", "let me in"),
    ],
)
def test_password_from_a_banner_that_spells_it_out(banner, expected):
    assert password_from_banner(banner) == expected


def test_a_banner_that_is_only_prose_yields_no_password():
    assert password_from_banner("Debian GNU/Linux\nAuthorised users only.\n") is None


def test_an_empty_banner_yields_no_password():
    assert password_from_banner("") is None


def test_a_bare_word_banner_is_not_mistaken_for_a_password_when_it_is_a_sentence():
    """A single line of several words is a notice, not a credential."""
    assert password_from_banner("Unauthorised access is prohibited\n") is None


@pytest.mark.parametrize("prompt", ["Password:", "Password: ", "(pi@ps1.fpgas.online) Password:"])
def test_a_password_prompt_holds_no_password(prompt):
    assert password_from_banner(prompt) is None


# -- the command block, not the page text (#34) ---------------------------------

# The welland board page of pi-sw2-p43 as served on 16 Dec 2026. Its commands
# are <pre class="copy"> blocks; /js/copy-command.js puts a "copy" button right
# after each, so the rendered body text reads "pi@welland.fpgas.onlinecopy".
BOARD_PAGE = Path(__file__).resolve().parents[2] / "fixtures" / "html" / "welland-board-page-2026-12-16.html"


class _Blocks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks, self._open = [], None

    def handle_starttag(self, tag, attrs):
        if tag == "pre":
            self._open = []

    def handle_data(self, data):
        if self._open is not None:
            self._open.append(data)

    def handle_endtag(self, tag):
        if tag == "pre" and self._open is not None:
            self.blocks.append("".join(self._open))
            self._open = None


def _page_blocks(name=None):
    parser = _Blocks()
    parser.feed((BOARD_PAGE.with_name(name) if name else BOARD_PAGE).read_text())
    return parser.blocks


# What Chrome rendered as the body text of that page (run 49708453340).
RENDERED = """Use your own ssh client. user: pi, host: welland.fpgas.online, port 24322, password: paeKauk4
ssh -p 24322 pi@welland.fpgas.onlinecopy scp -P 24322 * pi@welland.fpgas.online:Uploadscopy
"""


def test_the_real_page_holds_its_commands_in_blocks():
    assert "ssh -p 24322 pi@welland.fpgas.online" in _page_blocks()


def test_the_command_comes_from_its_block_not_from_the_text_with_the_copy_button():
    got = parse_instructions(RENDERED, _page_blocks())
    assert got.ssh_command == "ssh -p 24322 pi@welland.fpgas.online"
    assert (got.user, got.host, got.port) == ("pi", "welland.fpgas.online", 24322)


def test_without_blocks_the_text_is_searched_as_before():
    assert parse_instructions(PAGE).ssh_command == "ssh -p 21622 pi@welland.fpgas.online"
    assert parse_instructions(PAGE, []).ssh_command == "ssh -p 21622 pi@welland.fpgas.online"


def test_blocks_without_an_ssh_command_fail_instead_of_reading_the_text():
    # The text of a page with copy buttons glues the label to the host (#34, #36).
    with pytest.raises(ValueError, match="none of the page's 2 command blocks is an ssh command"):
        parse_instructions(RENDERED, ["vlc https://welland.fpgas.online/live/x.m3u8", "scp -P 1 * pi@h:Uploads"])


def test_both_page_builds_hold_the_ssh_command_in_a_block():
    # ps1 runs the older build (October 2026); welland the newer one (December).
    for name, command in [
        ("welland-board-page-2026-10-04.html", "ssh -p 24622 pi@welland.fpgas.online"),
        ("welland-board-page-2026-12-16.html", "ssh -p 24322 pi@welland.fpgas.online"),
    ]:
        assert command_from_blocks(_page_blocks(name)) == command


def test_a_block_counts_only_when_all_of_it_is_an_ssh_command():
    assert command_from_blocks(["scp -P 1 * pi@h:Uploads", "  ssh -p 24322 pi@welland.fpgas.online\n"]) == (
        "ssh -p 24322 pi@welland.fpgas.online"
    )
    assert command_from_blocks(["run ssh -p 1 pi@h now"]) == ""
