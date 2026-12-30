"""The daily run's in-use check (e2e.inuse, issue 145): the tool's script, read by the tool's rules, over the
visitor's login. No board is reached: the ssh client is a fake program (tests/unit/conftest refuses a real
one)."""

import itertools
import shlex
import sys
from pathlib import Path

import pytest

from e2e import inuse

IDLE_OUTPUT = """you: 192.0.2.9 port 40000
other ssh connections (address:port):
tmux: no clients (no server running on /tmp/tmux-1000/default)
tmux clients:
tmux windows running a program:
tmux windows running a program, idle (no key press for 300 s):
ssh terminals (who -u):
newest change in ~/Uploads: none s ago
commands running for other logins:
verdict: idle
"""


def output(*middle: str, verdict: str) -> str:
    return "you: 192.0.2.9 port 40000\n" + "".join(f"{line}\n" for line in middle) + f"verdict: {verdict}\n"


# -- the vendored script -------------------------------------------------------------------------------------


def test_the_remote_script_is_the_heredoc_body_with_the_tools_window():
    body = inuse.remote_script()
    assert body.count(inuse.WINDOW) == 1
    assert body.rstrip().endswith("printf 'verdict: %s\\n' \"$verdict\"")
    assert "<<'EOF'" not in body and not body.startswith("ssh")


def test_a_script_that_sets_its_window_twice_or_not_at_all_is_refused():
    with pytest.raises(RuntimeError, match="exactly once"):
        inuse.remote_script("x <<'EOF'\nwin=300; win=300;\nEOF\n")
    with pytest.raises(RuntimeError, match="exactly once"):
        inuse.remote_script("x <<'EOF'\nwin=60;\nEOF\n")


def test_the_source_is_named_at_a_full_commit():
    assert inuse.SOURCE_REPO == "fpgas-online/fpgas.online-mcp"
    assert len(inuse.SOURCE_COMMIT) == 40 and int(inuse.SOURCE_COMMIT, 16) >= 0
    assert inuse.SCRIPT_FILE.name == Path(inuse.SOURCE_PATH).name


# -- the tool's rules ----------------------------------------------------------------------------------------


def test_idle_only_when_the_script_says_idle_and_nothing_else_does():
    assert inuse.parse(IDLE_OUTPUT) == (inuse.IDLE, ())


@pytest.mark.parametrize(
    "line",
    [
        "active: tmux client, 40 s ago",
        "active: ssh terminal, 12 s ago",
        "active: ~/Uploads change, 299 s ago",
        "active: 3 command(s) running for another login",
        "active: some command(s) running for another login",
        "active: a program running in a tmux window",
    ],
)
def test_an_active_line_is_in_use_and_said_in_the_scripts_words(line):
    assert inuse.parse(output(line, verdict="in use")) == (inuse.IN_USE, (line.removeprefix("active: "),))


def test_an_active_line_this_check_does_not_know_is_in_use_but_its_text_is_not_passed_on():
    state, why = inuse.parse(output("active: someone at 198.51.100.7 on pts/3 running vim secret.v", verdict="in use"))
    assert state == inuse.IN_USE and why == ("an activity line this check does not know",)


@pytest.mark.parametrize(
    ("line", "said"),
    [
        ("missing tool on host: ss", "the host lacks the tool ss"),
        ("tmux: unexpected: lost server at 198.51.100.7", "tmux answered something unexpected"),
        ("could not check: ~/Uploads (find failed)", "could not check ~/Uploads"),
        ("  pts/0 198.51.100.7 idle >= ? s", "an ssh terminal whose idle time could not be read"),
        ("  could not find your own login in the process list", "the check could not find its own login"),
    ],
)
def test_each_unknown_marker_makes_it_unknown_and_none_of_a_visitors_text_is_passed_on(line, said):
    state, why = inuse.parse(output(line, verdict="unknown (treat as in use)"))
    assert (state, why) == (inuse.UNKNOWN, (said,))
    assert "198.51.100.7" not in " ".join(why)


