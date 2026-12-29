"""The Acorn recipe driven end to end through a fake terminal: what is typed, in what order, and what never is."""

import pytest

from e2e import acorn, docpins
from e2e.evidence import EvidenceLog
from e2e.journeys import DisruptionRefused
from e2e.terminal import (
    EXIT_FAILED,
    EXIT_OK,
    STATUS_COMMAND,
    TerminalBusy,
    TerminalOutput,
    read_exit_status,
    strip_prompt_and_echo,
)
from tests.unit.test_acorn_decisions import (
    CLE101,
    CLE215P,
    GPIODETECT_AT_13,
    LS_LINK_11,
    LS_LINK_13,
)
from tests.unit.test_acorn_docs_pin import GPIOCHIP0, PAGE
from tests.unit.test_acorn_gate import REVIEW_STREAMS

NAME = "acorn-cle-215p-sqrl_acorn.bit"
REMOTE = f"~/Uploads/{NAME}"
LOADER = acorn.load_command(REMOTE)
CLEANUP = acorn.cleanup_command(NAME)
LISTED = "0001:01:00.0 Memory controller [0580]: Xilinx Corporation Device [10ee:7021]"
# What openFPGALoader prints for a load into SRAM through libgpiod, ending with the line e2e.loader reads.
LOADED = (
    "empty\nJtag frequency : requested 6.00MHz   -> real 6.00MHz\n"
    "Load SRAM: [==================================================] 100.00%\nDone\n"
    "Shift IR 35\nir: 1 isc_done 1 isc_ena 0 init 1 done 1"
)
NOT_CONFIGURED = (
    "empty\nLoad SRAM: [==================================================] 100.00%\nDone\n"
    "Shift IR 01\nir: 1 isc_done 0 isc_ena 0 init 1 done 0\nstatus register : 0x401079fc"
)
ECHO = STATUS_COMMAND  # how WebTerminal.exit_status asks (issue 98)
PROMPT = "\x1b[32mpi@acorn-sycamore\x1b[0m:~ $ "


class Raw(str):
    """A reply that is the whole stream the WebSocket carries after the keystrokes, echo and prompt included."""


def stream(command, printed):
    """The stream a shell sends for a command: its echo, what it printed (CRLF lines), then the prompt."""
    body = printed.replace("\n", "\r\n")
    return f"{command}\r\n{body}\r\n{PROMPT}" if printed else f"{command}\r\n{PROMPT}"


class FakeTerminal:
    """Answers each command with its scripted output (a list is used up in order; its last answer then repeats).

    The answer is made into the stream a shell sends, and read through the real terminal parsing
    (strip_prompt_and_echo), as WebTerminal.run does; a Raw answer is that stream itself. Every screen reading is the
    websocket's, cut the same way.

    `busy` and `hangs` name a command at which the real terminal would raise: TerminalBusy before typing it (a
    visitor on the line), TimeoutError after typing it (no prompt came back).
    """

    def __init__(self, replies=None, statuses=None, busy=(), hangs=()):
        self.replies = {
            acorn.IDENTIFY: CLE215P,
            acorn.GPIODETECT: GPIODETECT_AT_13,
            acorn.LS_GPIOCHIP0: LS_LINK_13,
            acorn.DETACH: "1",
            acorn.LIST: ["", LISTED],  # gone after the detach, back after the rescan
            acorn.ABSENT: acorn.GONE_TOKEN,
            LOADER: LOADED,
            acorn.RELEASE_PINS: "",
            acorn.WAIT: "",
            acorn.RESCAN: "1",
            CLEANUP: "",
            **(replies or {}),
        }
        self.statuses = statuses or {}
        self.busy, self.hangs = set(busy), set(hangs)
        self.typed, self.last = [], None

    def run(self, command, timeout=30.0, settle=1.5):
        if command in self.busy:
            raise TerminalBusy(f"a visitor is using the terminal: nothing was typed (not {command!r})")
        self.typed.append(command)
        if command in self.hangs:
            raise TimeoutError(f"`{command}` did not return to a prompt within {timeout}s")
        if command != ECHO:
            self.last = command
        reply = self.replies.get(command, "")
        if isinstance(reply, list):
            reply = reply.pop(0) if len(reply) > 1 else reply[0]
        raw = reply if isinstance(reply, Raw) else stream(command, reply)
        cut = strip_prompt_and_echo(raw, command)
        return TerminalOutput(cut, cut, cut, raw=raw)

    def exit_status(self):
        status = self.statuses.get(self.last, 0)
        self.replies[ECHO] = EXIT_OK if status == 0 else f"{EXIT_FAILED}{status}"
        return read_exit_status(self.run(ECHO))


