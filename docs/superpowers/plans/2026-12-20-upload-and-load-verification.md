# Plan: verify upload-and-load of a bitstream automatically

Status: proposal for review, 20 December 2026. Nothing here has touched a board. It extends issue #5.

Words used below:
- **Disruptive** is the pytest marker of a test that changes a board (an upload, a power cycle).
- **Protected** means listed in `e2e/protected_boards.toml`, which no run may disrupt.

## The gap

Nothing checks, without a person starting it, that a visitor can upload a bitstream through a board's page and get it
running in the FPGA.

- **The test exists.** `tests/shared/test_bitstream_upload.py` runs the journey `upload_programs_the_board` in
  `e2e/journeys.py`.
  - The form's answer is what the site claims.
  - The ground truth is the file's size and mtime read on the Pi, openFPGALoader's result, and the camera.
- **It never runs on a schedule.**
  - It is disruptive, and the scheduled run passes no `--disruptive` (`.github/workflows/e2e.yml`: "the scheduled run
    never does").
  - A disruptive run must be given its boards with `--boards` (`e2e/protection.py`, `require_named_boards`).
- **It has nothing to load on the boards that are offered.**
  - `journeys.LOADABLE` holds one fixture, an Arty counter.
  - On 20 December welland offered one Fomu, five Acorns and the Tiny Tapeout boards, and no Arty or NeTV2. Sources:
    the welland index page, and the fpgas-online MCP's `list_boards`, which showed the Artys and NeTV2s in
    "attention", `as_of` 2026-12-19T22:26:33Z.
  - So even a manual dispatch skips (issue #5).
- **The load check trusts the exit status.** openFPGALoader can exit 0 with `done 0`, an unconfigured FPGA. The
  visitor's Acorn page (fpgas.online-docs `docs/user/boards/acorn/load.md`, "Check") says that only `done 1` counts.

## What "verified" means

For one board of each offered FPGA type, at least once a day per site, with no person involved:

1. **The page:** the upload form says the file was uploaded, and no error.
2. **The Pi:** the file is in `~/Uploads` at the right size, and was written within the last 10 minutes by the Pi's own
   clock (as now).
3. **The load:**
   - the board-type recipe the visitor docs give, run in the page's web terminal as a visitor would;
   - the loader's output for the uploaded file ends with `done 1`, and its exit status is 0.
   - `done 1` is the evidence that the load happened. For an Acorn nothing else can show it (point 4).
4. **The board came back:**
   - Arty: the camera changes and keeps changing (as now).
   - Acorn: after the bus rescan, `lspci -nn -s 0001:01:00.0` shows the design's `10ee:7021` again.
     - This proves only that the card is configured and back on the bus.
     - It does not prove the load happened. A converted card shows `10ee:7021` from its flash image before the load,
       and the FPGA stays configured while it is detached, so a rescan brings it back whether or not the load ran.
5. **The board is left as found:** the uploaded file is deleted, and the card runs the image it ran before.
6. **A failure opens or updates the site's alarm issue,** like every other browser-test failure (`e2e/run_alarm.py`).
   The alarm job runs hourly (`.github/workflows/alarm.yml`, `41 * * * *`).

## Design

### Fixtures from a release, not from this repo

- A table maps the FPGA type and variant to a release asset of fpgas.online-test-designs.
- The asset is pinned by tag, and by its SHA-256 from that release's `SHA256SUMS` asset (the API gives the assets no
  digest).
- CI downloads the asset and refuses one whose hash differs. Nothing new is committed to `fixtures/`.
- **Acorn:**
  - Asset: `acorn-cle-215p-sqrl_acorn.bit` (2281457 bytes) of release
    `vivado-bitstreams-acorn-pcie-20261001-ge568a408e7bd`.
  - It is the design the docs call "the ready one", and the one `/usr/share/fpgas-online/acorn-pcie/images/` holds on
    the host.
  - The test uploads its own copy: the point is the upload path, not the copy already on the host.
  - **Only a converted CLE-215+** (preconditions below):
    - On a CLE-101 the ready design takes the card off the bus until a Reset (load.md, step 5).
    - On a card that runs another image, loading the ready design would not leave it as found.
- The Arty fixture stays as it is.
- Fomu comes in Phase 4. Its header load is board specific (site PR 192, test-designs PR 376).

### The recipe is the docs' recipe, with gates

The test runs the visitor page's steps in order, in the page's terminal, with `WebTerminal.run` (`e2e/terminal.py`). That
types with the browser's keyboard, waits for the prompt, and refuses when the shell is busy. Docs and check cannot drift
apart.

1. **Preconditions:**
   - `lspci -vnn -s 0001:01:00.0` shows `10ee:7021` with the Subsystem line `1e24:021f`, which is a converted CLE-215+.
   - Anything else skips the board and says what it showed. That covers a CLE-101 (`1e24:0101`), a card on another
     image, and a card off the bus.
2. **Detach:**
   - `echo 1 | sudo tee /sys/bus/pci/devices/0001:01:00.0/remove`.
   - **Gate:** `lspci -s 0001:01:00.0` must then show nothing, or the test stops before the loader.
   - load.md's first failure row says why: a load with the card still on the bus makes the host drop the terminal and
     reboot, and a reboot empties `/home/pi`.
3. **gpiochip0:** load.md step 4 and its include (`docs/boards/acorn/inc/gpiochip0.inc`), as a visitor does them:
   - `sudo gpiodetect` gives the chip listed as `pinctrl-rp1`, and `ls -l /dev/gpiochip0` gives what `gpiochip0` is.
   - If `gpiochip0` is missing or another chip, the test makes the link the page gives:
     `sudo ln -sfn /dev/gpiochipN /dev/gpiochip0`. The evidence records that it did.
   - This changes only `/dev`, which the next reboot resets anyway. The page says the link "is gone at each reboot",
     so stopping instead would fail every host that rebooted without the Acorn packages' boot check.
   - If `gpiodetect` lists no `pinctrl-rp1`, the test stops.
4. **Load:**
   - `openFPGALoader --cable libgpiod --pins 10:9:11:8 ~/Uploads/<file>`, with its own long timeout (180 s, as today).
   - Judged by `done 1` and the exit status.
5. **Rescan:**
   - `echo 1 | sudo tee /sys/bus/pci/rescan`, then `lspci -nn -s 0001:01:00.0`.
   - Retried for a short, fixed time, because load.md gives no delay.

A unit test pins these commands to load.md, all five, so changing the page fails that test until the two agree again.

The web terminal is the Pi's own ssh over the network, not PCIe, so it should survive the detach. Phase 2 confirms
that.

### Choosing a board without disturbing a visitor

This is the hard part.

**Today's rule changes in one place, with its own test.**
- `require_named_boards` stays as it is for `--disruptive`.
- A new option for the scheduled job only, for example `--scheduled-upload`, lets the run choose its board.
- `e2e.yml` passes that option from a separate daily job. The scheduled browser test itself still passes neither.
- A busy board then skips this check only, not the whole browser test.

**A board is eligible only if all of these hold:**
- it is offered;
- it is of a type in the fixture table, and meets that type's preconditions;
- it is not protected;
- it is `idle` by the in-use check.

**The in-use check is the fpgas-online MCP's, run the way this repo already reaches a Pi.**
- The check is `data/in_use.sh` of fpgas.online-mcp, the script behind `src/fpgas_online_mcp/inuse.py`, with its rules:
  "unknown" counts as in use.
- The MCP runs it over its own ssh setup (ssh.py: ControlMaster, askpass). This repo already reaches a Pi as a visitor
  does: `e2e/sshclient.py` uses the page's printed `ssh -p ... pi@<site>` and the password from the login banner.
- The scheduled job uses the same login (the printed port, user and banner password), but **not its interactive
  shell.** That login can attach to the shared tmux session and get a window of its own there (sshclient.py and
  terminal.py say so), and the script would then count its own tmux client and window.
  - So the script is run the way the MCP runs it: as a command on that login, `ssh -p <port> pi@<site> sh -s`, with
    no pseudo-terminal and no tmux. The script discounts its own connection by `$SSH_CONNECTION`.
  - Phase 1 tests this parsing against recorded output, and Phase 2 confirms on a real board that a quiet board reads
    `idle` this way.
- The script then has to be shared, by one of two routes:
  - move it into a small module both repos use; or
  - depend on the `fpgas-online-mcp` package, which brings `mcp` and `httpx` with it.
- The script counts tmux clients, other ssh connections and tmux windows, and discounts only its own connection. So it
  runs **before the test opens the page's web terminal**, or the test's own session would read as "in use".

**After that, nothing may change before the detach.**
- With the page open, the last step before typing the detach counts the clients of the shared tmux session with
  `tmux list-clients` (the session's clients, as the in-use script counts them, not one window's). The count must be
  exactly one: the test's own web terminal.
- If it has any other client, the test stops without loading. The file it uploaded is deleted.

**Visitors kept off the board during the load.** The load takes 3 to 4 minutes, and the card is off the bus for part of
it.
- The site has a hold, `fleet.services.held`, that keeps a Pi's page, uploads and ping from visitors.
- Phase 3 uses it if this repo can be given a way to set it. Without it, a visitor who opens the page during the load
  finds the card detached.
- The checks above keep the test from starting on a board someone is using. They cannot keep someone from arriving.

**Rotation:** one board per site per day, rotating through the eligible boards, so the same card does not take every
load.

A manual dispatch keeps today's rule: named boards only.

### What a run leaves behind

- The test deletes its file from `~/Uploads`.
- A converted CLE-215+ ends on the ready design, which is its own flash image, so it is as found: the LEDs look as
  before (load.md, "Check").
- **If the rescan does not bring the card back, the test fails and says so.** It does not reset or power-cycle by
  itself:
  - a reset wipes `/home/pi` (load.md), and that decision stays with a person;
  - until then the card is off the bus for visitors;
  - the alarm issue says so within about an hour.

## Phases

1. **Code, no board:**
   - the fixture table, with the pinned download and the hash check against `SHA256SUMS`;
   - the Acorn recipe with its preconditions and gates;
   - `done 1` added to the loader check;
   - the scheduled-upload option, with its own unit tests.
   - Unit tests run on recorded terminal output. `tests/unit/data/` holds one tmux recording today, of Acorn willow, and
     none of an upload or a load. Phase 2 records those.
2. **One manual run:**
   - `workflow_dispatch` with `disruptive` on one named, non-protected, converted Acorn CLE-215+ at welland;
   - only with the coordinator's permission for that board and time;
   - it also settles issue #5's open point on what a real power cycle shows.
3. **Scheduled:**
   - the in-use gate, the tmux-client check and the rotation;
   - the site's hold, if this repo can set it;
   - the separate daily job in `e2e.yml`.
4. **More types:** Fomu, and Arty and NeTV2 when they are offered again. The TT FPGA's upload belongs to the Tiny
   Tapeout plan (`tests/tinytapeout/README.md`, ROADMAP Phase 3), because that is a different application.

## Known limits

- **On an Acorn, only `done 1` shows that the load happened.** The PCI ID shows only that the card came back (point 4).
- **Neither fixture proves that this upload is what runs:**
  - The Arty counter is also what the "Blink LEDs" button loads (the journey's own docstring).
  - The ready Acorn design is also the card's flash image.
  - Both limits would close with a design whose ID or LED pattern nothing else loads. That would be a test-designs
    change: a small variant whose PCI subsystem ID or LED pattern carries the build's hash.
- **The camera shows nothing for an Acorn,** by design: the ready design is what the card already runs.
- **ps1 cannot be chosen from yet.** Its index shows no FPGA type (issue #5), so the fixture table cannot choose there
  until it does.

## Questions for review

1. Should the in-use script be shared as a module both repos use, or through the `fpgas-online-mcp` package?
2. Can this repo be given a way to set the site's hold? It needs an authenticated call this repo does not make today.
3. Daily per site, or less often? Each load drops and returns a card's PCIe link.
