# Plan: verify upload-and-load of a bitstream automatically

Status: proposal for review, 20 December 2026. Nothing here has touched a board. It extends issue #5.

## The gap

Nothing checks, without a person starting it, that a visitor can upload a bitstream through a board's page and get it
running in the FPGA.

- `tests/shared/test_bitstream_upload.py` exists and its journey is sound (`e2e/journeys.py`,
  `upload_programs_the_board`):
  - the form's answer is the claim;
  - the ground truth is the file's size and mtime read on the Pi, openFPGALoader's result, and the camera.
- It never runs on a schedule:
  - It is marked `disruptive`, and the scheduled run passes no `--disruptive` (`.github/workflows/e2e.yml`: "the
    scheduled run never does").
  - A disruptive run must be given its boards with `--boards` (`e2e/protection.py`, `require_named_boards`).
- **It has nothing to load on the boards that are offered.**
  - `journeys.LOADABLE` holds one fixture, an Arty counter.
  - On 20 December welland offered one Fomu, five Acorns and the Tiny Tapeout boards. Its Artys and NeTV2s were in
    "attention", not offered (fpgas-online MCP `list_boards`, `as_of` 2026-12-19T22:26:33Z).
  - So even a manual dispatch skips: issue #5.
- **The load check trusts the exit status.** openFPGALoader can exit 0 with `done 0`, an unconfigured FPGA. The
  visitor's Acorn page (fpgas.online-docs `docs/user/boards/acorn/load.md`, "Check") says that only `done 1` counts.

## What "verified" means

For one board of each offered FPGA type, at least once a day per site, with no person involved:

1. **The page:** the upload form says the file was uploaded, and no error.
2. **The Pi:** the file is in `~/Uploads` at the right size, and written within the last 10 minutes by the Pi's own
   clock (as now).
3. **The load:** the board-type recipe the visitor docs give, run in the page's web terminal as a visitor would. It is
   judged by the loader's `done 1` and the exit status, not the exit status alone.
4. **The design runs, by a signal that does not depend on what was in the FPGA before:**
   - Arty: the camera changes and keeps changing (as now; but see "Known limits").
   - Acorn: after the bus rescan, `lspci -nn -s 0001:01:00.0` shows the design's PCI ID (`10ee:7021` for the ready
     design on a CLE-215+). Before the load, the card shows `1e24:021f` or `1e24:0101`, which says which card it is.
5. **The board is left as found:** the uploaded file is deleted, and the card is back on the bus, running the image
   that a reset would give it anyway.
6. **A failure opens or updates the site's alarm issue,** like every other browser-test failure (`e2e/run_alarm.py`).

## Design

### Fixtures from a release, not from this repo

- A table maps the FPGA type and variant to a release asset of fpgas.online-test-designs, pinned by tag and SHA-256.
- CI downloads the asset and refuses one whose hash differs. Nothing new is committed to `fixtures/`.
- **Acorn:**
  - Asset: `acorn-cle-215p-sqrl_acorn.bit` (2281457 bytes) of release
    `vivado-bitstreams-acorn-pcie-20261001-ge568a408e7bd`.
  - It is the design the docs call "the ready one", and the one `/usr/share/fpgas-online/acorn-pcie/images/` holds on
    the host.
  - The test uploads its own copy: the point is the upload path, not the copy already on the host.
  - Phase 1 is CLE-215+ only. On a CLE-101 the ready design takes the card off the bus until a Reset (load.md, step 5),
    which breaks rule 5.
- The Arty fixture stays as it is.
- Fomu: in Phase 4. Its header load is board specific (site PR 192, test-designs PR 376).

### The recipe is the docs' recipe

The test runs the visitor page's steps in order, in the page's terminal, so that the docs and the check cannot drift
apart:

1. `lspci -vnn -s 0001:01:00.0`, which gives the variant.
2. Remove the device from the bus.
3. `openFPGALoader --cable libgpiod --pins 10:9:11:8 ~/Uploads/<file>`.
4. Rescan, then `lspci`.

A unit test pins the commands to load.md. Changing the page then fails that test until the two agree again.

### Choosing a board without disturbing a visitor

A scheduled run has to choose its own board, which `require_named_boards` forbids today. The rule changes only for
the scheduled upload, and only under all of these conditions:

- The board is offered, of a type in the fixture table, and not in `protected_boards.toml`.
- **The in-use check says `idle`.** "Unknown" counts as in use.
  - The check is the one the fpgas-online MCP runs before a claim: `fpgas.online-mcp` `src/fpgas_online_mcp/inuse.py`
    and its stage 1 script.
  - Reuse it, do not rewrite it: depend on the package, or move the script into a small shared module. Which of the two
    is a question for review.
- The check runs again just before the upload, and the run stops if the answer has changed.
- One board per site per day, rotating through the eligible boards, so the same card does not take every load.
- A manual dispatch keeps today's rule: named boards only.

### What a run leaves behind

- The test deletes its file from `~/Uploads`.
- An Acorn ends on the ready design. That is the flash image of a converted card, so the LEDs look as before (load.md,
  "Check").
- If the rescan does not bring the card back, the test fails and says so. It does not reset or power-cycle on its own.
  A reset wipes `/home/pi` (load.md), and that decision stays with a person.

## Phases

1. **Code, no board:**
   - the fixture table with the pinned download and hash check;
   - the Acorn recipe;
   - `done 1` added to the loader check;
   - unit tests against recorded terminal output (`tests/unit/data/` already holds tmux recordings).
2. **One manual run:** `workflow_dispatch` with `disruptive` on one named, non-protected Acorn CLE-215+ at welland,
   only with the coordinator's permission for that board and time. It also settles issue #5's open point on what a real
   power cycle shows.
3. **Scheduled:**
   - the in-use gate and the rotation;
   - a separate daily job in `e2e.yml`, so that a busy board skips this check only, not the whole browser test.
4. **More types:** Fomu, and Arty and NeTV2 when they are offered again. The TT FPGA's upload belongs to the Tiny
   Tapeout plan (`tests/tinytapeout/README.md`, ROADMAP Phase 3), because that is a different application.

## Known limits

- **Neither fixture proves that this upload is what runs:**
  - The Arty counter is also what the "Blink LEDs" button loads (the journey's own docstring).
  - The ready Acorn design is also the card's flash image.
  - A design with an ID or LED pattern that nothing else loads would close this. That would be a test-designs change:
    a small variant whose PCI subsystem ID or LED pattern carries the build's hash.
- PCIe and the loader prove the FPGA is configured. They do not prove the camera shows it. For an Acorn, the camera
  sees no difference by design.
- ps1's index shows no FPGA type (issue #5), so the fixture table cannot choose there until it does.

## Questions for review

1. Should the in-use check be shared through the `fpgas-online-mcp` package, or through a module both repos vendor?
2. Daily per site, or less often for a card that is on the bus all day? Each load drops and returns the card's PCIe
   link.
3. Should the scheduled upload use the site's hold (`fleet.services.held`) to keep visitors off the board for its 3 or
   4 minutes? That needs an authenticated call this repo does not make today.