@pytest.mark.parametrize(
    "line",
    [
        "missing tool on host: ss (and 198.51.100.7)",
        "could not check: (198.51.100.7)",
        "  could not find your own login!",
    ],
)
def test_a_marker_line_in_a_shape_not_known_here_is_still_unknown_and_said_by_the_fallback(line):
    state, why = inuse.parse(output(line, verdict="idle"))
    assert state == inuse.UNKNOWN
    assert "198.51.100.7" not in " ".join(why)
    assert why[0] in (inuse._UNKNOWN_FALLBACK, "the check could not find its own login")


def test_the_markers_are_the_tools():
    """The same five patterns as fpgas.online-mcp's inuse._UNKNOWN_MARKERS at SOURCE_COMMIT (read at origin/main)."""
    assert [p.pattern for p in inuse._UNKNOWN_MARKERS] == [
        r"^missing tool on host: ", r"^tmux: unexpected: ", r"^could not check: ",
        r"^\s+pts/\S+ \S+ idle >= \? s$", r"^\s+could not find your own login",
    ]


def test_an_unknown_marker_under_an_idle_verdict_is_still_unknown():
    assert inuse.parse(output("  pts/1 198.51.100.7 idle >= ? s", verdict="idle"))[0] == inuse.UNKNOWN


def test_unknown_wins_over_active_as_in_the_tool():
    text = output("could not check: tmux clients (awk failed)", "active: ssh terminal, 5 s ago", verdict="unknown")
    assert inuse.parse(text)[0] == inuse.UNKNOWN


@pytest.mark.parametrize("text", ["", "you: 192.0.2.9 port 1\n", "verdict: idle\nmore\n", "verdict: sleepy\n"])
def test_no_verdict_line_or_an_odd_one_is_never_idle(text):
    assert inuse.parse(text)[0] == inuse.UNKNOWN


def test_carriage_returns_and_trailing_blank_lines_do_not_hide_the_verdict():
    assert inuse.parse(IDLE_OUTPUT.replace("\n", "\r\n") + "\r\n\r\n") == (inuse.IDLE, ())


# -- the page's command and the check -----------------------------------------------------------------------

PAGE = '<html><body><h2>SSH</h2><pre><code>ssh -p 24422 pi@welland.fpgas.online</code></pre><p>x</p></body></html>'


# -- the help window left out (fpgas.online-mcp issue 36, PR 53) ---------------------------------------------

# The line as the tool's own test has the script print it (fpgas.online-mcp a31470b tests/test_inuse_script.py).
LEFT_OUT = "left out of ssh terminals, the help window (setup-pi): pts/1 (tmux(1868).%0)"
# The script prints it just before its `ssh terminals (who -u):` heading.
IDLE_WITH_PANE_LEFT_OUT = IDLE_OUTPUT.replace("ssh terminals (who -u):\n", f"{LEFT_OUT}\nssh terminals (who -u):\n")


def test_the_left_out_line_is_in_the_vendored_script_as_this_check_reads_it():
    assert "printf 'left out of ssh terminals, the help window (setup-pi):%s\\n'" in inuse.SCRIPT_FILE.read_text()


def test_the_left_out_line_matches_no_pattern_that_decides():
    assert not any(p.match(LEFT_OUT) for p in inuse._UNKNOWN_MARKERS)
    assert not inuse._ACTIVE.match(LEFT_OUT) and not inuse._VERDICT.match(LEFT_OUT)


def test_a_pane_left_out_leaves_an_idle_board_idle_with_no_deciding_kind():
    assert inuse.parse(IDLE_WITH_PANE_LEFT_OUT) == (inuse.IDLE, ())


def test_a_pane_left_out_beside_a_real_terminal_leaves_only_the_terminal_deciding():
    text = output("ssh terminals (who -u):", LEFT_OUT, "active: ssh terminal, 0 s ago", verdict="in use")
    assert inuse.parse(text) == (inuse.IN_USE, ("ssh terminal, 0 s ago",))


