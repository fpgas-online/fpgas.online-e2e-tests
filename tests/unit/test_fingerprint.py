# ruff: noqa: E501 - the real messages and test ids are quoted whole
"""A failed test's fingerprint, and the record of full uploads (issue 40).

The messages below are the real ones of seven failed runs, from this repository's GitHub job logs (nothing read from
any site), with their long measurement tails shortened where marked: four runs at ps1 that failed the same way on four
different boards, and three different failures at welland (issues 93, 98 and 104).
"""

import datetime
import json
import textwrap

import pytest

from e2e import fingerprint as fp
from e2e.fingerprint import Failure

pytest_plugins = ["pytester"]

BASICS = "tests/shared/test_board_page_basics.py::test_a_board_page_gives_you_a_live_camera_and_a_working_terminal[chromium]"
SSH = "tests/shared/test_direct_ssh.py::test_ssh_instructions_on_the_page_let_you_log_in[chromium]"
RESET = "tests/shared/test_power_cycle.py::test_reset_button_power_cycles_the_board[chromium]"
UPLOAD = "tests/shared/test_bitstream_upload.py::test_uploaded_bitstream_programs_the_fpga_and_changes_the_leds[chromium]"


def _ps1(board: str, error: str) -> str:
    return (
        "AssertionError: no usable board.\n"
        f"  {board}: the camera feed never went live (the picture needed the page's 'reset video player' button: "
        "camera did not become live within 45s (clock None -> None (clock pixels moved 0.00%, 0.00%); player "
        f"{{'element': 'video-player{board[2:]}_html5_api', 'videoWidth': 0, 'readyState': 0, 'currentTime': 0, "
        f"'paused': True, 'error': {error}, …}}))\n"  # shortened
        "(--on-dead=fail)"
    )


# Runs 49849452575, 50959008236, 51205153506 and 51512864204 (16 to 24 Dec 2026).
PS1 = [
    _ps1("pi7", "'4: PipelineStatus::DEMUXER_ERROR_COULD_NOT_OPEN: …'"),
    _ps1("pi11", "None"),
    _ps1("pi5", "None"),
    _ps1("pi3", "None"),
]

# Run 51582748739 (issue 93): the Reset test's teardown raised an exception group of two. The frames are shortened
# (marked "..."), and the claim's detail and the long tmux bar are cut where marked "[cut]"; every kept line is as
# the log has it.
ISSUE_93_TEXT = textwrap.dedent(
    """\
      + Exception Group Traceback (most recent call last):
      |   File ".../_pytest/runner.py", line 579, in teardown_exact
      |     raise exceptions[0]
      | ExceptionGroup: errors while tearing down <Function test_reset_button_power_cycles_the_board[chromium]> (2 sub-exceptions)
      +-+---------------- 1 ----------------
        | Traceback (most recent call last):
        |   File ".../tests/conftest.py", line 247, in _require_ground_truth
        |     assert not evidence.failures, (
        | AssertionError: test_reset_button_power_cycles_the_board[chromium] recorded evidence that did not hold:
        |     [claim] the status box reports the Pi's ssh server coming back
        |       'ssh server started.' never appeared after the click; the box added: '12:19:29 UTC: visitor: pressed Reset\\n12:19:29 UTC: reset: the power is cut, [cut]
        | assert not [Evidence(kind=<EvidenceKind.CLAIM: 'claim'>, [cut]
        +---------------- 2 ----------------
        | Traceback (most recent call last):
        |   File ".../tests/shared/conftest.py", line 222, in board_page
        | e2e.terminal.WindowLeftBehind: the test left its web terminal window behind on the board: acorn-olive 0x0054e48664b04854 on Pi 5 1 GB c36b093f773d46b8 at pi-sw2-p44: closed window 1; tmux's bar now reads '[default-20:h* [cut] pi-sw2-p44 12:24pm' (this page made 3 logins; a window of an earlier one cannot be reached from here)
        +------------------------------------
    """
)
ISSUE_93 = Failure(
    RESET,
    'failed on teardown with "ExceptionGroup: errors while tearing down '
    '<Function test_reset_button_power_cycles_the_board[chromium]> (2 sub-exceptions)"',
    ISSUE_93_TEXT,
)
# Run 51589942593 (issue 98).
ISSUE_98 = Failure(
    UPLOAD,
    "AssertionError: [ground truth] the card is off the PCIe bus before the load\n"
    "  the card cannot be shown to be off the bus: `lspci -nn -s 0001:01:00.0` exit status None, not 0; "
    "`test ! -e /sys/bus/pci/devices/0001:01:00.0 && echo card-is-''off-the-bus` exit status None, not 0; "
    "the loader was not started",
)
# Run 51633775863 (issue 104).
ISSUE_104 = Failure(
    RESET,
    "AssertionError: [ground truth] acorn-olive 0x0054e48664b04854 on Pi 5 1 GB c36b093f773d46b8 at pi-sw2-p44 "
    "stopped sending video, so it really lost power\n"
    "  the picture never stuck at one readable clock value within 120s; last readings ['17:38:10', '17:38:14', "
    "'17:38:17', '17:38:20', '17:38:24', '17:38:28'] (0 of 27 unreadable)",
)

