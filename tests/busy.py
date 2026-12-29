"""What a test does when a visitor is using the shared terminal: skip, unless that would hide a failure."""

from __future__ import annotations

from collections.abc import Callable
from typing import NoReturn, TypeVar

import pytest

from e2e.evidence import EvidenceLog
from e2e.presscheck import InUseBeforePress
from e2e.terminal import TerminalBusy

T = TypeVar("T")


def skip_for_busy_terminal(evidence: EvidenceLog, exc: TerminalBusy | InUseBeforePress) -> NoReturn:
    """Skip with the reason (`-ra` lists it), but fail if evidence already recorded did not hold.

    A visitor on the terminal is not a fault in the board, so it is not a
    failure. But a skipped test is exempt from the evidence check, so a claim
    already recorded as False (with --on-dead retry, a dead board that was
    passed over) would be lost; that must still fail the run.
    """
    if evidence.failures:
        pytest.fail(
            f"{exc}; and the evidence already recorded did not hold:\n"
            + "\n".join(f"  [{e.kind.value}] {e.description}\n    {e.detail}" for e in evidence.failures),
            pytrace=False,
        )
    pytest.skip(str(exc))


def on_an_idle_board(board_page, evidence: EvidenceLog, journey: Callable[..., T]) -> T:
    """Run `journey(session)` on a board from `board_page`; if a visitor comes to its terminal meanwhile, run it
    again on the next idle board of the same kind (#56). With none left, board_page's next_idle skips the test,
    naming every board passed over (skip_for_busy_terminal: evidence already failed still fails)."""
    session = board_page()
    while True:
        try:
            return journey(session)
        except TerminalBusy as exc:
            session = board_page.next_idle(session, exc)