@pytest.mark.parametrize(("line", "note"), [
    (LEFT_OUT, "left out of ssh terminals: setup-pi's help window, 1 pane"),
    (LEFT_OUT + " pts/4 (tmux(1868).%3)", "left out of ssh terminals: setup-pi's help window, 2 panes"),
    # a who line that ended at its terminal: the script pairs the terminal with itself; still one pane
    ("left out of ssh terminals, the help window (setup-pi): pts/1 pts/1",
     "left out of ssh terminals: setup-pi's help window, 1 pane"),
    ("left out of ssh terminals, something new: pts/1", "a left-out line this check does not read"),
])
def test_the_note_counts_the_panes_and_passes_on_no_tty(line, note):
    assert inuse.notes(output("ssh terminals (who -u):", line, verdict="idle")) == (note,)
    assert inuse.parse(output("ssh terminals (who -u):", line, verdict="idle")) == (inuse.IDLE, ())


def test_no_left_out_line_no_note():
    assert inuse.notes(IDLE_OUTPUT) == ()


def test_check_shows_the_note_beside_the_verdict_and_it_decides_nothing():
    verdict = inuse.check("https://x", "pi-test", fetch=lambda url: PAGE, run=lambda c, s: IDLE_WITH_PANE_LEFT_OUT,
                          clock=clock)
    assert verdict.idle and verdict.why == ()
    assert verdict.said() == ("idle (checked 2026-12-29 12:00:00 UTC) "
                              "[left out of ssh terminals: setup-pi's help window, 1 pane]")
    assert "pts/" not in verdict.said() and "tmux(" not in verdict.said()


# -- fpgas.online-mcp 28b460a (PR 54, issue 52): a caller's own web terminal, given a nonce ----------------------

# The two lines only a caller's nonce makes (this run gives none), in the forms the script prints.
YOURS_LEFT_OUT = "left out as yours: tmux client /dev/pts/2 (session pi-1), ssh terminal pts/2, its pane pts/3"
YOURS_NOTHING = "yours: nothing left out (its session has 2 clients)"
PS_FAILED = "could not check: commands of other logins (ps failed)"


def test_the_nonce_lines_are_in_the_vendored_script_as_this_check_knows_them():
    text = inuse.SCRIPT_FILE.read_text()
    assert "printf 'left out as yours: tmux client /dev/%s (session %s), ssh terminal %s, its pane %s\\n'" in text
    assert "printf 'yours: nothing left out (%s)\\n'" in text


@pytest.mark.parametrize(("line", "note"), [
    (YOURS_LEFT_OUT, "left out as ours: the run's web terminal"),
    ("yours: nothing left out (the check failed (awk))", "yours: nothing left out (the check failed (awk))"),
    ("yours: nothing left out", "a left-out line this check does not read"),
    ("yours: nothing left out (a (b) c) and more", "a left-out line this check does not read"),
    ("yours: nothing left out (a) b (c)", "a left-out line this check does not read"),  # unbalanced: not one why
    ("left out as yours: tmux client /dev/pts/2 (session x y), ssh terminal pts/2, its pane pts/3",
     "a left-out line this check does not read"),
    (YOURS_NOTHING, "yours: nothing left out (its session has 2 clients)"),
    ("yours: nothing left out (the nonce is not of the form [A-Za-z0-9]{16,64})",
     "yours: nothing left out (the nonce is not of the form [A-Za-z0-9]{16,64})"),
])
def test_the_nonce_lines_decide_nothing_and_are_noted_without_a_tty(line, note):
    """They match no pattern that decides; `left out as yours` is said in fixed words (it names our ttys), and the why
    of `nothing left out` word for word, as the script prints only fixed phrases and counts there (issue 146)."""
    assert not any(p.match(line) for p in inuse._UNKNOWN_MARKERS)
    assert not inuse._ACTIVE.match(line) and not inuse._VERDICT.match(line) and not inuse._LEFT_OUT.match(line)
    assert inuse.parse(output(line, verdict="idle")) == (inuse.IDLE, ())
    assert inuse.notes(output(line, verdict="idle")) == (note,)
    assert "pts/" not in note and "/dev/" not in note