NOW = datetime.datetime(2026, 12, 25, 6, 0, tzinfo=datetime.UTC)


def test_the_four_ps1_runs_on_four_boards_give_one_fingerprint_per_test():
    for test in (BASICS, SSH):
        keys = {Failure(test, message).fingerprint("ps1") for message in PS1}
        assert len(keys) == 1, keys
    assert Failure(BASICS, PS1[0]).fingerprint("ps1") != Failure(SSH, PS1[0]).fingerprint("ps1")


def test_the_board_is_out_of_the_fingerprint_but_in_the_summary():
    assert fp.reason(PS1[0]) == "AssertionError: no usable board. | <board>: the camera feed never went live"
    assert [Failure(SSH, m).where() for m in PS1] == [f"{SSH} on {b}" for b in ("pi7", "pi11", "pi5", "pi3")]


def test_the_three_welland_failures_give_three_fingerprints():
    keys = {f.fingerprint("welland") for f in (ISSUE_93, ISSUE_98, ISSUE_104)}
    assert len(keys) == 3


def test_an_exception_groups_sub_exceptions_are_in_its_reason():
    assert fp.sub_exceptions(ISSUE_93_TEXT) == [
        "AssertionError: test_reset_button_power_cycles_the_board[chromium] recorded evidence that did not hold:\n"
        "    [claim] the status box reports the Pi's ssh server coming back\n"
        "      'ssh server started.' never appeared after the click; the box added: '12:19:29 UTC: visitor: pressed "
        "Reset\\n12:19:29 UTC: reset: the power is cut, [cut]",
        "e2e.terminal.WindowLeftBehind: the test left its web terminal window behind on the board: acorn-olive "
        "0x0054e48664b04854 on Pi 5 1 GB c36b093f773d46b8 at pi-sw2-p44: closed window 1; tmux's bar now reads "
        "'[default-20:h* [cut] pi-sw2-p44 12:24pm' (this page made 3 logins; a window of an earlier one cannot be "
        "reached from here)",
    ]
    reason = ISSUE_93.reason()
    assert "[claim] the status box reports the Pi's ssh server coming back" in reason
    assert "never appeared" not in reason  # a deeper line is detail
    assert "WindowLeftBehind" in reason and "acorn-olive" not in reason
    assert reason.endswith("e2e.terminal.WindowLeftBehind: the test left its web terminal window behind on the board: "
                           "<board>: closed window <n>")  # the tmux bar's time and the login count are out


def test_a_window_left_behind_in_another_run_is_the_same_failure():
    """Review of PR 107: the window number, the tmux session, its clock and the login count change every run."""
    again = ISSUE_93_TEXT.replace("closed window 1", "closed window 2").replace("default-20", "default-30")
    again = again.replace("12:24pm", "3:07am").replace("made 3 logins", "made 2 logins")
    assert Failure(RESET, ISSUE_93.message, again).fingerprint("welland") == ISSUE_93.fingerprint("welland")


def test_two_different_teardown_failures_of_one_test_are_two_fingerprints():
    other = Failure(ISSUE_93.test, ISSUE_93.message, ISSUE_93_TEXT.replace("ssh server coming back", "PoE port"))
    assert other.fingerprint("welland") != ISSUE_93.fingerprint("welland")


def test_the_same_failure_at_two_sites_is_two_fingerprints():
    assert Failure(SSH, PS1[0]).fingerprint("ps1") != Failure(SSH, PS1[0]).fingerprint("welland")


