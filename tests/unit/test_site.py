import json
from pathlib import Path

import pytest

from e2e.board import Board
from e2e.site import Site, cameras_by_hostname, detect_cameras, parse_boards

FIXTURES = Path(__file__).parents[2] / "fixtures" / "html"


@pytest.fixture
def welland_boards():
    return parse_boards((FIXTURES / "welland-fpgas-index-2026-10-04.html").read_text())


@pytest.fixture
def ps1_boards():
    return parse_boards((FIXTURES / "ps1-fpgas-index-2026-10-04.html").read_text())


def test_welland_snapshot_lists_boards_by_hostname(welland_boards):
    """A frozen snapshot of the index, so its contents are fixed; the live site's are not."""
    assert [b.hostname for b in welland_boards] == ["pi-sw2-p46", "pi-sw2-p47"]


def test_welland_board_carries_hostname_port_and_fpga(welland_boards):
    first = welland_boards[0]
    assert first.hostname == "pi-sw2-p46"
    assert first.port == 46
    assert first.fpga_board == "Acorn (cle-215+)"


def test_welland_board_page_is_named_by_hostname(welland_boards):
    assert welland_boards[0].page_path == "/fpgas/pi-sw2-p46.html"


def test_the_port_comes_from_the_card_not_the_hostname():
    html = """
    <table><tr><td><h1>pi-sw9-p3</h1>Some FPGA</td></tr>
    <tr><td><a href="pi-sw9-p3.html">Use this FPGA</a></td></tr>
    <tr><td><video id="video-player77"></video></td></tr></table>
    """
    (board,) = parse_boards(html)
    assert (board.hostname, board.port) == ("pi-sw9-p3", 77)


def test_a_card_without_a_player_id_is_an_error():
    html = '<table><tr><td><h1>pi-sw9-p3</h1>X</td></tr><tr><td><a href="pi-sw9-p3.html">go</a></td></tr></table>'
    with pytest.raises(ValueError, match="pi-sw9-p3"):
        parse_boards(html)


NAMED_CARD = """
<div class="board" data-hostname="pi-sw2-p43">
  <h1>acorn-sycamore</h1>
  <p class="type">Acorn CLE-215+</p>
  <p>Boot check passed <time>1 d ago</time></p>
  <a class="use" href="pi-sw2-p43.html">Use this board</a>
  <video id="video-player43"></video>
</div>
"""


def test_a_card_headed_by_the_boards_name_gives_its_hostname_apart():
    (board,) = parse_boards(NAMED_CARD)
    assert (board.hostname, board.port) == ("pi-sw2-p43", 43)
    assert board.fpga_board == "acorn-sycamore Acorn CLE-215+"
    assert board.fpga_type == "acorn"
    assert board.page_path == "/fpgas/pi-sw2-p43.html"


def test_a_named_card_with_no_type_is_the_name_alone():
    (board,) = parse_boards(NAMED_CARD.replace('<p class="type">Acorn CLE-215+</p>', ""))
    assert board.fpga_board == "acorn-sycamore"


def test_a_named_card_with_two_boards_names_both():
    html = NAMED_CARD.replace("acorn-sycamore", "acorn-sycamore + Fomu EVT")
    assert parse_boards(html)[0].fpga_board == "acorn-sycamore + Fomu EVT Acorn CLE-215+"


def test_a_named_card_that_links_another_boards_page_is_an_error():
    with pytest.raises(ValueError, match="links 'pi-sw2-p44.html'"):
        parse_boards(NAMED_CARD.replace("pi-sw2-p43.html", "pi-sw2-p44.html"))


def test_a_named_card_with_no_heading_is_an_error():
    with pytest.raises(ValueError, match="pi-sw2-p43"):
        parse_boards(NAMED_CARD.replace("<h1>acorn-sycamore</h1>", ""))


def test_ps1_snapshot_uses_the_older_heading_format(ps1_boards):
    assert [b.hostname for b in ps1_boards][:2] == ["pi2", "pi3"]
    assert ps1_boards[0].port == 2
    assert ps1_boards[0].page_path == "/fpgas/pi2.html"
    assert ps1_boards[0].fpga_board == ""


def test_fpga_type_is_read_from_what_the_site_shows(welland_boards, ps1_boards):
    assert welland_boards[0].fpga_type == "acorn"
    assert ps1_boards[0].fpga_type == "unknown"


@pytest.mark.parametrize(
    ("shown", "kind"),
    [
        ("Digilent Arty A7-35T", "arty"),
        ("Sqrl Acorn CLE-215+", "acorn"),
        ("Acorn (cle-215+)", "acorn"),
        ("TT FPGA emulation (iCE40UP5K)", "unknown"),
        ("", "unknown"),
    ],
)
def test_fpga_type_classification(shown, kind):
    from e2e.board import Board

    assert Board("h", 1, shown).fpga_type == kind


def test_site_from_name_builds_the_base_url():
    assert Site.from_name("welland").base_url == "https://welland.fpgas.online"
    assert Site.from_name("ps1").index_url == "https://ps1.fpgas.online/fpgas/"


