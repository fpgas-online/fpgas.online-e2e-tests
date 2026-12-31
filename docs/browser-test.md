---
type: explanation
owner: fpgas.online-e2e-tests maintainers
reader: a developer or site admin who wants to know what the automatic browser test checks and what its alarm means
review: 2027-01-17
---

# The browser test and its alarm

This page says what the automatic browser test checks at each site, how often it really runs, and what opens and
closes its alarm issues. It also lists what the test does not check. How to run the suite and how it avoids
disturbing visitors are in the [README](../README.md); the planned tests are in the [roadmap](ROADMAP.md).

## What is tested

The suite is `tests/shared`. It runs once per site, against `welland` and `ps1`, the two sites in `e2e/sites.py`. At
each site it opens the index page, picks one board at random, and drives its page in Google Chrome as a visitor would. A
board with a camera is picked before one without.

On the picked board the scheduled run does six things at welland, and the first four at ps1:

- It opens the board's page and waits for the camera: a live picture, shown by the burned-in clock advancing. If the
  player is stuck, it presses the player's Play button if the player shows one, and then, if there is still no
  picture, the page's "Restart the video" button (`e2e/camera.py`).
- It measures the camera and the web terminal: each must be at least 300 px high in a 1280 by 900 window.
- It types `hostname` and `uptime -p` into the web terminal. The first answer must name the board the page says it is,
  on a line of its own. Each answer is read three ways: the bytes the terminal's WebSocket carried, a copy through the
  clipboard, and OCR of the screen. The first two must show it, and the screen must show it or read like the first.
- It logs in with the ssh command the page prints, using the password from the login banner, and runs `hostname`.
  The answer must name the same board. Its ssh sends `xterm-256color`, the terminal type an ordinary terminal sends.
  So the login gets a window of its own in the shared tmux session, as a visitor's does. Until fpgas.online-e2e-tests
  PR 123 (26 Dec 2026), it sent no terminal type and got a plain shell (issue 122 there). The run's log shows the lines
  the Pi printed before tmux started. It also shows the version of setup-pi on the board, which the same login reads
  with `dpkg-query`. At welland it then logs in once more with `TERM=xterm-kitty`, kitty's terminal type, which the Pi
  has no description of; at ps1 that login is skipped, as ps1's setup-pi version is not known. setup-pi must print
  "This machine does not know the terminal 'xterm-kitty', so you are not in the shared tmux session." and give the
  login a plain bash outside tmux, the fallback for such a terminal.
