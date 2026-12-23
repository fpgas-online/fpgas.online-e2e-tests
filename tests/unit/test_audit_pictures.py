"""The audit keeps a picture only of a board whose row failed or whose audit raised (#83).

The audit test is run as a plain function, with the browser, the index and each board's checks faked.
"""

from types import SimpleNamespace

import pytest

import tests.audit.test_fleet as fleet
from e2e.evidence import EvidenceLog


class _Session:
    def __init__(self, board, pictured):
        self.board, self.pictured = board, pictured

    def snapshot(self, path):
        self.pictured.append(self.board.hostname)

    def close(self):
        pass


def _audit(monkeypatch, tmp_path, outcomes):
    """Run the audit over one board per outcome: "ok", "fail" or "raise". Returns the boards pictured."""
    boards = [SimpleNamespace(hostname=f"pi-sw2-p4{n}", label=None) for n in range(len(outcomes))]
    by_host = dict(zip((b.hostname for b in boards), outcomes, strict=True))
    pictured: list[str] = []

    def audit_board(session, known_hosts, disruptive, refusal):
        outcome = by_host[session.board.hostname]
        if outcome == "raise":
            raise RuntimeError("the page went away")
        failures = ["camera"] if outcome == "fail" else []
        return SimpleNamespace(board=session.board, failures=failures, checks=[])

    monkeypatch.setattr(fleet, "parse_boards", lambda html: boards)
    monkeypatch.setattr(fleet, "detect_cameras", lambda found, fetch: found)
    monkeypatch.setattr(fleet, "page_fetcher", lambda page, site: None)
    monkeypatch.setattr(fleet.board_names, "mismatch_now", lambda resolved, hostname, fetch: None)
    monkeypatch.setattr(fleet, "open_board", lambda browser, args, site, board: _Session(board, pictured))
    monkeypatch.setattr(fleet, "audit_board", audit_board)
    monkeypatch.setattr(fleet, "render_text", lambda name, rows: "table")
    monkeypatch.setattr(fleet, "render_markdown", lambda name, rows: "table")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    page = SimpleNamespace(goto=lambda *a, **k: None, content=lambda: "")
    site = SimpleNamespace(name="welland", index_url="https://site.example/")
    try:
        fleet.test_every_board_at_the_site(
            None, {}, "", page, site, set(), None, tmp_path / "known_hosts", tmp_path, EvidenceLog(), False,
            SimpleNamespace(refusal=lambda board: None),
        )
    except (AssertionError, RuntimeError):
        pass  # a failing row fails the audit; a raised audit ends it: what matters here is which were pictured
    return pictured


def test_a_passing_audit_pictures_no_board(monkeypatch, tmp_path):
    assert _audit(monkeypatch, tmp_path, ["ok", "ok"]) == []


def test_only_the_board_whose_row_failed_is_pictured(monkeypatch, tmp_path):
    assert _audit(monkeypatch, tmp_path, ["ok", "fail", "ok"]) == ["pi-sw2-p41"]


@pytest.mark.parametrize("before", [[], ["ok"]])
def test_a_board_whose_audit_raised_is_pictured(monkeypatch, tmp_path, before):
    assert _audit(monkeypatch, tmp_path, [*before, "raise"]) == [f"pi-sw2-p4{len(before)}"]