@pytest.mark.parametrize(
    ("text", "scrubbed"),
    [
        ("off at 17:36:20 UTC, on at 17:36:30.5", "off at <time> UTC, on at <time>"),
        ("at 05:33 UTC, bar 12:24pm", "at <time> UTC, bar <time>"),
        ("lspci -nn -s 0001:01:00.0", "lspci -nn -s <n>:<n>:<n>.<n>"),  # a PCI address is not a time
        ("2026-12-24T17:39:44.123Z", "<when>"),
        ("seed 1625377322", "seed <n>"),
        ("run 51633775863", "run <n>"),
        ("within 120s, 2.5 ms, 0.71%", "within <amount>, <amount>, <amount>"),
        ("closed window 3 of default-20 in e2e.terminal", "closed window <n> of default-<n> in e2e.terminal"),
        ("ssh to 192.0.2.7 failed", "ssh to <address> failed"),
        ("pi-sw2-p44 and Pi 4 Model B 2 GB 1000000040f6bf6d", "<board> and <board>"),
        ("TT FPGA fd1a167bd863a198 on Pi 4 Model B 2 GB 1000000040f6bf6d at pi-sw2-p33", "<board>"),
        ("netv2-basil 0x0038a44663258854 on Pi 4 Model B 2 GB 1000000040f6bf6d", "<board>"),
    ],
)
def test_scrubbed_takes_out_what_changes_from_run_to_run(text, scrubbed):
    assert fp.scrubbed(text) == scrubbed


def test_a_playwright_timeout_keeps_what_it_waited_for():
    """Review of PR 107: the first line names only the action; two timeouts on two elements are two failures."""
    def timeout(selector):
        return (
            "TimeoutError: Page.click: Timeout 30000ms exceeded.\nCall log:\n"
            f'  - waiting for locator("{selector}")\n    - locator resolved to <button>\n'
        )

    assert fp.reason(timeout("#wssh-connect")) == (
        'TimeoutError: Page.click: Timeout <amount> exceeded. | waiting for locator("#wssh-connect")'
    )
    assert fp.reason(timeout("#wssh-connect")) != fp.reason(timeout("#refresh-video-player3"))


def test_a_hostname_already_in_a_full_name_is_not_named_twice():
    assert fp.boards(ISSUE_93_TEXT) == ["acorn-olive 0x0054e48664b04854 on Pi 5 1 GB c36b093f773d46b8 at pi-sw2-p44"]


def test_a_board_the_test_recorded_is_named_even_when_the_message_names_none():
    named = Failure(UPLOAD, ISSUE_98.message, named=("acorn-olive 0x0054e48664b04854 on Pi 5 1 GB c36b093f773d46b8",))
    assert named.where() == f"{UPLOAD} on acorn-olive 0x0054e48664b04854 on Pi 5 1 GB c36b093f773d46b8"
    assert ISSUE_98.where() == f"{UPLOAD} (no board named)"


# -- the record of full uploads ------------------------------------------------------------------------------------


def _record_of(failures, run_id, at):
    return fp.recorded("ps1", failures, {}, run_id, at)


def test_a_first_failure_uploads_in_full():
    same, lines = fp.decide("ps1", [Failure(SSH, PS1[0])], {}, NOW)
    assert not same
    assert lines == [f"{SSH} on pi7: this run uploads its full recording."]


def test_a_second_board_failing_the_same_way_inside_three_days_uploads_screenshots_only_and_names_the_first_run():
    record = _record_of([Failure(SSH, PS1[0]), Failure(BASICS, PS1[0])], "49849452575", NOW)
    later = NOW + datetime.timedelta(days=1)
    same, lines = fp.decide("ps1", [Failure(SSH, PS1[1]), Failure(BASICS, PS1[1])], record, later)
    assert same
    assert lines[0] == (
        f"{SSH} on pi11: same failure as run 49849452575; its full recording is there until 2026-12-28 05:00 UTC."
    )


def test_after_the_full_upload_expires_the_next_failure_uploads_in_full_again():
    record = _record_of([Failure(SSH, PS1[0])], "49849452575", NOW)
    same, _ = fp.decide("ps1", [Failure(SSH, PS1[1])], record, NOW + datetime.timedelta(days=3))
    assert not same


def test_one_new_failure_among_known_ones_uploads_in_full():
    record = _record_of([Failure(SSH, PS1[0])], "49849452575", NOW)
    same, lines = fp.decide("ps1", [Failure(SSH, PS1[1]), Failure(BASICS, PS1[1])], record, NOW)
    assert not same
    assert all(line.endswith("this run uploads its full recording.") for line in lines)