def test_ps_failing_now_prints_before_the_tmux_clients_and_is_still_unknown():
    """Since 28b460a the script reads the processes before tmux, so this line comes after the connections block."""
    # where the script now prints it: after the connections block, before tmux's own lines
    text = IDLE_OUTPUT.replace("tmux: no clients", f"{PS_FAILED}\ntmux: no clients")
    assert text.index(PS_FAILED) < text.index("tmux: no clients") < text.index("tmux clients:")
    for verdict in ("verdict: unknown", "verdict: idle"):  # the marker decides even under an idle verdict
        assert inuse.parse(text.replace("verdict: idle", verdict)) == (
            inuse.UNKNOWN, ("could not check commands of other logins",))


def test_the_parse_does_not_depend_on_the_order_of_the_lines_before_the_verdict():
    """The moved ps line is unknown wherever it stands, under an idle verdict with nothing active beside it; and with an
    active line beside it, in use wins wherever each stands, as in the tool."""
    body = ["you: 192.0.2.9 port 40000", "tmux clients:", PS_FAILED, YOURS_NOTHING, LEFT_OUT,
            "ssh terminals (who -u):", "commands running for other logins:"]
    help_note = "left out of ssh terminals: setup-pi's help window, 1 pane"
    unknown, in_use = set(), set()
    for order in itertools.permutations(body):
        text = "\n".join(order) + "\nverdict: idle\n"
        unknown.add((inuse.parse(text), frozenset(inuse.notes(text))))
    for order in itertools.permutations([*body[:3], "active: tmux client, 40 s ago", *body[4:]]):
        text = "\n".join(order) + "\nverdict: in use\n"
        in_use.add((inuse.parse(text), frozenset(inuse.notes(text))))
    assert unknown == {((inuse.UNKNOWN, ("could not check commands of other logins",)),
                        frozenset({help_note, "yours: nothing left out (its session has 2 clients)"}))}
    assert in_use == {((inuse.IN_USE, ("tmux client, 40 s ago",)), frozenset({help_note}))}


# -- issue 146 part 2: the nonce, and the tool's upload rule ---------------------------------------------------


def test_a_fresh_nonce_each_time_of_the_scripts_form():
    nonces = {inuse.new_nonce() for _ in range(50)}
    assert len(nonces) == 50 and all(inuse.NONCE.fullmatch(n) and len(n) == inuse.NONCE_LENGTH for n in nonces)


def test_the_nonce_replaces_the_one_self_line_and_nothing_else():
    plain, given = inuse.remote_script(), inuse.remote_script(nonce="A" * 16)
    assert plain.count("\nself=''\n") == 1 and "\nself='AAAAAAAAAAAAAAAA'\n" in given
    changed = [(a, b) for a, b in zip(plain.splitlines(), given.splitlines(), strict=True) if a != b]
    assert changed == [("self=''", "self='AAAAAAAAAAAAAAAA'")]


@pytest.mark.parametrize("bad", ["", "A" * 15, "A" * 65, "abc'def0123456789", "abcdefghijklmnop q",
                                 "ünïcödé_0123456789", "abcdefghijklmnop\n", "$(reboot)xxxxxxxxxx"])
def test_a_nonce_of_any_other_form_is_refused_before_it_reaches_the_shell_text(bad):
    with pytest.raises(ValueError, match="16 to 64"):
        inuse.remote_script(nonce=bad)


@pytest.mark.parametrize("times", [0, 2])
def test_a_script_without_the_self_line_exactly_once_is_refused(times):
    text = inuse.SCRIPT_FILE.read_text().replace("\nself=''\n", "\n" + "self=''\n" * times)
    with pytest.raises(RuntimeError, match="self=''"):
        inuse.remote_script(text)
    with pytest.raises(RuntimeError, match="self=''"):
        inuse.remote_script(text, nonce="A" * 16)


def test_a_self_line_first_in_the_body_still_takes_the_nonce():
    """The tool's substring count finds it there; so must the substitution here, or the nonce would silently go."""
    text = "x <<'EOF'\nself=''\n" + inuse.WINDOW + "\necho\nEOF\n"
    assert inuse.remote_script(text, nonce="C" * 16).startswith("self='CCCCCCCCCCCCCCCC'\n")


