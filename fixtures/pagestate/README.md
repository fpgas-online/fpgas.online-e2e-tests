# Page state fixtures

Two recordings of the page's state made during real Resets at welland, on 23 and 24 Dec 2026 as the file names say, as a visitor's browser saw them. The unit tests of `e2e/pagestate.py` and `e2e/registrywatch.py` read them (issue 91). Both are unchanged apart from the mask below. Each line is one JSON event, with the time in UTC to the millisecond. Each event names the page it came from:

- **A** pressed Reset;
- **B** had the same board page open throughout;
- **C** is a fresh load of the board's address, made while the power was off;
- **registry** is the board's row in `/fleet/registry.json`, with each change recorded.

Before the files were written, addresses, MACs and query strings were masked as `<ipv4>`, `<ipv6>`, `<mac>` and `?<query>`. In reset-309 the mask also put `<query>` after the `?` of the Reset dialog's text; the text is otherwise whole.

## reset-309-2026-12-24.jsonl

One Reset of acorn-olive 0x0054e48664b04854 on Pi 5 1 GB c36b093f773d46b8, pressed at 00:07:27Z on 24 Dec 2026. The site was 35904e2 and poe bc92edb, from deploy 75. The record runs from the press to 210 s after it.

What it shows, and what the tests take from it:

- **The pressing page's own power lines:**
  - `snmp: set power off at 00:07:27 UTC; on due at 00:07:37 UTC`;
  - then `snmp: set power on at 00:07:37 UTC, by the Reset`.
- **The state line's three forms:**
  - the server's "Passed its boot check …";
  - the cut with the due time;
  - the cut with the on time.
- **Heartbeat frames:** eight on each of pages A and B, each answered with its own number.
- **The registry row:** `operational`, then `checking`, then `operational` again. Never `attention` or `missing`.

The state lines that name a boot step ("; last step: fpga-verifying at 00:08:29 UTC") are in site 35904e2's wording. Site 4b19559 words them "; last step: fpga-verifying, heard at 00:08:29 UTC" (site issue 311). The tests check that the older wording matches no wording of 4b19559.

## reset-10s-run-2-2026-12-23.jsonl

One Reset of the same board, pressed at 20:09:15.744Z on 23 Dec 2026 (06:39 ACDT on 24 Dec). The site was b2d07083, from deploy 74. This was the first deploy that held the power off for 10 s. The record runs from the press to 150 s after it.

The tests use it for what a check must refuse:

- **The pressing page has no off line.** Page A got only `reset: the power is cut, …`; the off line reached page B alone (site issue 305).
- **The on line does not say who switched the power on:** `snmp: set power on at 20:09:26 UTC`, from before poe's lines named it.
- **No heartbeat frames:** the heartbeat came with site PR 309, later.

## reset-olive-box-2026-12-24.txt

What the status box added after the Reset click in e2e-tests run 51582748739 (24 Dec 2026, 12:19:29Z), on acorn-olive 0x0054e48664b04854. The site was 4b19559. It is the text the Reset test quoted when its old ssh claim failed (issue 93), copied from the run's log with the quote marks taken off and its `\n` escapes made line breaks. The log had already masked addresses as `<address>`.

The tests of `e2e/statuslog.py` read the Pi's `12:20:29 UTC: piview: ssh-up` line from it: the line the site writes when the Pi's ssh server is back.