def test_the_record_keeps_live_entries_and_drops_expired_ones():
    old = _record_of([Failure(SSH, PS1[0])], "1", NOW - datetime.timedelta(days=4))
    kept = _record_of([Failure(BASICS, PS1[0])], "2", NOW - datetime.timedelta(days=1))
    updated = fp.recorded("ps1", [ISSUE_98], {**old, **kept}, "3", NOW)
    assert sorted(e["run_id"] for e in updated.values()) == ["2", "3"]


def test_a_full_upload_is_recorded_an_hour_short_of_its_retention():
    entry = next(iter(_record_of([Failure(SSH, PS1[0])], "9", NOW).values()))
    assert entry == {"run_id": "9", "until": "2026-12-28T05:00:00+00:00", "test": SSH}


# -- the command, on a real pytest junit report --------------------------------------------------------------------


def _junit(pytester):
    """A real junit report: one test failing as ps1's do, one erroring in teardown, one passing."""
    pytester.makepyfile(
        textwrap.dedent(
            """\
            import pytest

            @pytest.fixture
            def board(request):
                request.node.user_properties.append(("board", "pi3"))
                yield
                raise AssertionError("evidence did not hold:\\n  [claim] x\\n    detail")

            @pytest.fixture
            def window():
                yield
                raise RuntimeError("the test left its web terminal window behind on the board: pi3: window 4")

            def test_camera(request):
                request.node.user_properties.append(("board", "pi7"))
                raise AssertionError("no usable board.\\n  pi7: the camera feed never went live (readyState 0)\\n(--on-dead=fail)")

            def test_teardown(board, window):
                pass

            def test_fine():
                pass
            """
        )
    )
    pytester.runpytest("-p", "no:playwright", "--junitxml", "junit.xml")
    return pytester.path / "junit.xml"


def test_the_junit_report_gives_each_failure_its_message_traceback_and_board(pytester):
    failures = fp.failures_from_junit(_junit(pytester))
    assert [f.test.split("::")[-1] for f in failures] == ["test_camera", "test_teardown"]
    camera, teardown = failures
    assert camera.named == ("pi7",)
    assert fp.reason(camera.message) == "AssertionError: no usable board. | <board>: the camera feed never went live"
    assert teardown.named == ("pi3",)
    assert teardown.message.startswith('failed on teardown with "ExceptionGroup: errors while tearing down')
    assert "[claim] x" in teardown.reason()


def test_check_then_record_then_check_again(pytester, monkeypatch, tmp_path):
    junit = _junit(pytester)
    record = tmp_path / "fp" / "record.json"
    output, summary = tmp_path / "out", tmp_path / "summary"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    args = ["--site", "ps1", "--junit", str(junit), "--record", str(record)]
    assert fp.main(["check", *args]) == 0
    assert output.read_text() == "same=false\n"
    assert fp.main(["record", *args, "--run-id", "51512864204"]) == 0
    assert {e["run_id"] for e in json.loads(record.read_text()).values()} == {"51512864204"}
    assert fp.main(["check", *args]) == 0
    assert output.read_text().splitlines()[-1] == "same=true"
    assert "same failure as run 51512864204; its full recording is there until " in summary.read_text()
    assert "test_camera on pi7: same failure" in summary.read_text()


def test_a_report_with_no_failed_test_is_an_error_so_the_upload_is_full(tmp_path):
    junit = tmp_path / "junit.xml"
    junit.write_text('<testsuites><testsuite><testcase classname="t" name="ok"/></testsuite></testsuites>')
    with pytest.raises(ValueError, match="no failed test"):
        fp.main(["check", "--site", "ps1", "--junit", str(junit), "--record", str(tmp_path / "r.json")])


def test_a_record_that_cannot_be_read_fails_the_check_and_is_replaced_by_the_next_full_upload(pytester, tmp_path):
    """Review of PR 107: kept, an unreadable record would be restored at every run and fail every later check."""
    junit = _junit(pytester)
    record = tmp_path / "record.json"
    record.write_text('{"abc": {"run_id": "1"}}')  # no "until"
    args = ["--site", "ps1", "--junit", str(junit), "--record", str(record)]
    with pytest.raises(KeyError):
        fp.main(["check", *args])
    assert fp.main(["record", *args, "--run-id", "7"]) == 0
    assert {e["run_id"] for e in json.loads(record.read_text()).values()} == {"7"}


def test_a_missing_report_is_an_error_so_the_upload_is_full(tmp_path):
    with pytest.raises(FileNotFoundError):
        fp.main(["check", "--site", "ps1", "--junit", str(tmp_path / "none.xml"), "--record", str(tmp_path / "r")])