def test_the_vendored_script_holds_the_self_line_exactly_once():
    assert inuse.remote_script().splitlines().count("self=''") == 1


UPLOAD_212 = "active: ~/Uploads change, 212 s ago"
NEWEST_212 = "newest change in ~/Uploads: 212 s ago"


def uploads(*ages, newest=None, listed=None):
    """The script's ~/Uploads lines for these ages (newest first), as in_use.sh at the pin prints them."""
    newest = min(ages) if newest is None else newest
    listed = " ".join(map(str, ages)) if listed is None else listed
    return (f"newest change in ~/Uploads: {newest} s ago", f"changes in ~/Uploads under 300 s (s ago): {listed}",
            f"active: ~/Uploads change, {newest} s ago")


OURS = ((200.0, 240.0),)  # one window, as ages at the script: the change ended 200 s ago and began 240 s ago


def test_with_nothing_stated_every_change_counts():
    assert inuse.parse(output(*uploads(212), verdict="in use")) == (inuse.IN_USE, ("~/Uploads change, 212 s ago",))


@pytest.mark.parametrize("ages", [(212,), (200, 240), (195,), (245,), (195, 212, 245)])
def test_changes_all_inside_the_window_within_5_s_are_the_runs_and_the_board_is_idle(ages):
    text = output(*uploads(*ages), verdict="in use")
    assert inuse.parse(text, OURS) == (inuse.IDLE, ())
    listed = ", ".join(map(str, ages))
    assert inuse.notes(text, OURS) == (
        "your upload window at the check: 200-240 s ago (±5 s)",
        f"left out as yours: ~/Uploads change(s) {listed} s ago, inside your upload window",
    )


@pytest.mark.parametrize(("ages", "outside"), [
    ((194, 212), "194"),  # a change younger than the run's last, by anyone: in use
    ((212, 246), "246"),  # a change older than the run's first, within the script's 300 s: in use
    ((3,), "3"),  # a visitor's upload minutes after the run's own
])
def test_a_change_outside_the_window_reads_in_use_with_the_tools_why(ages, outside):
    text = output(*uploads(*ages), verdict="in use")
    state, why = inuse.parse(text, OURS)
    assert state == inuse.IN_USE
    assert why == (f"~/Uploads change, {min(ages)} s ago",
                   f"~/Uploads change(s) {outside} s ago are outside your upload window")


@pytest.mark.parametrize(("lines", "why"), [
    ((NEWEST_212, UPLOAD_212), "the list of ~/Uploads changes could not be read, so none is taken as yours"),
    (uploads(212, listed="?"), "the list of ~/Uploads changes could not be read, so none is taken as yours"),
    (uploads(212, listed=" ".join(["212"] * 20) + " and more"),
     "the list of ~/Uploads changes could not be read, so none is taken as yours"),
    ((*uploads(212), "changes in ~/Uploads under 300 s (s ago): 212"),
     "the list of ~/Uploads changes could not be read, so none is taken as yours"),
    (uploads(212, 220, newest=212, listed="220"),
     "the list of ~/Uploads changes disagrees with the newest change, so none is taken as yours"),
])
def test_any_doubt_about_the_list_reads_in_use(lines, why):
    state, said = inuse.parse(output(*lines, verdict="in use"), OURS)
    assert state == inuse.IN_USE and said[-1] == why


# Daily full run 52639482375 (issue 154): the upload's request took about 15 s, and the delete, at the end of a load
# of about 3.5 minutes, a few seconds. On this process's clock: the upload 1000-1015, the delete 1215-1218.
TODAYS = ((1000.0, 1015.0), (1215.0, 1218.0))


def test_todays_upload_and_delete_as_one_window_are_refused_as_the_run_was():
    with pytest.raises(ValueError, match="218.0 s long, longer than the tool's 120 s"):
        inuse.own_changes([(1000.0, 1218.0)], run_started=900.0, now=1300.0)


