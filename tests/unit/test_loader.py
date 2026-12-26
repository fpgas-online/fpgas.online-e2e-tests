from e2e.loader import Capture, capture, describe, done_bit, loaded

# Recorded: ps1 pi9's Arty, docs/audits/2026-09-14-ps1-pi9.md.
RECORDED = (
    "empty\nJtag frequency : requested 10.00MHz  -> real 10.00MHz \nOpen file DONE\nParse file DONE\nload program\n"
    "Load SRAM: [===========================                       ] 53.00%\r"
    "Load SRAM: [==================================================] 100.00%\nDone\n\nShift IR 35\n"
    "ir: 1 isc_done 1 isc_ena 0 init 1 done 1"
)


def test_the_recorded_arty_load_says_done_1():
    assert done_bit(RECORDED) == 1
    assert loaded(RECORDED, 0) == (True, "exit status 0; done 1")


def test_done_0_with_exit_status_0_is_not_a_load():
    out = RECORDED.replace("init 1 done 1", "init 1 done 0")
    assert done_bit(out) == 0
    ok, detail = loaded(out, 0)
    assert not ok
    assert "done 0" in detail


def test_a_missing_line_is_not_a_load():
    out = RECORDED.split("Shift IR")[0]
    assert done_bit(out) is None
    ok, detail = loaded(out, 0)
    assert not ok
    assert "no `ir:" in detail


def test_done_1_with_a_failing_exit_status_is_not_a_load():
    assert not loaded(RECORDED, 1)[0]
    assert not loaded(RECORDED, None)[0]


def test_isc_done_1_alone_is_not_the_done_pin():
    out = "ir: 1 isc_done 1 isc_ena 0 init 1 done 0\n"
    assert done_bit(out) == 0


def test_a_line_cut_by_a_terminal_escape_sequence_is_read_whole():
    out = "Shift IR 35\r\nir: 1 isc_done 1 isc_ena 0 \x1b[?25l\x1b[24;1Hinit 1 done 1\r\n"
    assert done_bit(out) == 1


def test_a_line_split_by_a_newline_is_not_read():
    out = "ir: 1 isc_done 1 isc_ena 0 \r\ninit 1 done 1\r\n"
    assert done_bit(out) is None


def test_the_prompt_after_the_line_does_not_matter():
    assert done_bit(RECORDED + "\r\npi@pi9:~ $ ") == 1


def test_the_last_load_in_the_output_counts():
    out = "ir: 1 isc_done 1 isc_ena 0 init 1 done 1\nir: 1 isc_done 0 isc_ena 0 init 1 done 0\n"
    assert done_bit(out) == 0


def test_a_line_cut_off_after_isc_done_1_is_not_read():
    # A loose match on "done 1" anywhere would take isc_done for the DONE pin here.
    assert done_bit("ir: 1 isc_done 1 isc_ena 0 init 1\n") is None


def test_only_a_whole_line_counts():
    # The line has to be the loader's own, from its start to its end: not part of other text.
    assert done_bit("xir: 1 isc_done 1 isc_ena 0 init 1 done 1\n") is None
    assert done_bit("ir: 1 isc_done 1 isc_ena 0 init 1 done 1 and more\n") is None


# -- the whole capture line (e2e-tests issue 132) --------------------------------------------------------------------

# The end of the load's output as the evidence quoted it: daily full run 52014869734, acorn-olive (line 708 of
# the run's whole log, 573 of its job's own log).
FAILED_26_DEC = (
    "Load SRAM: [==================================================] 100.00%\nDone\n\n\n\nShift IR 31\n\n\n\n"
    "ir: 1 isc_done 0 isc_ena 0 init 1 done 1"
)
# done 0, as the verify tests quote it (fpgas.online-test-designs tests/test_verify_boards.py NOT_LOADED).
NOT_CONFIGURED_ARTY = "Shift IR 11\nir: 1 isc_done 0 isc_ena 0 init 1 done 0\n"
# A good load on the same board, e2e run 52017846331, job log line 560.
GOOD_26_DEC = "Load SRAM: [==================================================] 100.00%\nDone\n\n\nShift IR 35\n" + (
    "ir: 1 isc_done 1 isc_ena 0 init 1 done 1"
)


def test_the_capture_line_is_read_whole_with_its_shift_ir():
    assert capture(RECORDED) == Capture("ir: 1 isc_done 1 isc_ena 0 init 1 done 1", "35", 1, 0, 1, 1)


def test_the_failed_load_of_26_december_is_read_as_printed():
    seen = capture(FAILED_26_DEC)
    assert seen == Capture("ir: 1 isc_done 0 isc_ena 0 init 1 done 1", "31", 0, 0, 1, 1)
    assert loaded(FAILED_26_DEC, 0)[0]  # done 1 and exit 0: still a load, by the page's own check


def test_isc_done_0_with_done_1_is_said_with_its_issue():
    said = describe(capture(FAILED_26_DEC))
    assert said.startswith("`Shift IR 31`, `ir: 1 isc_done 0 isc_ena 0 init 1 done 1`")
    assert "isc_done 0 with done 1" in said and "issue 132" in said


def test_a_good_load_is_described_verbatim_and_nothing_more():
    assert describe(capture(GOOD_26_DEC)) == "`Shift IR 35`, `ir: 1 isc_done 1 isc_ena 0 init 1 done 1`"


def test_done_0_is_not_given_the_isc_done_note():
    out = RECORDED.replace("isc_done 1 isc_ena 0 init 1 done 1", "isc_done 0 isc_ena 0 init 1 done 0")
    assert "issue 132" not in describe(capture(out))


def test_a_lost_shift_ir_line_loses_only_that_part():
    seen = capture("ir: 1 isc_done 1 isc_ena 0 init 1 done 1\n")
    assert seen.shift_ir is None
    assert describe(seen) == "`ir: 1 isc_done 1 isc_ena 0 init 1 done 1`"


def test_the_shift_ir_printed_after_the_last_capture_line_is_not_its_own():
    out = "Shift IR 35\nir: 1 isc_done 1 isc_ena 0 init 1 done 1\nShift IR 31\n"
    assert capture(out).shift_ir == "35"


def test_no_capture_line_is_said_so():
    assert capture("Load SRAM: 100.00%\n") is None
    assert describe(None) == "no `ir: ... done N` line in the output"


def test_a_shift_ir_that_is_not_the_lines_own_capture_is_not_shown():
    # A second load whose `Shift IR` line the terminal lost: the first load's 35 is not this line's 31.
    out = "Shift IR 35\nir: 1 isc_done 1 isc_ena 0 init 1 done 1\nir: 1 isc_done 0 isc_ena 0 init 1 done 1\n"
    assert capture(out).shift_ir is None


def test_the_recorded_values_agree_with_their_lines():
    assert capture(FAILED_26_DEC).shift_ir == "31" and capture(GOOD_26_DEC).shift_ir == "35"
    assert capture(NOT_CONFIGURED_ARTY).shift_ir == "11"
