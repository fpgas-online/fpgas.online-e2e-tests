# Plan: verify the Tiny Tapeout Commander page automatically

Status: proposal for review, 20 December 2026. Nothing here has touched a board. It is the first part of ROADMAP
"Phase 3 -- Tiny Tapeout" (`tests/tinytapeout/README.md`).

## The gap

Nothing checks that the Commander on a board page of tinytapeout.fpgas.online works:
- the right bundle loads;
- it connects over the WebSocket bridge;
- it reaches the board and shows what the board runs.

This suite tests only `/fpgas/` on welland and ps1 (`e2e/site.py`, `SITES`), and `tests/tinytapeout/` is a placeholder.

**What the site serves** (read-only GETs of each board page and its `status.json`, 20 December 2026, about 09:10
ACDT):

| Pages | Kind | Commander |
| --- | --- | --- |
| `fpga-1` to `fpga-4` | `fpga` | 0.6.0 |
| 10 `tt-<serial>` pages with a host | `asic` | 0.6.0 |
| 3 `tt-<serial>` pages and `tt05`, with no host | `asic` | none |
| 8 `kianv-*` catalogue pages | `kianv` | none (the fork's README: "phase 3, not yet implemented") |

- No page loads the legacy bundle (`legacy-0.1.0`), although infra pins it.
- One page, `tt-de636c65c34d6a25`, has no host and no Commander, but its `status.json` says `reachable: true`. The site
  and the daemon disagree about it. A check like the ones below would report that; why it happens is not settled
  here.

## What mounting the Commander does to a board

This decides what may run on a schedule. From tt-commander-app branch `fpgas-online`, `src/ttcontrol/TTBoardDevice.ts`,
and fpgas.online-tt `src/fpgas_tt/bridge.py`:

- **The bridge fans one serial port out to every client.** A test's Commander shares the board's REPL with any visitor's
  Commander, and with the site's own bitstream upload.
- **`start()` is not read-only.**
  - It sends Ctrl-B, then Ctrl-C twice, and asks for the SDK version.
  - If the board stays silent for about 3 s, it soft-resets it, "which is not undone".
  - Then it enters the raw REPL and sends its control script, `read_rom()` and the state reads.
  - A visitor on the board at that moment loses their running program, or their REPL session.
- **Some controls change the board itself.**
  - `writeConfig` sends `write_config(...)`, which by its name writes the board's stored configuration. It is not
    defined in the Commander's own `ttcontrol.py`, so this plan treats it as a file write.
  - `factorySetup` sends `run_factory_test()`.
  - `bootloader` sends `machine.bootloader()`, an admin control.
- **`select_design` is not a file write.** In `ttcontrol.py` it enables the design's mux address and sets the clock
  (`tt.shuttle[design].enable()`), and opens no file.
  - **No code of ours writes, replaces or deletes a file on a Tiny Tapeout demo board** (Tim, 5 October 2026). The test
    never presses these, and a guard (below) fails the run if anything sends them.
- **On an `fpga` board, selecting a design goes through the Pi daemon's API.** The daemon streams the bitstream into
  the FPGA. That is the allowed way to load a demo board's FPGA.

## What "verified" means

### Tier A: the page and its bundle

Read-only; on every scheduled run; no WebSocket is opened.

For every board page in the catalogue:

1. The page answers 200. A page with a host names a Commander bundle (`data-commander-js`), and that URL answers 200.
2. **The bundle is the pinned release.**
   - The test downloads `tt-commander-embed-<version>.tar.gz` from the tt-commander-app release `embed-v<version>`.
   - It checks the file's SHA-256 against `tt_commander_embed_sha256` in fpgas.online-infra
     `ansible/inventory/host_vars/fpgas.online.yml`.
   - The served `tt-commander-embed.js` and `.css` must equal the files in that tarball.
   - The same for the legacy bundle, when a page uses it.
3. **`status.json` agrees with the page.**
   - `reachable` is true on a page that has a host and a Commander, and the daemon's `kind` matches the page's.
   - A page that disagrees fails, and the failure names both values. An example today is `tt-de636c65c34d6a25` (no
     host, but reachable).
4. The bundle's choice follows `Page.commander` in fpgas.online-site `ttsite/src/ttsite/boards.py`: the legacy bundle
   for an SDK older than 2, as the board's boot check reports it.

### Tier B: the Commander connects and reads the board

On a schedule, but only on an idle board.

1. **Eligibility:**
   - `status.json` says `clients: 0`;
   - the in-use check of the upload plan (`docs/superpowers/plans/2026-12-20-upload-and-load-verification.md`) says
     `idle` for the board's Pi, run the same way, before the page is opened;
   - one board per kind per day, rotating.
2. **The test opens the page in Chrome and waits for the Commander.** It passes when:
   - the board's SDK version is shown;
   - the project list is not empty;
   - the design shown as running is the one the board reports: for an `fpga` board, the daemon's current design
     (`/api/board/<slug>/designs`).
3. **The test presses nothing in the Commander.** It closes the page, and `status.json` must show the client gone.
4. **Recorded and reported:**
   - whether `start()` had to soft-reset the board. The Commander does not log that, but the guard's frame record
     shows it: `softReset()` sends `\x03\x03\x02` and then a lone `\x04`;
   - how long the connection took.
   - A reset is not a failure, but a board that needs one on every run is reported.

### The guard

It holds in every tier that opens a WebSocket. The test watches every frame the page sends on the board's WebSocket
(Playwright's `websocket` and `framesent` events).

- **It fails at once, and closes the page, on a frame that holds any of:**
  - `write_config`, `run_factory_test`, `machine.bootloader` or `bootloader(`;
  - `open(` with a mode containing `w`, `a` or `+`;
  - `os.remove`, `os.unlink`, `os.rename`, `os.rmdir`, `os.mkdir`.
- **Unit tests prove the guard,** against recorded frames: one recording of a normal `start()`, and one of each
  forbidden command.

### Tier C: a design runs

Needs the coordinator's permission for each board and time, like the upload plan's Phase 2.

- **`fpga` board:**
  - select a gallery design in the Commander (streamed by the daemon), with a `clock_hz`;
  - check the camera and the daemon's current design;
  - put back the design that was running.
  - The `.bin` upload form (its 256 KiB cap, 16-file eviction) belongs here, with the upload plan's gates.
- **`asic` board:**
  - select a design with `select_design`, which only enables a mux address (see above);
  - check `uo_out` with the Commander's monitor;
  - put back the design the board ran before.
  - Never the "write config" control.

## Design

- **Where the code goes:**
  - A module `e2e/ttsite.py` for the TT application: the catalogue, a board page, `status.json`, the bundle check.
    `e2e/site.py`'s `Site` is the `/fpgas/` application, which is different.
  - Tests go under `tests/tinytapeout/`.
  - `e2e.yml` gets a `tinytapeout` entry beside welland and ps1, with its own concurrency group.
  - Tier A runs on every scheduled run. Tier B runs from a separate daily job, gated like the upload plan's scheduled
    job (`--scheduled-commander`). Tier C runs only on a dispatch with named boards.
- **Failures** go to an alarm issue for the tinytapeout site, through `e2e/run_alarm.py`, as for the other sites.
- **The infra pin is read from fpgas.online-infra's `main`,** not copied. Then a bundle bump in infra without a deploy
  shows up as a failure, which is the point.

## Phases

1. **Tier A,** with unit tests on recorded pages. No WebSocket, no board.
2. **The guard and Tier B's code,** with unit tests on recorded frames. One manual Tier B run on one idle board of
   each kind, named by its label, with the coordinator's permission. That run records the frames.
3. **Tier B on a schedule.**
4. **Tier C, on a dispatch only:** first an `fpga` board, then an `asic` board.

## Known limits

- **Tier B disturbs nobody only if nobody arrives during its seconds on the board.** `clients: 0` and the in-use check
  are read just before; nothing holds a visitor off.
- **`status.json` is cached for 5 s on the site** (`board.js`), so `clients: 0` can be up to 5 s old.
- **Tier A cannot show that the Commander works,** only that the right files are served and that the site and the
  daemon agree.
- **The kianv pages have no Commander yet,** so they get only Tier A's page check.

## Questions for review

1. Is the deny-list guard enough, or should the guard allow only the frames `start()` and the state reads send, and
   fail on anything else?
2. On `fpga-1`, `status.json` showed `clients: 1` during the survey. Does the count include anything other than a
   visitor's Commander, such as the idle display or the site's own upload path? If so, Tier B's `clients: 0` rule
   needs to discount it.
3. Should `tt-de636c65c34d6a25` (no host, `reachable: true`) be a site issue now, separately from this plan?