def test_todays_upload_and_delete_as_two_windows_each_pass_the_120_s_rule():
    """15 s and 3 s, 3.5 minutes apart: together 28 s with the second window's 10 s of slack, inside 120 s."""
    assert inuse.own_changes(TODAYS, run_started=900.0, now=1300.0) == inuse.OwnChanges(TODAYS)


def test_a_load_of_3_5_minutes_then_the_delete_gives_two_windows_both_left_out_and_a_change_between_is_in_use():
    windows = inuse.own_changes(TODAYS, run_started=900.0, now=1300.0).at_script(sent=1300.0, received=1301.0)
    assert windows == ((285.0, 301.0), (82.0, 86.0))  # oldest first: the upload, then the delete
    ours = output(*uploads(84, 290), verdict="in use")  # the delete's directory time; the upload's, as listed
    assert inuse.parse(ours, windows) == (inuse.IDLE, ())
    assert inuse.notes(ours, windows) == (
        "your upload windows at the check: 1: 285-301 s ago (±5 s); 2: 82-86 s ago (±5 s)",
        "left out as yours: ~/Uploads change(s) 84 s ago: window 2, 290 s ago: window 1, each inside one of your "
        "upload windows",
    )
    between = output(*uploads(84, 180, 290), verdict="in use")  # someone's change during the load
    assert inuse.parse(between, windows) == (inuse.IN_USE, (
        "~/Uploads change, 84 s ago", "~/Uploads change(s) 180 s ago are outside your upload windows"))
    after = output(*uploads(40, 84, 290), verdict="in use")  # someone's change after the delete
    assert inuse.parse(after, windows)[0] == inuse.IN_USE


@pytest.mark.parametrize(("windows", "why"), [
    ([], "1 to 4"),
    ([(10.0, 11.0)] * 5, "1 to 4"),
    ([(100.0, 110.0), (105.0, 120.0)], "oldest first and must not overlap"),
    ([(200.0, 210.0), (100.0, 110.0)], "oldest first and must not overlap"),
    ([(100.0, 160.0), (200.0, 255.0)], "together cover 125.0 s"),  # 60 + 55 + 10
])
def test_windows_the_tool_would_refuse_together_are_refused(windows, why):
    with pytest.raises(ValueError, match=why):
        inuse.own_changes(windows, run_started=1.0, now=400.0)


def test_windows_that_touch_or_cover_exactly_120_s_are_kept():
    assert inuse.own_changes([(100.0, 110.0), (110.0, 120.0)], run_started=1.0, now=400.0)  # end = next start
    assert inuse.own_changes([(100.0, 160.0), (200.0, 250.0)], run_started=1.0, now=400.0)  # 60 + 50 + 10 = 120


def test_a_change_left_out_beside_other_activity_leaves_the_board_in_use():
    text = output(*uploads(212), "active: tmux client, 3 s ago", verdict="in use")
    assert inuse.parse(text, OURS) == (inuse.IN_USE, ("tmux client, 3 s ago",))


def test_a_change_left_out_does_not_hide_an_unknown():
    text = output("could not check: commands of other logins (ps failed)", *uploads(212), verdict="unknown")
    assert inuse.parse(text, OURS)[0] == inuse.UNKNOWN


@pytest.mark.parametrize(("start", "end", "now", "why"), [
    (float("nan"), 10.0, 20.0, "finite"),
    (5.0, float("inf"), 20.0, "finite"),
    (10.0, 5.0, 20.0, "end after it starts"),
    (5.0, 25.0, 20.0, "not in the future"),
    (5.0, 125.1, 200.0, "longer than the tool's 120 s"),
    (0.5, 2.0, 20.0, "before the run began"),
])
def test_a_window_the_tool_would_refuse_is_refused(start, end, now, why):
    with pytest.raises(ValueError, match=why):
        inuse.own_changes([(start, end)], run_started=1.0, now=now)
    with pytest.raises(ValueError, match=why):  # the same, as the second of two
        inuse.own_changes([(1.0, 2.0), (start, end)], run_started=1.0, now=now)