class Recorder:
    def __init__(self, refuse_on=(), refusal=None):
        self.refusal = refusal
        self.uploads, self.asked, self.waits, self.presses, self.changes = 0, 0, [], [], []
        self.refuse_on = set(refuse_on)

    def upload(self):
        self.uploads += 1

    def may_disrupt(self, press):
        self.asked += 1
        self.presses.append(press)
        if self.asked in self.refuse_on:
            raise self.refusal or DisruptionRefused("refused: x is the protected device acorn-holly")

    def wait(self, seconds):
        self.waits.append(seconds)

    def note_change(self, start, end):
        self.changes.append((start, end))


def drive(terminal, recorder=None):
    recorder = recorder or Recorder()
    evidence = EvidenceLog()
    acorn.load_through_the_terminal(
        terminal, evidence, NAME, upload=recorder.upload, may_disrupt=recorder.may_disrupt, wait=recorder.wait,
        note_change=recorder.note_change
    )
    return evidence, recorder


def drive_failing(terminal, recorder=None, error=AssertionError):
    recorder = recorder or Recorder()
    evidence = EvidenceLog()
    with pytest.raises(error) as raised:
        acorn.load_through_the_terminal(
            terminal, evidence, NAME, upload=recorder.upload, may_disrupt=recorder.may_disrupt, wait=recorder.wait,
        note_change=recorder.note_change
        )
    return evidence, recorder, str(raised.value)


def after(typed, command):
    """What was typed after the last time `command` was."""
    return typed[len(typed) - typed[::-1].index(command) :]


def only_cleanup(commands):
    return set(commands) <= {CLEANUP, ECHO}


# -- the whole recipe ------------------------------------------------------------------------------------------------


def test_a_converted_cle_215p_goes_through_every_step_in_order_and_is_cleaned_up():
    terminal = FakeTerminal()
    evidence, recorder = drive(terminal)
    assert terminal.typed == [
        acorn.IDENTIFY,
        acorn.GPIODETECT,
        acorn.LS_GPIOCHIP0,
        acorn.DETACH,
        acorn.LIST,
        ECHO,
        acorn.ABSENT,
        ECHO,
        LOADER,
        ECHO,
        acorn.RELEASE_PINS,
        ECHO,
        acorn.WAIT,
        acorn.RESCAN,
        acorn.LIST,
        CLEANUP,
        ECHO,
    ]
    assert recorder.uploads == 1
    assert recorder.asked == 2  # before anything is typed, and again just before the detach
    assert evidence.failures == []


def test_done_1_and_the_card_coming_back_are_two_separate_ground_truths():
    evidence, _ = drive(FakeTerminal())
    passed = {e.description: e.detail for e in evidence.entries if e.passed and e.kind.value == "ground truth"}
    loaded = next(d for k, d in passed.items() if k.startswith("openFPGALoader programmed the FPGA"))
    assert "done 1" in loaded
    back = next(k for k in passed if k.startswith("the card came back"))
    assert "10ee:7021" in back
    assert "not that the load happened" in passed[back]