- At welland, it reads the line under the board page's title. That line must be the one the site writes for an offered board whose
  boot check passed: "Passed its boot check …, and has been running since." The line could instead say the board is
  restarting, is offline, or is not offered, that the site could not read the board's state, or that its boot check has
  just finished, or match none of the site's wordings. Each of those fails, and the failure
  names where in the site's code each wording was taken from (`e2e/pagestate.py`,
  [fpgas.online-e2e-tests issue 91](https://github.com/fpgas-online/fpgas.online-e2e-tests/issues/91)).
- It keeps the page open until the status log's socket has sent its first heartbeat and the site has answered it with
  the same number. The page sends one 25 s after the socket opens. The socket must not have closed, and the log must not
  say it lost the site. This wait overlaps the steps above, so it adds little: 2.5 s in run 51582748739 on 24 Dec 2026.
  When the site never answers, the test stops waiting 37 s after the socket opened, and fails.
  These two are checked only at the sites in `PAGE_STATE_SITES` (`e2e/sites.py`). ps1's board pages are older and have
  no such line. A page at another site that does have the line fails, so that its site is added rather than left
  unchecked.

The test types only into a tmux window its own login made, which it knows from setup-pi's join hint on tmux's status
row, or into a login where tmux never started, whose shell is its own. A login that joined a window someone else made
types nothing and fails
([fpgas.online-e2e-tests issue 74](https://github.com/fpgas-online/fpgas.online-e2e-tests/issues/74)). So does a
terminal that is on the page but whose connection was never seen
(fpgas.online-e2e-tests issue 70). What tmux paints
on its own row, its bar or that hint, is never read as part of a command's echo or answer
([fpgas.online-e2e-tests issue 59](https://github.com/fpgas-online/fpgas.online-e2e-tests/issues/59)). When the test
ends, it closes its own window. A page that logged in more than once, as after a Reset, passes only if tmux's bar then
lists the help window alone: every login's window is in one session group, so the bar shows any that is left
(fpgas.online-e2e-tests issue 94).

A site passes when every one of these holds. A test never passes on what the page says about itself alone: it must also
record something observed outside the web application, such as the camera picture or the Pi's own answer. A visitor
typing in the shared terminal is not a fault: nothing is typed, and the test moves to the next idle board of the same
kind. It skips only when no such board is idle and none was found dead, naming each busy board and quoting the screen it
saw. A run that then has not one live test passed does not count as a pass: the job fails at its step "Nothing
observed", which the site's status page can tell apart from a board fault
([fpgas.online-e2e-tests issue 56](https://github.com/fpgas-online/fpgas.online-e2e-tests/issues/56)).

## How often it runs

The schedule asks for a run four times an hour, at minutes 7, 22, 37 and 52. A scheduled run tests a site only if no
scheduled run that tested that site started in the last 4 hours 30 minutes; a run dispatched by hand always tests, and
does not count for that rule. Each site has its own clock: a site counts as tested when its own job ran, whether it
passed or failed. A site that a deploy held, or whose job was cancelled while it waited, was not tested, so the next
scheduled run tests it, and the other site's test does not reset it. A site that fails every time is still tested once
in 4 hours 30 minutes, no more (fpgas.online-e2e-tests issue 121). One scheduled run goes at a time, so two slots that start together cannot both test. A slot that starts while
another scheduled run is under way waits. GitHub keeps one waiting run and cancels an older one, which shows as
cancelled in the run list and tested nothing. A run that does not test still ends as success in the run list. Its job
"When not due: nothing tested" runs, and its summary says why. A scheduled run's name says that it tests only when due
([fpgas.online-e2e-tests issue 55](https://github.com/fpgas-online/fpgas.online-e2e-tests/issues/55)). GitHub starts far
fewer scheduled runs than that asks for. Until 25 Dec 2026 the schedule was every two hours with a 5-hour rule, and with
the drops a scheduled run that started 4 hours after the last scheduled run that tested was turned away. The gap between
scheduled runs that tested then grew to nearly twice the rule: 8 h 54 min on 24 to 25 Dec 2026, UTC. More slots make a
start soon after the window ends likelier (fpgas.online-e2e-tests issue 87).

A site where a deploy is in progress is not tested: the plan job reads the site's `/fleet/deploy-hold.json` and drops a
held site, and its job `When a deploy holds a site: not tested (<site>)` says why, where `<site>` is the site's name. A
hold that cannot be read is never "not held": that site is not tested, and its own job `When a site's deploy hold cannot
be read: not tested (<site>)` fails, while the other site is tested. That failure is the site's result, as a failed
test is, so the hold is read again at the next due run, not at every slot. The alarm counts it at that site only, and its
issue says the hold could not be read
([fpgas.online-e2e-tests issue 68](https://github.com/fpgas-online/fpgas.online-e2e-tests/issues/68)). A site without
the hold (404, ps1 today) is tested. A test that fails after a deploy has begun is a skip with the hold's text; when
every test ends so, the job fails at "Nothing observed", which the alarm marks as not a board fault
([fpgas.online-e2e-tests issue 66](https://github.com/fpgas-online/fpgas.online-e2e-tests/issues/66)).

Measured on 17 Dec 2026 from the Actions API, over the scheduled runs from 5 Nov to 16 Dec 2026: the median gap
between runs was 8.9 hours, and GitHub started about 2.4 of the 12 daily slots. The gaps over 24 hours were 25.3 and 34.8
hours. The table and the method are in
[fpgas.online-e2e-tests issue 38: GitHub starts the two-hourly schedule about 2.4 times a day, so the browser test runs about every 9 hours, not 6](https://github.com/fpgas-online/fpgas.online-e2e-tests/issues/38).

Measured again on 24 Dec 2026, from the scheduled runs the Actions API lists, first to last run (UTC):

| Workflow | Schedule | Scheduled runs | Slots in that time | Median gap | Longest gap |
|---|---|---|---|---|---|
| `e2e` | every 2 hours | 60, 28 Nov 12:51 to 23 Dec 08:19 | about 298 | 8.0 hours | 34.8 hours |
| `alarm` | hourly, at minute 41 | 29, 17 Dec 01:01 to 23 Dec 14:18 | about 157 | 5.4 hours | 9.9 hours |

So GitHub starts about one slot in five of each, and the alarm's own schedule drops as often as the one it watches.
GitHub says a scheduled run "can be delayed during periods of high loads" and that "some queued jobs may be dropped";
fpgas.online-e2e-tests is active, so GitHub's 60-day inactivity rule does not apply. The measurement, and a proposal for
a check that does not use GitHub's scheduler, are in
[fpgas.online-e2e-tests issue 87: GitHub drops most schedule slots, and the alarm runs on the same scheduler](https://github.com/fpgas-online/fpgas.online-e2e-tests/issues/87).

## The daily full run

Once a day a third workflow, `daily-full.yml`, runs the whole suite at welland with the two tests the scheduled `e2e`
run skips: the Reset, which cuts the power for 9 to 20 s and leaves the board gone about two minutes, and an Acorn load,
`load.md`'s volatile load and never the flash (fpgas.online-e2e-tests issue 96). Nothing else on a schedule tests
them: a site change of 12 Dec 2026 broke the Reset test, and nothing noticed until a run by hand on 24 Dec.

- **Which board.** The first idle one of the list in `e2e/daily_boards.toml`, by label, in this order:
  acorn-olive 0x0054e48664b04854, acorn-willow 0x0054b48664b04854, acorn-linden 0x0044a48664b0485c and
  acorn-sycamore 0x0058cc8664b04854. At most one of them is disrupted a day. Only Acorn hosts at welland are on it:
  never a protected board, a Tiny Tapeout board, the Fomu, or an Arty or NeTV2 host. A unit test holds the list to
  that.
- **A visitor first.** Before it runs anything on a board, the run asks whether someone is using it, by the same
  definition as the agents' tool (`e2e/inuse.py`, fpgas.online-e2e-tests issue 145). It runs the tool's own script,
  vendored byte for byte as `e2e/data/in_use.sh`, over the visitor's ssh login, as a plain command with no terminal,
  and judges its output by the tool's rules. Any of these means in use: a tmux client active in the last 300 s, an
  ssh terminal used in that time, a change in `~/Uploads` in that time, a command running for another login, or a
  program running in a tmux window. A check that could not be made means
  unknown, and unknown counts as in use. A board in use is passed over, never Reset, and the summary names it with
  the kind and age of what decided it, nothing of the visitor's. If no board is idle, the day is not tested:
  `not tested: every board of the list in use`. The suite's own check of the terminal still applies after that. A
  board that is absent from welland's registry stops the run: absent is not idle. The script cannot see someone who
  only watches the page or the camera.
  Since the tool's fpgas.online-mcp PR 53 the script leaves setup-pi's help window out of the ssh terminals: the
  pane a login makes after a boot, which tmux records as a terminal. It then prints a line saying so. That line
  decides nothing; the summary shows it beside the verdict, in brackets, with only the count of panes:
  `[left out of ssh terminals: setup-pi's help window, 1 pane]`.
- **And again just before each press.** A visitor can come in the minutes between that first check and a press, so
  each press asks again, immediately before it (`e2e/presscheck.py`, fpgas.online-e2e-tests issue 146): the Reset's
  click, the load's first step (before anything is typed) and its detach, and the plain upload of a board that is not
  an Acorn. Idle: the press is made. In use or unknown: it is not, and the test skips
  `in use by a visitor before the <press>: <verdict>`, as for a visitor at the terminal, so the daily run treats it
  the same way. A Reset refused this way records none of the claims that place the power cut (below): with no
  press there is no cut, and those claims would turn the skip into a failure (daily full run 52645716661). Once the
  click may have been made, they are always recorded, so a Reset with its cut unread still fails. A load refused at
  its detach still deletes the file it uploaded. What the run itself did on the board
  is left out only by what the agents' tool defines, never by a rule of the run's own:
  - its web terminal, by the tool's nonce (fpgas.online-mcp PR 54): the run types a fresh one on its own pane, and
    the script leaves that terminal out only when everything about it agrees;
  - its own changes to `~/Uploads`, by the tool's own-window rule (fpgas.online-mcp issues 58 and 61,
    fpgas.online-e2e-tests issue 154). The run makes two: its upload (from just before the POST to the site's answer)
    and the delete of that file afterwards (from just before the `rm` to its prompt back). It states each to every
    later check as its own window, oldest first. The script lists the age of every change in `~/Uploads` in the last
    300 s, and the check takes them as the run's only when every one is inside one of those windows, within 5 s either
    side. Any other change, older, younger or in between, by anyone, reads in use, and so does any doubt about the list
    (none, `?`, cut, two, or one that disagrees with the newest change). Before the run has changed anything, nothing
    is stated and every change counts. Windows the tool would refuse fail the test before anything is typed: one longer
    than 120 s, ending before it starts or in the future, or starting before the run began; windows out of order or
    overlapping; more than 4; or windows that together cover more than 120 s, counting 10 s for each after the first.
    A visitor's change inside one of the run's own windows (the upload's request, the delete's command) cannot be told
    from the run's; each check's line gives the windows.
    `scripts/inuse_drift.py` holds this rule, the unknown markers and the verdict's patterns to the tool's own source
    lines; when the tool's script moves, its parser is read again.
- **What the summary says of each press.** Each check before a press is a line, just before that press's own line
  with its time:
  `<label>: checked: <board>: before the Reset: in use? idle (checked …) [your upload windows at the check: 1:
  285-301 s ago (±5 s); 2: 82-86 s ago (±5 s)] [left out as yours: ~/Uploads change(s) 84 s ago: window 2, 290 s ago:
  window 1, each inside one of your upload windows] [left out as ours: the run's web terminal]`, the first two
  brackets in the tool's words. With one window (before the detach, only the upload) they read `[your upload window
  at the check: 49-64 s ago (±5 s)] [left out as yours: ~/Uploads change(s) 52 s ago, inside your upload window]`.
  Before any change of the run's, the line ends `[~/Uploads: no change of the run's to state, so every change
  counts]`. A change outside the windows is said, with its age only: `in use (checked …): ~/Uploads change, 84 s ago;
  ~/Uploads change(s) 180 s ago are outside your upload windows`.
  When the script did not leave the run's terminal out, it says why, and that is passed on word for word, in
  brackets: `[yours: nothing left out (its session has 2 clients)]`. That is how a refusal caused by the run's own
  leftover (a window kept after a failed command, or two clients during a reconnect) is told from a visitor; the run
  adds no judgement of its own.
- **What counts as tested.** The first board not passed over decides, and no board after it is run. The day passes
  only when both the Reset and the load ran and passed there. If either skipped because a visitor came or a deploy
  began, or every board had a visitor, the job's step `The Reset and the load did not both run: not tested` says so.
  A skip for any other reason fails the day.
- **A card off the bus at the start.** A visitor's own design loaded on an Acorn takes the card off the PCIe bus
  until the next Reset, and the load's check before it then finds no card and skips. The suite runs the load
  before the Reset, so when that skip is all that kept the day from passing, and the Reset passed, the load is run
  once more on the same board, on the card the Reset brought back; the Reset is not repeated. The summary says
  `card absent at start: Reset first`, and the second load's result is the day's (fpgas.online-e2e-tests issue
  143). The in-use check is asked again before that load, every 30 s for up to 360 s, and the load runs at the
  first read of idle (fpgas.online-e2e-tests issue 146). Just after a Reset the board can read in use for a few
  minutes with nobody on it: the first login after boot, the Reset test's own, makes tmux's help window, which reads
  as an ssh terminal for 5 minutes (fpgas.online-mcp issue 36). Each check is a login with no terminal, so it cannot
  keep the board in use itself. A visitor who logs in during those minutes still stops the load, as nothing is
  taken for ours. If no check reads idle, the day is not tested, and the summary lists every check and the last
  one's deciding kind.
- **When.** At 18:17 UTC, 04:47 in Adelaide in summer: a quiet hour at welland, so that a visitor is least likely to
  meet the board gone. Not on the hour, where GitHub drops most slots.
- **Apart from the scheduled `e2e` run.** It is its own workflow, so its failure never turns an `e2e` run red, and the
  site's `/management/` page and the `e2e` alarms below do not read it. It shares their lock on welland's boards, so it
  never runs beside a run by hand, an audit or the scheduled run there: one waits for the other. GitHub keeps one
  waiting run per lock, so a third queued meanwhile cancels the waiting one, in either workflow.
- **A deploy.** Welland's deploy hold is read as in `e2e` when the run starts: held, nothing is tested; unreadable, the
  job fails. The suite reads it again just before each Reset and each load, as it does for every run that obeys the
  hold, and refuses while a deploy is in progress or the hold cannot be read. Nothing in it names or reaches the other
  site.

## What opens and closes an alarm

A second workflow, `alarm.yml`, keeps these issues true. It runs on its own hourly cron, and also as soon as a run
of `e2e.yml` or `daily-full.yml` on `main` completes, since GitHub drops most hourly slots (fpgas.online-e2e-tests
issue 87). The cron is what catches a run that never started. It reads the runs of
`e2e.yml` on `main`, and for its last two rows those of `daily-full.yml`; runs of other branches never count. The
48-hour alarm is quiet in the daily workflow's first 48 hours.

| Issue title | Opens when | Closes when |
|---|---|---|
| `welland: the browser test failed` | the newest finished run that tested welland failed there | a run passes at welland |
| `ps1: the browser test failed` | the newest finished run that tested ps1 failed there | a run passes at ps1 |
| `welland: not tested for 24 hours` | no run in 24 hours tested welland, and a deploy hold kept it from being tested in at least one | a run tests welland |
| `ps1: not tested for 24 hours` | the same for ps1 | a run tests ps1 |
| `no scheduled browser test has started for 24 hours` | the newest scheduled run is more than 24 hours old, or there is none | a scheduled run starts |
| `daily full run: failed` | the newest daily run that tested a board failed, or a fault stopped it before the suite ran | a daily run passes |
| `daily full run: not tested for 48 hours` | no daily run in 48 hours either tested a board or failed through a fault before it could (a failed plan, an unreadable hold, a startup failure), whatever the cause: no run started, a hold, every board busy | a daily run tests a board, or fails through such a fault before the suite, which `daily full run: failed` then reports |

A run tested a site when its job `shared (<site>)`, or a dispatched audit's job `audit (<site>)`, ran there
(`SITE_JOBS` in `e2e/run_alarm.py`). Each site is judged by its own job in the newest run that tested it, so one site failing neither hides nor keeps open
the other's issue. A run that broke before testing, with failed unit tests or a failed plan job, counts as a failure
at every site. A run that tested a site and passed closes that site's issue, whether it was scheduled or started by
hand. A site the plan found held by a deploy gives no result: its issue is neither opened nor closed.

An open site issue gets at most one comment a day for the same reason; the stale-schedule issue gets one when the newest scheduled run changes. An alarm that fires again reopens its old issue
and adds a comment. The `ps1` issue says that site has its own operator and that the issue only records what the test
sees. The stale-schedule threshold is 24 hours because GitHub's gaps are often longer than 12; the alarm is for a schedule
that has died, not one that is late. Why it was built:
[fpgas.online-e2e-tests issue 33: no scheduled run started for 26 hours and nothing told anyone](https://github.com/fpgas-online/fpgas.online-e2e-tests/issues/33).

An example of an open alarm is
[fpgas.online-e2e-tests issue 40: the browser test failed at ps1 in the run of 16 Dec 2026](https://github.com/fpgas-online/fpgas.online-e2e-tests/issues/40).

## What a run writes and keeps

- **Boards by label.** The run's messages name a board by its label first, then the hostname where it is now, as
  `<label> at <hostname>`; a board with no label in the registry is named by its hostname alone.
- **No addresses.** Text from a board or a page that a message quotes, a screen or an error, has every IPv4, IPv6 and
  MAC address replaced by `<address>` before it is cut or written. A unit test fails if any tracked file of
  fpgas.online-e2e-tests carries an address outside the documentation ranges
  ([fpgas.online-e2e-tests issue 79](https://github.com/fpgas-online/fpgas.online-e2e-tests/issues/79)).
- **Pictures only of failures.** Screenshots, videos and traces are kept only for a test that failed, and are uploaded
  only when the job failed or was cancelled. They are kept 3 days, and everything an audit uploads 14
  ([fpgas.online-e2e-tests issue 83](https://github.com/fpgas-online/fpgas.online-e2e-tests/issues/83)). A run that
  passes uploads nothing. Each board page is recorded as well as the page that picks the board, beside its
  screenshot: its own video, and in a disruptive test (the Reset, the load) its trace too. A trace stores every
  video segment the page fetched (the index page's was 270 MB in one Reset, against 8.5 MB of video), so a board
  page's is kept only where it explains what a failure did (fpgas.online-e2e-tests issue 104). A failure is
  uploaded in full once: while that full upload is kept, a later run in which every failed test fails the same way
  uploads its screenshots only, and its job summary names, for each failed test, the board and the run that holds
  the full recording. "The same way" is the same site, the same test and the same reason, whichever board; a
  disruptive run, a cancelled run and any fault in this check upload in full (fpgas.online-e2e-tests issue 40).
- **Every camera reading of the Reset.** While the Reset test waits for the picture to stop, it prints each reading
  as it takes it: the time, the clock read, which player showed it (WHEP or HLS) and how much of the clock changed
  since the reading before from the same player (none for the first reading after the page changes player). While
  the page's camera-lost box covers the picture, a reading is the box's words and each player's count of decoded
  frames. Its result lists all of them, passed or failed, and so does the wait for the picture to come back
  (fpgas.online-e2e-tests issue 104).

## Who is told

The alarm opens an issue and sets nothing else: no assignee, no label, no mention. Whoever watches the repository
fpgas-online/fpgas.online-e2e-tests on GitHub gets GitHub's usual notification for a new issue or comment. Each
site's `/management/` page also shows "Browser test: stopped" when the newest result it reads is older than 24 hours.
That is the threshold of the three 24-hour alarms in the table above. Of the gaps above, only the longest two (25.3 and
34.8 hours) were that long.

## Running it by hand

- In GitHub, open the Actions tab, pick the `e2e` workflow and use "Run workflow". A dispatched run always tests,
  unless a deploy holds every site it asks for, or no site's hold can be read.
  Its inputs choose the site, the boards (`boards`: their labels, a board's or its Pi's, as on the hardware), the
  seed, and an audit of every board. `ignore_deploy_hold` tests
  a site even while a deploy is in progress there, and keeps its failures: for a canary run during a deploy.
  `simulate_hold_at` treats one site as held without reading its hold, so the run shows the held job for it and
  tests nothing there; the job's step says "SIMULATED", and the alarm does not count it as a real hold.
  `simulate_unreadable_hold_at` likewise treats one site's hold as unreadable without reading it: that site's job
  fails, marked "SIMULATED", the other site is tested, and the alarm counts the simulated site as no result.
- Nothing starts the `daily full run` workflow after a site deploy: this repository does not know of deploys. It
  runs on its schedule, and can be dispatched by hand.
- On a machine with Chrome and a display: `xvfb-run -a uv run pytest tests/shared --site welland`. The README has
  the packages to install.
- To see what the alarm would do without changing any issue, with `gh` logged in:
  `GITHUB_REPOSITORY=fpgas-online/fpgas.online-e2e-tests uv run python -m e2e.run_alarm --dry-run`.
  Its report, in the log and the step summary, ends with the requests it made to GitHub's API: `GitHub API requests
  this run: N (R reads, W writes; each page of a list counted)` (fpgas.online-e2e-tests issue 161).

Run the suite only by hand against a site you may test: it uses the live boards that visitors share.

## What nothing tests

The upload and the Reset below are run by the daily full run, above, once a day when a listed board is idle and no
deploy holds welland, and by nothing else.

- **Upload and load of a design.** `test_bitstream_upload.py` exists but carries the `disruptive` marker, so it is
  skipped unless `--disruptive` is given with named boards. The scheduled `e2e` workflow never passes it; the daily full
  run does, on one board a day (above).
- **The Reset button.** `test_power_cycle.py` is also marked `disruptive` and is skipped the same way, except in the
  daily full run. When it runs, it checks, in order:
  - that the camera is live and the Pi's uptime can be read, before the press;
  - that the status box reports the switch;
  - the gateway's two lines in the pressing page's own log, the off and then the on, "by the Reset" or by the switch
    poller. The poller's on ends the Reset, but it comes 15 s after the on was due, so its off time fails the 9 to 20 s
    check below on purpose;
  - that every state line read is in one of the site's wordings;
  - that the power stayed off 9 to 20 s by the gateway's times;
  - that the state line gives the same cut and on times as the gateway, to the second;
  - at welland, when the low-latency view had a picture before the press, that the page puts its camera-lost box over
    the picture within 7 s after the end of the cut's second, saying the last picture came within 2 s of the cut, and
    the gateway's cut time when it gives one (fpgas.online-site issue 333). At a Reset the gateway's power-off line
    draws it at once (within about 0.4 s of the cut in runs 51671988792 and 51675285474); 7 s covers a page that only
    sees the frames stop, which took 5.1 to 5.4 s in simulated losses in real Chrome on 24 Dec 2026, UTC;
  - that the camera stops sending, so the power really went: the clock stays at one value, no more than 2 s after
    the cut, for five readings running, whichever player shows it, with its pixels still; or the page's camera-lost
    box covers it and no player decodes a frame for five readings, the last clock before it no more than 2 s after
    the cut. A frozen frame misread past that, every reading alike, is not seen as a stop, so the check fails;
  - that the picture comes back: a clock after the cut that advances on one player, not merely the box going away;
  - that the picture never shows, in two readings running, a clock more than 15 s older than one it had already shown
    and confirmed by the next reading, from the gateway's on line until it is back: old video replayed as live (38 s
    old in fpgas.online-site issue 333) fails this, on any site whose page still does it, while a fall-back to the
    slower view after a lost picture does not: up to about 12 s behind the camera (7 to 12 s in five simulated losses
    in real Chrome on 24 Dec 2026, UTC; 3 to 4 s after the one real Reset of run 51671988792)
    (fpgas.online-e2e-tests issue 104);
  - that the status log reports the Pi's ssh server back with the Pi's own line, `piview: ssh-up`. A site whose pages
    are older than those in `PAGE_STATE_SITES`, ps1 today, may still write "ssh server started.", and there only that
    counts: a `piview: ssh-up` line there fails at once, so that the site is added to `PAGE_STATE_SITES`
    (fpgas.online-e2e-tests issue 93);
  - that the terminal works again, and the Pi's uptime is less than the time since the press, so it really restarted
    after it;
  - that the site's registry called the board only operational or checking throughout, never attention or missing.
  - that the registry stopped offering the board within 10 s of the gateway's off line, and did not offer it again
    until its new boot's check passed: the first read that offers it again comes after a read saying "verifying",
    and its check is dated after the cut. Each read is printed with its UTC time; an offer shorter than the time
    between two reads is not seen (fpgas.online-e2e-tests issue 108).
  - that the public board list, the site's `/fpgas/` page, left the board out within 10 s of the gateway's off line, and
    did not list it again until the registry offered it again. The page is what a visitor is offered, and the site
    builds it with a reader of its own, not the registry's (fpgas.online-site issue 331). Each round reads the
    registry's row, then the list, then pauses 1 s, so two reads of either are 1 s plus the time of both reads apart: in
    run 51689212832 (24 Dec 2026, UTC) the registry's reads from its flip to its re-offer came about 4.4 s apart on
    average and 4.8 s at the longest, against about 2.3 s in the two runs before the list was read too. Every change of
    the list is printed beside the registry's, with the longest gap between two registry reads. A read that lists the
    board passes when the registry's re-offer began before it ended or is the next registry read after it (the check may
    pass between the two reads of one round); both are timed by the runner's clock. An offer shorter than the time
    between two reads is not seen, so a pass cannot show that such an offer never happened: the site's own unit tests
    are the guard for that race; this checks that the two readers agree on a real Reset (fpgas.online-e2e-tests issue
    108).
  - on a board the run would load, an Acorn CLE-215+ only, that the card is back on the PCIe bus. Once the terminal
    works again, it waits up to `REGISTRY_BACK_WAIT` for the registry to show the board's new boot checked: operational,
    offered, check "pass", its check dated after the second the gateway's off line names. Then the board's in-use check,
    as before a press, and then one command in the run's own terminal, the load page's own listing
    (`e2e.acorn.IDENTIFY`). The listing must show the design on a CLE-215+, as before a load (`e2e.acorn.identify`). It
    is typed once; besides it only the in-use check's own marker and its exit-status read are typed, as before a press:
    no load, no rescan, no write. A card not listed, or not the design, fails the Reset; so does a registry that does
    not show the new boot in time, and then nothing is typed; so does a terminal no longer in the run's own window, with
    nothing typed, as everywhere in the suite. A board in use at the check, or a busy shell line, types no listing: that
    is said in the log and the day's summary, with no result either way (fpgas.online-e2e-tests issue 168). Every other
    board types nothing more.
- **The release of a board's address lease at a Reset.** The browser test does not see it. The gateway's own tests in
  fpgas.online-poe cover it: `tests/test_snmp_switch.py` and `tests/test_leave_off.py` for the release a power
  cycle makes, and `tests/test_release.py` for the release command.
- **The Tiny Tapeout Commander page.** `tinytapeout.fpgas.online` is not among the sites in `e2e/sites.py`, and
  `tests/tinytapeout` holds only a README that says it is not implemented.
- **Page contents beyond the camera, terminal, ssh, the state line and the status log's socket.** The board page's
  heading, "Check PoE" and the other buttons are checked only in the audit, which runs by hand, or not at all.
- **ssh over IPv6.** The test is skipped on GitHub's hosted runners, which have no IPv6 route, and is skipped at ps1.
- **All the boards.** One board per site is tested per run; the audit covers every board but runs by hand only.
- **A schedule GitHub stops altogether.** The alarm is itself scheduled, so it stops with it, and GitHub drops its
  slots as often as the browser test's (fpgas.online-e2e-tests issue 87, above).