def test_site_from_name_rejects_an_unknown_site():
    with pytest.raises(ValueError):
        Site.from_name("nowhere")


# -- cameras, from the fleet registry (/fleet/registry.json) -----------------------------------------------------

REGISTRY_FILE = Path(__file__).parents[2] / "fixtures" / "json" / "welland-registry-2026-10-04.json"
REGISTRY = json.loads(REGISTRY_FILE.read_text())


def _registry(**cameras):
    """The fixture registry with `cameras` set for the named hostnames (null for the rest, as the fixture has)."""
    doc = json.loads(json.dumps(REGISTRY))
    for machine in doc["machines"]:
        if machine["hostname"] in cameras:
            machine["cameras"] = cameras[machine["hostname"]]
    return json.dumps(doc)


def test_the_registry_says_per_hostname_whether_a_camera_is_listed():
    found = cameras_by_hostname(_registry(**{"pi-sw1-p17": [], "pi-sw2-p43": [{"model": "imx219"}]}))
    assert (found["pi-sw1-p17"], found["pi-sw2-p43"]) == (False, True)
    assert found["pi-sw1-p10"] is None  # the registry does not say: never "no camera"


@pytest.mark.parametrize("text", ["", "<html>/fleet/</html>", '{"machines": "x"}', '{"other": 1}'])
def test_a_text_that_is_not_the_registry_says_nothing_about_any_camera(text):
    assert cameras_by_hostname(text) == {}


def _fetcher(pages):
    def fetch(path):
        if isinstance(pages.get(path), Exception):
            raise pages[path]
        return pages[path]

    return fetch


def test_detect_cameras_reads_the_registry_once():
    pages = {"/fleet/registry.json": _registry(**{"pi-sw1-p17": [], "pi-sw2-p43": [{}]})}
    boards = [Board("pi-sw1-p17", 17, ""), Board("pi-sw2-p43", 43, "")]
    assert [b.has_camera for b in detect_cameras(boards, _fetcher(pages))] == [False, True]


def test_detect_cameras_leaves_unknown_what_the_registry_does_not_say_and_never_says_no_camera():
    pages = {"/fleet/registry.json": _registry()}
    boards = [Board("pi-sw1-p17", 17, ""), Board("not-listed", 1, "")]
    assert [b.has_camera for b in detect_cameras(boards, _fetcher(pages))] == [None, None]


def test_detect_cameras_with_an_unreadable_registry_leaves_every_board_unknown():
    boards = [Board("pi-sw1-p17", 17, "")]
    assert [b.has_camera for b in detect_cameras(boards, _fetcher({"/fleet/registry.json": RuntimeError("500")}))] == [
        None
    ]


def test_two_machines_on_one_hostname_that_disagree_say_not_known_never_no_camera():
    doc = {"machines": [{"hostname": "pi-sw2-p48", "serial": "a", "cameras": [{}]},
                        {"hostname": "pi-sw2-p48", "serial": "b", "cameras": []},
                        {"hostname": "pi-sw2-p47", "serial": "c", "cameras": []},
                        {"hostname": "pi-sw2-p47", "serial": "d", "cameras": []}]}
    found = cameras_by_hostname(json.dumps(doc))
    assert found == {"pi-sw2-p48": None, "pi-sw2-p47": False}  # agreeing duplicates keep what they say


def test_a_machine_that_has_gone_says_nothing_about_the_camera_of_the_one_there_now():
    doc = {"machines": [{"hostname": "pi-sw2-p11", "serial": "a", "condition": "missing", "cameras": [{}]},
                        {"hostname": "pi-sw2-p11", "serial": "b", "condition": "operational", "cameras": []},
                        {"hostname": "pi-sw2-p48", "serial": "c", "condition": "missing", "cameras": []}]}
    assert cameras_by_hostname(json.dumps(doc)) == {"pi-sw2-p11": False}  # p48: not known, never "no camera"


def test_labels_are_the_boards_labels_on_the_pis():
    import json

    from e2e.site import labels_by_hostname

    doc = {
        "machines": [
            {"hostname": "pi-sw1-p10", "label": "Pi 3 Model B+ 1 GB 000000004fe3e7e4",
             "boards": [{"label": "netv2-basil 0x0038a44663258854"}]},
            {"hostname": "pi-sw2-p46", "label": "Pi 5 2 GB 0cd35697db04a4ab", "boards": []},
            {"hostname": "pi-sw2-p47", "label": None, "boards": []},
            {"hostname": "pi-sw2-p9", "label": "Pi 4 old", "boards": [], "condition": "missing"},
            {"hostname": "pi-sw2-p8", "label": "Pi 3 a", "boards": []},
            {"hostname": "pi-sw2-p8", "label": "Pi 3 b", "boards": []},
        ]
    }
    assert labels_by_hostname(json.dumps(doc)) == {
        "pi-sw1-p10": "netv2-basil 0x0038a44663258854 on Pi 3 Model B+ 1 GB 000000004fe3e7e4",
        "pi-sw2-p46": "Pi 5 2 GB 0cd35697db04a4ab",
    }
    assert labels_by_hostname("not json") == {}
