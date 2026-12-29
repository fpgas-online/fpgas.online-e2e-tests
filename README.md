# fpgas.online-e2e-tests

End-to-end browser tests for the [fpgas.online](https://fpgas.online) sites.

The suite uses the live sites the way a person does: it opens the board pages
in a real browser, clicks the buttons, types into the web terminal the site
provides, watches the camera, and uploads bitstreams through the site's own
form. It needs no secrets -- every credential it uses is one the site hands
to any visitor.

## Running

Requires an OCR engine, Google Chrome, the ssh client, a display, and tmux (two unit test files check the
screen reader against it, and skip without it):

    sudo apt install tesseract-ocr tesseract-ocr-eng fonts-dejavu-core xvfb openssh-client tmux
    uv run playwright install chrome ffmpeg

`ffmpeg` is what `--video` recording uses; without it every test errors during
setup.

**The suite runs Google Chrome with a window, because that is what a user
runs.** It refuses anything else: at session start it asks the browser what it
tells the site about itself and stops unless the brands include "Google
Chrome" and the user agent is not the headless variant. Playwright's bundled
Chromium announces itself as `HeadlessChrome/151`, which no person browses
with. Without a display, give it one:

    xvfb-run -a uv run pytest tests/shared --site ps1

The camera feed is H.264 in MPEG-TS and plays under Chrome's default autoplay
policy: the page's `<video>` is muted. No launch flags are needed or used.

Then:

    uv run pytest tests/unit                                    # offline, no site contact
    xvfb-run -a uv run pytest tests/shared --site welland      # against production
    xvfb-run -a uv run pytest tests/shared --site ps1
    xvfb-run -a uv run pytest tests/shared --site welland --seed 1234 --on-dead retry
    uv run pytest tests/shared --site welland --disruptive --boards LABEL -k power_cycle   # on a desktop: watch it

`--site` takes `welland` or `ps1`. Each run prints the random seed it used, so
a failure can be replayed against the same board with `--seed`.

To push a branch, push it only after ruff and the unit suite have passed at the
exact tree being pushed:

    uv run python scripts/check_then_push.py BRANCH

It runs as its own process, so it stops at the first failure, refuses while any
file is uncommitted or untracked, and pushes the commit it tested by its hash. `set -e` in a
command line run inside an `&&` list, as Claude Code's Bash tool runs one, does
not stop anything.

## What runs on the schedule, and what `--disruptive` adds

GitHub turns a public repository's schedules off after 60 days without
activity in the repository. Each site's `/management/` page then reads
"Browser test: stopped", because it calls a result too old a failure. Turn the schedule on again with:

    gh workflow enable e2e.yml --repo fpgas-online/fpgas.online-e2e-tests
    gh workflow enable daily-full.yml --repo fpgas-online/fpgas.online-e2e-tests

The workflow asks to run four times an hour and tests each site when no scheduled run
tested that site in the last 4 hours 30 minutes; GitHub starts it less often (see
[The browser test and its alarm](docs/browser-test.md), which has the
measurement), so tests can be many hours
apart. Each runs on one randomly chosen board per site, and
it never power-cycles or reprograms a board. The daily full run (`daily-full.yml`, #96) does, once a day at welland,
on the first idle board of `e2e/daily_boards.toml` and never on a busy one; the docs page above says how. Tests marked
`@pytest.mark.disruptive` are skipped unless `--disruptive` is given (one hook
in `tests/conftest.py`), with the reason "needs --disruptive", listed in the
pytest summary as skipped, never as passed. Two tests carry the marker: the
bitstream upload (reprograms the FPGA) and the power cycle (Reset: PoE off,
the Pi reboots, and the video is gone for minutes). The scheduled run and a plain manual
dispatch pass no `--disruptive`; tick the `disruptive` box on the "Run
workflow" form to pass it to the `shared` job. The audit has its own
`audit_disruptive` box.

What a scheduled run still does to the chosen board: it loads the index page
and the board's page and opens the page's web terminal and camera (reads);
reaches the camera by the page's own "Restart the video" and Play buttons if
the player is stuck (nothing on the Pi); types `hostname` and `uptime -p`
into the shared tmux session, which land in that shell's history and on the
screen of anyone watching; and makes an ssh login with the banner's
password, typing `hostname` and the `dpkg-query` that reads setup-pi's version, in what should be a tmux
window of its own in the same shared session (it is checked first, below). At welland it then logs in once more with `TERM=xterm-kitty`, a terminal
the Pi has no description of, which setup-pi answers with a plain bash outside tmux (`UNKNOWN_TERMINAL_FALLBACK_SITES`
in `e2e/sites.py`). At a site with IPv6 (`IPV6_SITES` in `e2e/sites.py`), from a machine
with IPv6, it makes one more such login with `-6`. Elsewhere that test is
skipped before a board is opened, and says which of the two is missing. A site
that loses its IPv6 address fails it. GitHub's hosted runners had no IPv6 when
this was written (December 2026), so the scheduled runs skip the login: run it
from a machine that has.
It does not click "Check PoE", Reset, or the upload form.

The suite does not assume it has the terminal to itself. Typing appends to
whatever is on the shell's line and Enter runs it, so before typing, in the
web terminal and after the ssh login, the suite reads the screen. The Pis'
`zprofile` (fpgas.online-setup-pi, `onpi/tmux`) is written to make each login a new
window in a shared tmux session group, which gives our login a fresh
prompt; every run checks that it did before it types, prints which window the login is in, and fails if the
window is not the login's own (the first point below, seen at ps1, #74). The guard against a visitor on the line costs nothing, so it stays. What it does, in plain terms:

- **A window the login did not make: nothing is typed at all, and the test
  fails.** Only positive evidence makes a window the login's own: setup-pi's
  join hint ("Shared session: everybody on this board sees this window ...")
  painted on tmux's status row of this connection, which tmux does only when
  the login's own new window was made; or no sign that tmux started at all
  (then the shell is the login itself). Anything else under tmux, a bar, a
  message in its place, no bar, is a window the login may have joined, where
  the shell may be another person's (seen at ps1, #74). The suite types no
  command into it, nor the guarded exit at the end, over the web terminal and
  over ssh; the board is not usable, with "the login joined a window that is
  not its own: the site's tmux does not give each login a window". No window
  of the test's is left behind, so this is not reported as one.
- **A visitor is using the terminal: nothing is typed, and the next idle
  board of the same kind is tested instead.** Only this counts as a visitor:
  text before or after the cursor on the shell's prompt row, with at most
  unremarkable output under it, which is what a half-typed or running command
  looks like. The test moves on whether the visitor is there when the board is
  chosen or arrives during the test (`tests.busy.on_an_idle_board`). "The same
  kind" is the FPGA and whether the board has a camera (`e2e.picker.kind`).
  The test skips only when no board of that kind is idle and none was found
  dead (a dead one is a failure, as ever); the skip reason names each busy
  board and quotes the screen it was judged from, and `-ra` lists it. A
  visitor arriving during the test moves it only in the tests that run their
  journey through `on_an_idle_board` (the board-page test and the three ssh
  login tests); the upload and power-cycle tests stand in only when the
  board is chosen. A run given its boards (`--boards`) never moves to another
  board: a busy named board is a skip naming it. In the audit the cell reads
  "skipped" with that reason.
- **A run that observed nothing fails.** If live tests ran and none passed
  (every one skipped), the session exits with code 6 and says "nothing
  observed"; in the workflow the step "Nothing observed" then fails, and the
  site's status page can tell that from a board fault by the step's name
  (`e2e/observed.py`).
- **The window of a login is closed when the test ends**, and a window left
  behind fails the test, with one exception: when nothing was typed only
  because a visitor's text was on the prompt row the cursor is on, in a tmux
  window, on the page's only login, and the text is not a command the test
  typed itself. That window is setup-pi's `tmux-tidy`'s to close once they
  go. It is printed ("left for setup-pi's tidy: a visitor was on the line")
  and listed in the job summary with the board's label and the time, never
  silent. Everything else fails as a window left behind: a line that cannot
  be read or reads as anything but a visitor typing, no tmux, an earlier
  login, the test's own command, a prompt-shaped line in output above the
  cursor.
- **Everything else that is not a free line fails, quoting the screen.** No
  prompt line at all (a login form, "Authentication failed.", a prompt that
  was there moments ago and is gone), and text under the prompt that is a
  closed session, an error or a system message ("Connection to ... closed",
  "Stale file handle", "Input/output error", a broadcast, a kernel line,
  "Read-only file system") or that the suite does not recognise. When in
  doubt it fails: a skip hides a broken board, a failure gets looked at.
- **A closed connection fails, whatever the screen shows.** When the web
  terminal's WebSocket has closed, the picture is what was left on a dead
  terminal, and text on its prompt line is not a visitor typing: the test
  fails, quoting the screen. Only the newest connection counts; "Reconnect the terminal"
  and navigating back forget the old one.
- **A terminal on the page with no connection seen fails, and says why.** The
  suite reads the terminal through its WebSocket on `/wssh/ws`. If the
  terminal is on the page and no socket on that path has been seen (it waits
  10 s for one once the terminal shows; at board selection, after the prompt's
  own 45 s), the test fails with "the terminal is on screen but no /wssh/ws
  socket was seen ...; has its path moved?". Before, board selection said
  "never reached a prompt" and the leave "never connected" (#70).
- **The camera is checked before the terminal**, so a busy terminal cannot
  hide a board whose picture is dead.
- **A skip never hides a failure**: if the test had already recorded evidence
  that did not hold, it fails instead of skipping.
- **The screen is read as text, not from a picture** (`e2e/screen.py`). The
  bytes the board sends over the terminal's WebSocket are played into a
  terminal emulator (pyte) at the size the page asks for, so the suite has the
  same rows and cursor position as the page's terminal, exactly. The line is
  free only when the cursor is on a prompt row, after the prompt, with nothing
  typed on that row and nothing under it but blank rows and tmux's status
  line; nothing is forgiven, as nothing is guessed (`read_text_screen` in
  `e2e/terminal.py`).
- **tmux's status line is left out of that reading.** It is the lowest row
  that holds anything, painted from the first column in one background colour
  that is not the terminal's own, over at least half the width, with nothing
  after it. It is not always the last row, nor the whole width: until the
  page's resize reaches tmux, its bar is a row or more above the bottom.
  The output of a command the test typed is still read three ways: the
  WebSocket's frames, the clipboard after a copy, and OCR of a screenshot
  with the cursor blanked out first. The first two must show it, and the
  screenshot must show it or read like the first (`e2e/terminal.py`).

What still fails by design, and why. The rule is "when in doubt, fail": a skip
hides a broken board and a failure gets looked at. So these fail and do not
skip: a full-screen program (a REPL, `less`, `htop`) or a wrapped prompt, where
no prompt row is on screen; text under an empty prompt the suite does not
recognise; and a visitor's command whose output under the typed line contains
an error pattern ("error", "failed", "Permission denied", ...). Each login
should get its own tmux window, so these should be rare; if one recurs on a
board, look at the screen quoted in the failure.

**A board that is skipped as busy on every scheduled run needs a look**: a
suite that always skips tests nothing (a run in which every live test skips
fails at its step "Nothing observed"). Read the screen quoted in the skip
reason (it is in the job log and the `-ra` summary): it is either a real
long-running command, or a prompt this suite misreads.

The design accepts a spurious skip or failure but not a typed command. A visitor who starts typing
in the few milliseconds between the look and the keystrokes is not detected.

## Alarm issues

A second workflow, `alarm.yml`, runs every hour on its own cron, and also when a
run of `e2e.yml` or `daily-full.yml` on `main` completes (#87), and keeps
these issues in this repository true (`e2e/run_alarm.py`, #33, #66):

| Issue title | Open while | Closed when |
|---|---|---|
| `welland: the browser test failed` | the newest run that tested welland failed there | a run passes at welland |
| `ps1: the browser test failed` | the same for ps1 | a run passes at ps1 |
| `welland: not tested for 24 hours` | no run in 24 hours tested welland, and a deploy hold kept it from being tested in at least one | a run tests welland |
| `ps1: not tested for 24 hours` | the same for ps1 | a run tests ps1 |
| `no scheduled browser test has started for 24 hours` | the newest scheduled run of `e2e.yml` is older than that | a scheduled run starts |
| `daily full run: failed` | the newest run of `daily-full.yml` that tested a board failed, or a fault stopped it before the suite ran | a daily run passes |
| `daily full run: not tested for 48 hours` | no run of `daily-full.yml` in 48 hours tested a board, whatever the cause | a daily run tests a board |

Only runs of `main` count. Each site's result is its own job in the newest
run that tested the site, so one site failing does not hide a failure at the
other or keep its issue open. A hand-dispatched run counts like a scheduled
one: a run on one chosen board that passes closes that site's issue. A run
that broke before testing (failed unit tests, a failed plan job, a workflow
that did not start) counts as a failure at every site. A scheduled run that
skips its tests (within 4 h 30 min of the last scheduled test of each site) counts as a start,
not as a pass. A site the plan finds held by a deploy (below) gives no result: its
issue is neither opened nor closed. A site whose hold could not be read is a failure at that site only, and its issue
says that the site was not tested because its hold could not be read, not that it failed its test (#68). An open issue gets at most one comment a day per reason, and
an alarm that fires again reopens its old issue. ps1 is run by its own
operator; its issue records what the test sees there.

24 hours, not less, because GitHub started the schedule, then two-hourly, far
less often: of the 99 gaps between scheduled runs from 5 Nov to 16 Dec 2026, 82
were over 6 hours, 18 over 12 and 2 over 24. The alarm is for a schedule
that has died, not for one that is late.

The same workflow also runs the docs check (`scripts/docs_drift.py`, issue 124), as the unit workflow (`unit.yml`)
does on every pull request and push to main: its job `docs-drift` fails, with
the diff, when the visitor's Acorn load page has moved on from the copy the recipe is pinned to
(`tests/unit/data/acorn-load-docs.txt`), or when a page no longer says a sentence the code quotes
(`e2e/docquotes.py`). Re-vendor with `scripts/docs_drift.py --write` and bring the recipe to agree; a quote that
is gone is reworded or dropped by hand.

To see what it would do without changing any issue:

    GITHUB_REPOSITORY=fpgas-online/fpgas.online-e2e-tests uv run python -m e2e.run_alarm --dry-run

What it cannot catch: GitHub stopping every schedule in this repository,
the alarm's own included (the 60-day rule above turns both off). Only a check
from outside this repository would, and that needs a credential that can
write issues here.

## While a deploy is in progress

A deploy restarts a site's boards, and a test there would fail on boards that are restarting. The site says when a
deploy is in progress at `/fleet/deploy-hold.json` (fpgas.online-site #277), derived from the boards' root as the
fleet watchdog reads it. The plan job reads it for each site (`e2e/deploy_hold.py`, #66):

- **held**: the site is not tested in this run. The job `When a deploy holds a site: not tested (<site>)` says why
  and until when. If every site is held, the run is not due.
- **not held**, or **404** (a site without the feature, such as ps1): tested.
- **anything else** (state `unknown`, an error, no answer, a document that is not the hold's): the site is not
  tested, and the job `When a site's deploy hold cannot be read: not tested (<site>)` fails for it, its step naming
  what the hold's address answered. The other site is still tested (#68). A hold that cannot be read is never "not
  held". If no site can be tested, the run tests nothing, and fails.

A deploy can start while the suite runs. A live test that fails then re-reads the hold
(`e2e/hold_plugin.py`): if the site is held now, the failure is a skip with the hold's text; if not, or if the hold
cannot be read, the failure stands. That hold was not seen by the plan, so it is not "no result": when every live
test ends so, the job fails at its step "Nothing observed", and the site's alarm issue says "not a board fault". A
dispatch with `ignore_deploy_hold` tests a held site anyway and keeps its failures, for a canary run during a deploy
(`--deploy-hold ignore` on the command line). A dispatch with `simulate_hold_at` set to a site holds that site without
reading its hold: nothing is tested there, its held job's step begins `<site>: SIMULATED hold, no deploy is in progress`, and
the untested alarm does not count it. It shows the held path on GitHub without a deploy and without touching a board.
The run is named `e2e (SIMULATED deploy hold at <site>)`. The plan refuses it on a scheduled run, with
`ignore_deploy_hold`, and for a site the run does not test. `simulate_unreadable_hold_at` does the same for a hold that
cannot be read: that site's unreadable job fails, its step begins `<site>: SIMULATED unreadable deploy hold`, the run is named
`e2e (SIMULATED unreadable deploy hold at <site>)`, the other site is tested, and the alarm counts the simulated site
as no result. The two simulations cannot be asked for together.

## Auditing a whole site

    xvfb-run -a uv run pytest tests/audit --site ps1 -s               # changes nothing on the boards
    xvfb-run -a uv run pytest tests/audit --site ps1 -s --disruptive --boards LABEL  # also uploads and power-cycles

Where a test picks one board and stops at the first thing wrong, the audit
visits every board the index lists and runs the same journeys on each,
producing one row per board:

    ### ps1: 9 boards, audited 2026-09-14T04:10:22Z   (illustrative hostnames)
    board  page  camera             terminal  poe status  ssh   upload  power cycle
    HOST2  ok    FAIL               FAIL      ok (on)     FAIL  FAIL    FAIL
    HOST7  ok    ok (reset needed)  ok        ok (on)     ok    FAIL    ok
    ...

    why:
      pi2 camera: ...

The table is printed at the end, written to `<output>/audit-<site>.md`, and
on GitHub appended to the job summary. A cell passes only if every
observation in that journey held; the reasons under the table quote what was
seen. The test fails if any cell failed.

These are public boards that other people may be using, so the upload and the
power cycle (which reprograms the FPGA, cuts PoE and drops the video for
minutes) run only with `--disruptive`; without it those two cells read
"skipped" and the reason ("needs --disruptive") is listed under the table.
`--quick` is still accepted and changes nothing: leaving them out is the
default now. The audit is not on the schedule (its job runs only when dispatched): run it from the
Actions page with the "audit" box ticked (and "audit_disruptive" as well to
include the upload and power cycle), or by hand. `--boards
LABEL,LABEL` (the labels on the hardware) narrows it; see "Which boards a run
may touch". A board with no way to load a design from here shows "skipped" in the upload column: one whose FPGA type has
no bitstream in this repo, unless it is an Acorn CLE-215+, which the Acorn recipe loads (`e2e/journeys.py`
`can_upload`).

## Which boards a run may touch

- A board with a camera is picked before one without. The pages show a video
  player for every board, so the suite reads the site's registry for programs
  (`/fleet/registry.json`), whose `cameras` for each host is what its newest
  registration lists. A list with cameras is a camera, an empty list is none,
  and null or an unreadable registry is "not known" and treated as a camera. A board with no camera is tested for
  the page, the web terminal and ssh, its camera step reads "no camera on this
  board", and it is picked only when no board with a camera passes or when
  `--boards` names it. A camera that is listed but whose feed never goes live still fails. The
  run prints which board it picked and why, next to the seed.

- `--boards LABEL[,LABEL...]` restricts the whole run to the machines with
  those labels: a board's (`acorn-sycamore 0x0058cc8664b04854`) or its Pi's
  (`Pi 5 2 GB a01e40441f959c20`). A hostname is a switch port, and another Pi
  can take it, so each label is looked up in the site's `/fleet/registry.json`
  when the run starts, and the run prints where it found it, with the time it
  read it (#62). A label that matches no machine, more than one, or only one
  the registry marks missing stops the run before any test starts, naming it;
  so does a machine at a hostname another present machine also claims, or at
  none. A hostname is still accepted, but only for a machine the registry lists
  there, and its label is printed beside it. Before a named board's page is
  opened, the label the registry gives its hostname then must still be the one
  found at the start, and before each disruptive action the machine there must
  still have the serial found at the start; otherwise the board is refused,
  saying what changed. The run's messages name a board by its label first, the
  hostname after it. The audit audits only them; the
  shared tests choose only among the named boards that the site lists, and
  fail, naming them, if it lists none. With `--boards` no test opens any other
  board's page.
- `--disruptive` (the bitstream upload and the power cycle) never chooses a
  board: it needs `--boards`, and without it the run is refused before any
  test starts. Nothing disruptive runs on a board you did not name.
- Some devices must never be disrupted, even when named. They are listed in
  `e2e/protected_boards.toml` by the Pi's serial number, with the label name
  and the reason, never by port or hostname. At run time the serial is looked
  up against the site's public registry (`/fleet/registry.json`), so a protected device is
  recognised under whatever hostname it has that day. A disruptive action on a
  protected device is refused with a failure naming its label and reason; in
  the audit its upload and power cycle cells fail with the same words.
- The registry is read afresh immediately before each disruptive action (one
  GET), not once per run, so a device that changed hostname since the run began
  is judged by what it is now. If it cannot be read, or a named board is not
  in it, its identity is unknown, and the disruptive action fails rather than
  going ahead.
- Tests that only do what a visitor does are unaffected by the protected list.

## How it decides something works

A **claim** is what the site says about itself: a line in the status log box, a
success page. A test may assert on a claim, because "does the status box work"
is itself a feature under test -- but it may never *pass* on claims alone,
because a claim can lie.

**Ground truth** is what is observable outside the web application: the camera
picture, the Pi's own uptime, a file that really exists on the Pi, an ssh
server that really answers.

This is enforced, not merely encouraged: a test that finishes without recording
any ground truth fails, unless it is marked `@pytest.mark.claim_only` with a
reason no stronger evidence is possible.

## Known failures

`e2e/known_failures.py` is a small table of (site, test) pairs that are known to
fail on that site, each with the issue that tracks it. Each entry is applied as a
strict expected failure, for one kind of failure only (named by the entry's exception), so any
other failure of the same test still fails the run, and so
does the test starting to pass: that is the cue to remove the entry. The entry is
removed when the linked issue is fixed. The table is empty at present. The audit is not affected: it reports
the failure and its reason as it always did.

## What it tests

See [The browser test and its alarm](docs/browser-test.md) for what the scheduled test checks, how often it runs and what
its alarm issues mean, and [docs/ROADMAP.md](docs/ROADMAP.md) for the plan.

These tests run against the **live production** service. Without
`--disruptive` their side effects are the small ones listed under "What runs
on the schedule"; with it, a board gets power-cycled and an FPGA gets
reprogrammed, so it is used by hand, and once a day by the daily full run, which names its board
(`daily-full.yml`). A `tests/shared` run given no `--boards` picks one board at random per site (the audit visits every
board); a `--disruptive` run is always given its boards.

## Licence

Apache 2.0
