"""Each message that names a board leads with its label, the hostname after it (#80, following #62).

A board the registry gave no label is still named by its hostname alone, without the hostname twice.
"""

import json
from types import SimpleNamespace

import pytest

import tests.audit.test_fleet as fleet
from e2e import journeys
from e2e.audit import BoardAudit, Check, render_markdown, render_text
from e2e.board import Board
from e2e.evidence import EvidenceLog
from e2e.picker import NoSuchBoard, choose, where
from e2e.protection import DisruptionGuard, ProtectedBoard, disruption_refusal
from e2e.site import Site

LABEL = "acorn-sycamore 0x0058cc8664b04854 on Pi 5 2 GB a01e40441f959c20"
SITE = Site("welland", "https://welland.fpgas.online")


def _board(hostname="pi-sw2-p43", label=LABEL, **kw):
    return Board(hostname, 43, "Acorn CLE-215+", label=label, **kw)


# -- the picker ----------------------------------------------------------------------------------------------------


def test_where_names_each_wanted_machine_by_label_and_falls_back_to_the_hostname():
    assert where({"pi-sw2-p43", "pi-sw2-p9"}, {"pi-sw2-p43": LABEL}) == f"{LABEL} at pi-sw2-p43; pi-sw2-p9"
    assert where({"pi-sw2-p9"}) == "pi-sw2-p9"


def test_a_named_board_the_index_does_not_list_is_named_by_label_on_both_sides():
    listed = [_board("pi-sw2-p44", label="arty-oak 0x1 on Pi 4 2 GB 1234"), _board("pi-sw2-p45", label=None)]
    with pytest.raises(NoSuchBoard) as raised:
        choose(listed, seed=1, wanted={"pi-sw2-p43"}, described={"pi-sw2-p43": LABEL})
    said = str(raised.value)
    assert f"named were {LABEL} at pi-sw2-p43 when the run started" in said
    assert "(it lists arty-oak 0x1 on Pi 4 2 GB 1234 at pi-sw2-p44; pi-sw2-p45)" in said


# -- the disruption guard ------------------------------------------------------------------------------------------


def _registry(*machines):
    rows = [{"hostname": h, "serial": s, "condition": "operational"} for h, s in machines]
    return json.dumps({"machines": rows})


def test_the_guards_refusals_lead_with_the_label():
    protected = {"0002": ProtectedBoard("0002", "acorn-holly", "Tim's bench board")}
    said = disruption_refusal(_board(), {"pi-sw2-p43": "0002"}, protected)
    assert said.startswith(f"{LABEL} at pi-sw2-p43 is the protected device acorn-holly: ")
    said = disruption_refusal(_board(), {}, protected)
    assert said.startswith(f"the site's registry has no machine present at pi-sw2-p43, where {LABEL} was, so ")
    two = _registry(("pi-sw2-p43", "0001"), ("pi-sw2-p43", "0003"))
    said = DisruptionGuard(SITE, fetch=lambda _url: two, protected={}).refusal(_board())
    assert f"so the identity of {LABEL} at pi-sw2-p43 is unknown" in said
    moved = _registry(("pi-sw2-p43", "0003"))
    guard = DisruptionGuard(SITE, fetch=lambda _url: moved, protected={}, pinned={"pi-sw2-p43": "0001"})
    assert guard.refusal(_board()).startswith(
        f"--boards named the machine with serial 0001 at pi-sw2-p43, where {LABEL} was when the run started, "
    )


def test_an_unlabelled_board_is_not_named_twice():
    assert "pi-sw2-p43, so its identity" in disruption_refusal(_board(label=None), {}, {})
    moved = _registry(("pi-sw2-p43", "0003"))
    said = DisruptionGuard(SITE, fetch=lambda _url: moved, protected={}, pinned={"pi-sw2-p43": "0001"}).refusal(
        _board(label=None)
    )
    assert "serial 0001 at pi-sw2-p43 when the run started" in said


# -- the audit report ----------------------------------------------------------------------------------------------


def _rows():
    checks = [
        Check("page", True, "fine"),
        Check("camera", False, "no clock readable"),
        Check("upload", True, "needs --disruptive", skipped=True),
        Check("ssh", True, "hostname answered"),
    ]
    return [BoardAudit(_board(), checks), BoardAudit(_board("pi-sw2-p9", label=None), [Check("page", True, "")])]


def test_the_audit_tables_and_reasons_lead_with_the_label():
    text = render_text("welland", _rows())
    assert any(line.startswith(f"{LABEL} at pi-sw2-p43  ") for line in text.splitlines())
    assert f"  {LABEL} at pi-sw2-p43 camera (0s): no clock readable" in text
    assert f"  {LABEL} at pi-sw2-p43 upload: needs --disruptive" in text
    assert f"  {LABEL} at pi-sw2-p43 ssh (0s): hostname answered" in text
    lines = text.splitlines()
    header = next(line for line in lines if line.startswith("board "))
    short = next(line for line in lines if line.startswith("pi-sw2-p9 "))
    long = next(line for line in lines if line.startswith(LABEL))
    # The name column is as wide as the longest name, the label, so each row's first cell sits under "page".
    assert short.index("ok") == long.index("  ok") + 2 == header.index("page")
    markdown = render_markdown("welland", _rows())
    assert f"| {LABEL} at pi-sw2-p43 | " in markdown
    assert f"- **{LABEL} at pi-sw2-p43 camera** (0s): no clock readable" in markdown
    assert f"- **{LABEL} at pi-sw2-p43 upload**: needs --disruptive" in markdown
    assert f"- {LABEL} at pi-sw2-p43 ssh (0s): hostname answered" in markdown