def test_every_command_typed_is_one_the_docs_give_the_gates_positive_check_or_the_cleanup():
    terminal = FakeTerminal(replies={acorn.LS_GPIOCHIP0: [LS_LINK_11, LS_LINK_13]})
    drive(terminal)
    docs = {c for placed in PAGE if placed.typed for c in placed.commands}
    docs |= {c for block in GPIOCHIP0 for c in docpins.commands(block)}
    substituted = {
        acorn.load_command("/home/pi/Uploads/design.bit"): LOADER,
        acorn.link_command(15): acorn.link_command(13),
    }
    assert acorn.ABSENT not in docs  # the one deviation, recorded in the PR
    allowed = {substituted.get(c, c) for c in docs} | {acorn.ABSENT, CLEANUP, ECHO}
    assert set(terminal.typed) <= allowed
    assert acorn.link_command(13) in terminal.typed


# -- the precondition ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("seen", [CLE101, "", LISTED.replace("10ee:7021", "10ee:7011")])
def test_a_card_that_is_not_a_converted_cle_215p_is_skipped_untouched(seen):
    terminal = FakeTerminal(replies={acorn.IDENTIFY: seen})
    _, recorder, said = drive_failing(terminal, error=acorn.CardNotEligible)
    assert terminal.typed == [acorn.IDENTIFY]
    assert recorder.uploads == 0 and recorder.asked == 1
    assert said


def test_a_refused_board_gets_no_upload_and_no_cleanup():
    terminal = FakeTerminal()
    _, recorder, _ = drive_failing(terminal, Recorder(refuse_on={1}), error=DisruptionRefused)
    assert terminal.typed == []  # asked before anything is typed, even the read-only lspci
    assert recorder.uploads == 0  # and no `rm`: a file of that name there now is not ours


def test_a_refusal_just_before_the_detach_detaches_nothing_and_cleans_up():
    terminal = FakeTerminal()
    drive_failing(terminal, Recorder(refuse_on={2}), error=DisruptionRefused)
    assert acorn.DETACH not in terminal.typed and LOADER not in terminal.typed
    assert terminal.typed[-2:] == [CLEANUP, ECHO]


# -- the detach gate -------------------------------------------------------------------------------------------------


def test_the_loader_is_never_typed_while_the_card_is_still_on_the_bus():
    terminal = FakeTerminal(replies={acorn.LIST: LISTED})
    evidence, _, said = drive_failing(terminal)
    assert LOADER not in terminal.typed
    assert acorn.RESCAN not in terminal.typed
    assert only_cleanup(after(terminal.typed, acorn.ABSENT))
    assert terminal.typed[-2:] == [CLEANUP, ECHO]
    assert "10ee:7021" in said and "loader was not started" in said
    assert evidence.failures


def test_unrecognised_text_after_the_detach_also_keeps_the_loader_off():
    terminal = FakeTerminal(replies={acorn.LIST: "lspci: Cannot open /sys/bus/pci/devices"})
    drive_failing(terminal)
    assert LOADER not in terminal.typed


def test_lspci_failing_after_the_detach_keeps_the_loader_off():
    terminal = FakeTerminal(statuses={acorn.LIST: 1})
    _, _, said = drive_failing(terminal)
    assert LOADER not in terminal.typed
    assert "exit status 1" in said


def test_the_sysfs_entry_still_there_keeps_the_loader_off():
    terminal = FakeTerminal(replies={acorn.ABSENT: ""}, statuses={acorn.ABSENT: 1})
    _, _, said = drive_failing(terminal)
    assert LOADER not in terminal.typed
    assert acorn.GONE_TOKEN in said


@pytest.mark.parametrize("name", list(REVIEW_STREAMS), ids=list(REVIEW_STREAMS))
def test_a_review_stream_after_the_detach_keeps_the_loader_off(name):
    """The card's line glued to a prompt or an echo by tmux: every cut reading is empty, and still no load."""
    terminal = FakeTerminal(replies={acorn.LIST: Raw(REVIEW_STREAMS[name])})
    drive_failing(terminal)
    assert LOADER not in terminal.typed