def test_a_window_inside_the_bounds_is_kept():
    assert inuse.own_changes([(5.0, 125.0)], run_started=1.0, now=200.0) == inuse.OwnChanges(((5.0, 125.0),))
    assert inuse.own_changes([(7.0, 7.0)], run_started=1.0, now=7.0) == inuse.OwnChanges(((7.0, 7.0),))


def test_the_tool_lines_are_the_rules_here():
    """scripts/inuse_drift.py holds TOOL_LINES to the tool's inuse.py; this holds the rules here to TOOL_LINES."""
    lines = inuse.TOOL_LINES
    for marker in inuse._UNKNOWN_MARKERS:
        assert f'    re.compile(r"{marker.pattern}"),' in lines
    assert f'_UPLOADS_ACTIVE = re.compile(r"{inuse._UPLOADS_ACTIVE.pattern}")' in lines
    assert f'_UPLOADS_LIST = re.compile(r"{inuse._UPLOADS_LIST.pattern}")' in lines
    assert f"UPLOADS_SLACK_S = {inuse.UPLOADS_SLACK_S}" in lines
    assert f"MAX_OWN_WINDOW_S = {inuse.MAX_OWN_WINDOW_S}" in lines
    assert f"MAX_OWN_WINDOWS = {inuse.MAX_OWN_WINDOWS}" in lines
    assert any(f'SELF_TOKEN = re.compile(r"{inuse.NONCE.pattern}")' in line for line in lines)
    assert any(line.startswith('SCRIPT_SELF = "\\nself=\'\'\\n"') for line in lines)
    assert inuse.SELF_LINE == "\nself=''\n"
    import inspect

    here = {line for line in inspect.getsource(inuse).splitlines()}
    for line in lines:  # the rule's own lines are the tool's, word for word, where the rule here has them
        if line.startswith(("    found =", "    if len(found)", "    ages =", "    if min(ages)", "        lo, hi =",
                            "    inside =", "    outside =", "    if len(windows)", "        each =",
                            "    for i, window", "        if lo <= age", "            return i",
                            "    for (older_lo", "        if newer_hi", "    cover =", "    if len(out) > 1",
                            "        up =", "        if up and own", "            mine, why", "    if own is not None",
                            "    elif own", "        return _window_text", '    return "; ".join',
                            '    return f"{max(0', '        notes.append(f"your upload')):
            assert line in here, line


def test_check_sends_the_nonce_and_states_the_window_at_the_script():
    ran, ticks = [], iter([1180.0, 1181.0])
    out = output("left out as yours: tmux client /dev/pts/2 (session default-7), ssh terminal pts/2, its pane pts/3",
                 *uploads(150, 178), verdict="in use")
    verdict = inuse.check("https://x", "pi-test", fetch=lambda url: PAGE,
                          run=lambda c, script: ran.append(script) or out, clock=clock,
                          nonce="B" * 20, own=inuse.OwnChanges(((1000.0, 1030.0),)), monotonic=lambda: next(ticks))
    assert "\nself='BBBBBBBBBBBBBBBBBBBB'\n" in ran[0]
    assert verdict.said() == (
        "idle (checked 2026-12-29 12:00:00 UTC) [your upload window at the check: 150-181 s ago (±5 s)] "
        "[left out as yours: ~/Uploads change(s) 150, 178 s ago, inside your upload window] "
        "[left out as ours: the run's web terminal]"
    )


def test_the_page_command_is_read_from_the_html():
    assert inuse.page_command(PAGE) == "ssh -p 24422 pi@welland.fpgas.online"


@pytest.mark.parametrize("page", ["<p>no ssh here</p>", PAGE + "<pre>ssh -p 1 pi@other.example</pre>"])
def test_not_exactly_one_command_is_refused(page):
    with pytest.raises(ValueError):
        inuse.page_command(page)


def clock():
    return "2026-12-29 12:00:00 UTC"