# -- the journeys --------------------------------------------------------------------------------------------------


def test_the_journeys_name_the_board_by_label():
    assert journeys.no_bitstream_reason(_board()).startswith(f"{LABEL} at pi-sw2-p43: no bitstream fixture")
    log = EvidenceLog()
    journeys.camera_is_live(SimpleNamespace(board=_board(has_camera=False), camera=None), log)
    assert log.entries[0].description.startswith(f"{LABEL} at pi-sw2-p43: ")
    camera = SimpleNamespace(check_live_with_recovery=lambda timeout: (True, "ticking"))
    journeys.camera_is_live(SimpleNamespace(board=_board(), camera=camera), log)
    assert log.entries[1].description == f"{LABEL} at pi-sw2-p43's camera is showing a live picture"


# -- the audit test's own lines ------------------------------------------------------------------------------------


def _run_audit(monkeypatch, tmp_path, boards, wanted, described, outcome="ok", refused=None, log=None):
    def audit_board(session, known_hosts, disruptive, refusal):
        if outcome == "fail":
            return SimpleNamespace(board=session.board, failures=["page"], checks=[Check("page", False, "gone")])
        return SimpleNamespace(board=session.board, failures=[], checks=[Check("page", True, "fine")])

    def open_board(browser, args, site, board):
        if outcome == "unopened":
            raise RuntimeError("the page would not open")

        def snapshot(path):
            raise OSError("the page is gone")

        return SimpleNamespace(board=board, snapshot=snapshot, close=lambda: None)

    monkeypatch.setattr(fleet, "parse_boards", lambda html: boards)
    monkeypatch.setattr(fleet, "detect_cameras", lambda found, fetch: found)
    monkeypatch.setattr(fleet, "page_fetcher", lambda page, site: None)
    monkeypatch.setattr(fleet.board_names, "mismatch_now", lambda resolved, hostname, fetch: refused)
    monkeypatch.setattr(fleet, "open_board", open_board)
    monkeypatch.setattr(fleet, "audit_board", audit_board)
    monkeypatch.setattr(fleet, "render_text", lambda name, rows: "table")
    monkeypatch.setattr(fleet, "render_markdown", lambda name, rows: "table")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    resolved = SimpleNamespace(machines={h: SimpleNamespace(described=d) for h, d in described.items()})
    fleet.test_every_board_at_the_site(
        None, {}, "", SimpleNamespace(goto=lambda *a, **k: None, content=lambda: ""),
        SimpleNamespace(name="welland", index_url="https://site.example/"), wanted, resolved,
        tmp_path / "known_hosts", tmp_path, log if log is not None else EvidenceLog(), False,
        SimpleNamespace(refusal=lambda board: None),
    )


_UNOPENED = "the board page did not open: RuntimeError: "


def test_the_audits_lines_lead_with_the_label(monkeypatch, tmp_path, capsys):
    log = EvidenceLog()
    _run_audit(monkeypatch, tmp_path, [_board()], set(), {}, log=log)
    assert f"[audit] {LABEL} at pi-sw2-p43: page=" in capsys.readouterr().out
    assert log.entries[0].detail == f"listed: ['{LABEL} at pi-sw2-p43']"


@pytest.mark.parametrize(
    ("outcome", "refused", "said"),
    [
        ("ok", "the label is no longer the one resolved", f"[audit] {LABEL} at pi-sw2-p43: {_UNOPENED}refused: the"),
        ("unopened", None, f"[audit] {LABEL} at pi-sw2-p43: {_UNOPENED}the page would not open"),
        ("fail", None, f"[audit] no screenshot of {LABEL} at pi-sw2-p43: the page is gone"),
    ],
    ids=["refused", "would-not-open", "no-screenshot"],
)
def test_the_audits_other_lines_lead_with_the_label(monkeypatch, tmp_path, capsys, outcome, refused, said):
    with pytest.raises(AssertionError):  # each of these fails the audit
        _run_audit(monkeypatch, tmp_path, [_board()], set(), {}, outcome=outcome, refused=refused)
    assert said in capsys.readouterr().out


def test_the_audit_names_by_label_a_named_board_the_index_does_not_list(monkeypatch, tmp_path):
    with pytest.raises(AssertionError) as raised:
        _run_audit(monkeypatch, tmp_path, [_board("pi-sw2-p44", label="arty-oak")], {"pi-sw2-p43"},
                   {"pi-sw2-p43": LABEL})
    said = str(raised.value)
    assert f"named were {LABEL} at pi-sw2-p43 when the run started" in said
    assert "(it lists arty-oak at pi-sw2-p44)" in said
