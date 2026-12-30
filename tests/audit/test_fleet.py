"""Every board at the site, checked the way a person with a checklist would.

One row per board, one column per thing a user needs to work: the page, the
camera, the web terminal, the PoE status the page reports, the ssh
instructions, and the Reset button. The table is printed at the end and
written to the output directory; on GitHub it also lands in the job summary.

By default it changes nothing on the boards: the upload and the power cycle
are reported as skipped ("needs --disruptive"). With --disruptive the boards
named with --boards, and only those, get reprogrammed (where their FPGA type
has a bitstream here) and power cycled; --disruptive without --boards stops
the run (e2e/protection.py require_named_boards). That interrupts anyone using
the board, which is why the audit is never on the schedule: it runs only by
hand, or from a dispatch of e2e.yml with "audit" ticked. Run it by hand:

    uv run pytest tests/audit --site ps1 -s
    uv run pytest tests/audit --site ps1 -s --disruptive --boards <label>
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from e2e import board_names
from e2e.audit import audit_board, render_markdown, render_text, unopened_board_audit
from e2e.picker import named, where
from e2e.session import open_board
from e2e.site import detect_cameras, page_fetcher, parse_boards


@pytest.mark.live
def test_every_board_at_the_site(
    browser,
    browser_context_args,
    browser_identity,
    page,
    site,
    boards_wanted,
    boards_resolved,
    known_hosts,
    output_dir,
    evidence,
    disruptive,
    disruption_guard,
):
    page.goto(site.index_url, wait_until="domcontentloaded")
    boards = detect_cameras(parse_boards(page.content()), page_fetcher(page, site))
    assert boards, f"the index page at {site.index_url} lists no boards, so there is nothing to audit"
    evidence.claim(
        "the index page lists at least one board",
        True,
        detail=f"listed: {[named(b) for b in boards]}",
    )
    if boards_wanted:
        listed, boards = boards, [b for b in boards if b.hostname in boards_wanted]
        assert boards, (
            f"the machines --boards named were "
            f"{where(boards_wanted, {h: m.described for h, m in boards_resolved.machines.items()})} when the run "
            f"started (the site's registry), and the index lists none of them (it lists "
            f"{'; '.join(sorted(map(named, listed)))})"
        )

    rows = []
    print(f"\n[audit] {site.name}: {len(boards)} boards", flush=True)
    for board in boards:
        # A board --boards named must still be the machine it named (#62): the registry is read again just before
        # each board is opened, as the audit takes minutes per board. A refusal is that board's row, and fails it.
        wrong = board_names.mismatch_now(boards_resolved, board.hostname, page_fetcher(page, site))
        if wrong:
            row = unopened_board_audit(board, RuntimeError(f"refused: {wrong}"))
            rows.append(row)
            print(f"[audit] {named(board)}: {row.check('page').detail}", flush=True)
            continue
        try:
            session = open_board(browser, browser_context_args, site, board)
        except Exception as exc:  # noqa: BLE001 - a page that will not open is this board's row, not the run's end
            row = unopened_board_audit(board, exc)
            rows.append(row)
            print(f"[audit] {named(board)}: {row.check('page').detail}", flush=True)
            continue
        row = None
        try:
            row = audit_board(
                session, known_hosts, disruptive=disruptive, refusal=lambda board=board: disruption_guard.refusal(board)
            )
        finally:
            # A picture only of a board whose row failed, or whose audit raised (#83).
            if row is None or row.failures:
                try:
                    session.snapshot(output_dir / f"audit-{site.name}" / f"{board.hostname}.png")
                except Exception as exc:  # noqa: BLE001 - a page that is gone still has to be closed
                    print(f"[audit] no screenshot of {named(board)}: {exc}")
            session.close()
        rows.append(row)
        cells = "  ".join(f"{c.name}={c.timed}" for c in row.checks)
        print(f"[audit] {named(board)}: {cells}", flush=True)

    table = render_text(site.name, rows)
    print(f"\n{table}\n", flush=True)
    report = output_dir / f"audit-{site.name}.md"
    report.write_text(render_markdown(site.name, rows))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a") as handle:
            handle.write(render_markdown(site.name, rows))

    failures = [(row.board.hostname, check) for row in rows for check in row.failures]
    evidence.ground_truth(
        f"every check passed on every one of {site.name}'s {len(rows)} boards",
        not failures,
        detail=f"{len(failures)} failing cells, see the table above and {report}" if failures else table,
    )