def test_check_reads_the_hostnames_page_and_runs_the_script_with_its_command():
    fetched, ran = [], []
    verdict = inuse.check(
        "https://welland.fpgas.online",
        "pi-test",
        fetch=lambda url: fetched.append(url) or PAGE,
        run=lambda command, script: ran.append((command, script)) or IDLE_OUTPUT,
        clock=clock,
    )
    assert verdict == inuse.Verdict(inuse.IDLE, (), "2026-12-29 12:00:00 UTC")
    assert fetched == ["https://welland.fpgas.online/fpgas/pi-test.html"]
    assert ran == [("ssh -p 24422 pi@welland.fpgas.online", inuse.remote_script())]
    assert verdict.said() == "idle (checked 2026-12-29 12:00:00 UTC)"


def test_a_page_that_cannot_be_read_is_unknown_never_idle():
    def fail(url):
        raise OSError("timed out")

    verdict = inuse.check("https://x", "pi-test", fetch=fail, run=lambda c, s: IDLE_OUTPUT, clock=clock)
    assert verdict.state == inuse.UNKNOWN and "OSError" in verdict.why[0]


def test_an_ssh_that_fails_is_unknown_never_idle():
    def fail(command, script):
        raise RuntimeError("ssh did not ask for a password")

    verdict = inuse.check("https://x", "pi-test", fetch=lambda url: PAGE, run=fail, clock=clock)
    assert verdict.state == inuse.UNKNOWN and verdict.why == (
        "the in-use script could not be run over ssh (RuntimeError)",)
    assert verdict.said().startswith("unknown, so treated as in use")


# -- the ssh, with a fake client ----------------------------------------------------------------------------

FAKE_CLIENT = """
import os
import sys
from pathlib import Path
Path(os.environ["FAKE_CLIENT_ARGV"]).write_text("\\n".join(sys.argv[1:]))
sys.stdout.write("The authenticity of host 'x' can't be established.\\nContinue connecting (yes/no/[fingerprint])? ")
sys.stdout.flush()
assert sys.stdin.readline().strip() == "yes"
sys.stdout.write("hunter22\\npi@welland.fpgas.online's password: ")
sys.stdout.flush()
if sys.stdin.readline().strip() != "hunter22":
    print("Permission denied")
    sys.exit(255)
script = sys.stdin.read()
print("verdict: idle" if "win=300;" in script else "no script")
"""


def test_run_script_logs_in_with_the_banners_password_and_sends_the_script_to_sh_without_a_terminal(
    tmp_path, monkeypatch
):
    client = tmp_path / "fake-client"
    client.write_text(f"#!{sys.executable}\n{FAKE_CLIENT}")
    client.chmod(0o755)
    argv_file = tmp_path / "argv"
    monkeypatch.setenv("FAKE_CLIENT_ARGV", str(argv_file))
    monkeypatch.setattr(inuse, "printed_command_argv", lambda command: [str(client), *shlex.split(command)[1:]])
    printed = inuse.run_script("ssh -p 24422 pi@welland.fpgas.online", inuse.remote_script(), timeout=20)
    assert "verdict: idle" in printed
    argv = argv_file.read_text().split("\n")
    assert argv[-2:] == ["sh", "-s"] and "-T" in argv
    assert "pi@welland.fpgas.online" in argv and "24422" in argv
    assert any(a.startswith("UserKnownHostsFile=") for a in argv)
    assert "hunter22" not in printed


def test_no_verdict_line_gives_no_notes_as_in_the_tool():
    text = "left out of ssh terminals, the help window (setup-pi): pts/1 tmux(1).%0\n" + UPLOAD_212 + "\n"
    assert inuse.parse(text, OURS) == (inuse.UNKNOWN, ("the in-use script printed no verdict line",))
    assert inuse.notes(text, OURS) == ()


def test_check_reads_the_clock_just_before_and_just_after_the_script():
    """sent before the run, received after it: the window at the script is then never narrower than it should be."""
    order = []
    ticks = iter([1180.0, 1181.0])

    def run(command, script):
        order.append("run")
        return output(*uploads(150), verdict="in use")

    inuse.check("https://x", "pi-test", fetch=lambda url: PAGE, run=run, clock=clock,
                own=inuse.OwnChanges(((1000.0, 1030.0),)), monotonic=lambda: order.append("clock") or next(ticks))
    assert order == ["clock", "run", "clock"]