def test_a_visitor_on_the_line_at_the_detach_means_nothing_was_typed_and_it_stays_a_busy_skip():
    terminal = FakeTerminal(busy={acorn.DETACH})
    drive_failing(terminal, error=TerminalBusy)
    assert acorn.DETACH not in terminal.typed and LOADER not in terminal.typed


def test_a_terminal_lost_after_the_detach_is_a_failure_that_says_the_card_is_off_the_bus():
    terminal = FakeTerminal(busy={acorn.LIST})
    _, _, said = drive_failing(terminal)
    assert LOADER not in terminal.typed
    assert "off the PCIe bus" in said


def test_every_block_the_page_map_calls_typed_is_typed_in_a_run():
    terminal = FakeTerminal(replies={acorn.LS_GPIOCHIP0: [LS_LINK_11, LS_LINK_13]})
    drive(terminal)
    spelled = {acorn.load_command("/home/pi/Uploads/design.bit"): LOADER}
    for placed in PAGE:
        for command in placed.commands:
            if placed.typed:
                assert spelled.get(command, command) in terminal.typed, (placed.where, command)
            else:
                assert command not in terminal.typed, (placed.where, command)


def test_a_board_in_use_just_before_the_detach_detaches_nothing_and_cleans_up():
    """The in-use refusal is not an AssertionError: the cleanup and its raise must not depend on that (issue 146)."""
    from e2e import inuse
    from e2e.presscheck import InUseBeforePress

    refusal = InUseBeforePress("the detach", inuse.Verdict(inuse.IN_USE, ("ssh terminal, 0 s ago",), "t"))
    terminal = FakeTerminal()
    evidence, recorder, said = drive_failing(terminal, Recorder(refuse_on={2}, refusal=refusal), error=InUseBeforePress)
    assert recorder.presses == ["the load", "the detach"]
    assert acorn.DETACH not in terminal.typed and LOADER not in terminal.typed
    assert terminal.typed[-2:] == [CLEANUP, ECHO]
    assert said == str(refusal) and evidence.failures == []
    ((start, end),) = recorder.changes  # the delete, the run's own ~/Uploads change, stated to the Reset's check
    assert start <= end


def test_a_delete_that_held_is_noted_as_the_runs_own_change_and_one_that_failed_is_not():
    """The delete changes ~/Uploads (the directory's time): the Reset's check must know it is the run's (issue 154)."""
    _, recorder = drive(FakeTerminal())  # a load that went through every step, and its cleanup
    assert len(recorder.changes) == 1 and recorder.changes[0][0] <= recorder.changes[0][1]
    failed = FakeTerminal(statuses={CLEANUP: 1})
    _, recorder, _ = drive_failing(failed, Recorder(refuse_on={2}), error=DisruptionRefused)
    assert failed.typed[-2:] == [CLEANUP, ECHO] and recorder.changes == []


def test_a_refusal_before_anything_is_typed_notes_no_change():
    _, recorder, _ = drive_failing(FakeTerminal(), Recorder(refuse_on={1}), error=DisruptionRefused)
    assert recorder.changes == []


def test_the_deletes_window_starts_before_the_rm_and_ends_after_its_prompt(monkeypatch):
    """Read in that order, so the window holds the delete itself (a narrower one would make it read as someone's)."""
    order = []
    ticks = iter([5.0, 9.0])
    monkeypatch.setattr(acorn.time, "monotonic", lambda: order.append("clock") or next(ticks))

    class Logging(FakeTerminal):
        def run(self, command, timeout=30.0, settle=1.5):
            if command == CLEANUP:
                order.append("rm")
            return super().run(command, timeout, settle)

    _, recorder = drive(Logging())
    assert order == ["clock", "rm", "clock"] and recorder.changes == [(5.0, 9.0)]
