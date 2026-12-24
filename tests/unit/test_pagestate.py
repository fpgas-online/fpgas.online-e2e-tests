"""The readers of e2e.pagestate and e2e.registrywatch, on two real records of a Reset at welland (fixtures/pagestate).

Issue 91: the board page's state line, the gateway's power lines, the status socket's heartbeat and the registry's
row, read from what a visitor's browser recorded on 23 and 24 Dec 2026.
"""

from __future__ import annotations

import dataclasses
import datetime
import json
import time
from pathlib import Path

import pytest

from e2e import journeys, pagestate, registrywatch
from e2e.statuslog import RESET_REPORT

FIXTURES = Path(__file__).parents[2] / "fixtures" / "pagestate"
RESET_309 = FIXTURES / "reset-309-2026-12-24.jsonl"  # site 35904e2, poe bc92edb
RUN_2 = FIXTURES / "reset-10s-run-2-2026-12-23.jsonl"  # site b2d07083
SERIAL = "c36b093f773d46b8"  # the Pi of both records (fixtures/pagestate/README.md)


def events(path: Path, page: str | None = None, what: str | None = None) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return [r for r in rows if (page is None or r["page"] == page) and (what is None or r["what"] == what)]


def log_text(path: Path, page: str) -> str:
    """The page's status log as the box held it: its lines, one under the other."""
    return "".join(r["line"] + "\n" for r in events(path, page, "log"))


def state_lines(path: Path, page: str) -> list[str]:
    return [r["text"] for r in events(path, page, "state line")]


def seconds(at: str) -> float:
    h, m, s = at.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def frames(path: Path, page: str) -> list[pagestate.Frame]:
    """The record's socket events of one page as SocketFrames keeps them."""
    kinds = {"status socket opened": "open", "status socket closed": "close", "heartbeat sent": "sent",
             "heartbeat answered": "answered"}
    return [pagestate.Frame(seconds(r["at"]), kinds[r["what"]], r.get("frame", ""))
            for r in events(path, page) if r["what"] in kinds]


# -- the state line -------------------------------------------------------------------------------------------------


def test_the_servers_line_of_an_offered_board_that_passed_is_ready():
    lines = state_lines(RESET_309, "A")
    reading = pagestate.read_state_line(lines[0])
    assert reading.kind == "passed" and reading.ready
    assert "templates/fpga.html:144-146" in reading.source and "4b19559" in reading.source
    # the one the page fetched again after the check passed, "0 s ago"
    assert pagestate.read_state_line(lines[-1]).ready


def test_the_template_line_read_as_the_template_writes_it_with_its_line_breaks():
    # fpga.html:144-146 spreads the line over three lines of the template; innerText of a <p> gives spaces, and a
    # line read with its breaks is the same line
    text = state_lines(RESET_309, "A")[0].replace(" It is checked", "\n        It is checked").replace(
        " What was tested", "\n        What was tested")
    assert pagestate.read_state_line(text).ready


def test_the_reset_lines_are_power_cuts_with_the_gateways_times():
    readings = [pagestate.read_state_line(t) for t in state_lines(RESET_309, "A")]
    due = [r for r in readings if r.kind == "power-cut" and "due" in r.times]
    on = [r for r in readings if r.kind == "power-cut" and "on" in r.times]
    assert [r.times for r in due] == [{"cut": "00:07:27", "due": "00:07:37"}]
    assert [r.times for r in on] == [{"cut": "00:07:27", "on": "00:07:37"}]
    assert not any(r.ready for r in due + on)


def test_a_step_in_the_older_wording_matches_no_wording_of_the_live_site_and_says_where_they_were_taken_from():
    # 35904e2 said "; last step: X at T UTC"; 4b19559 says "; last step: X, heard at T UTC" (site issue 311)
    old = [t for t in state_lines(RESET_309, "A") if "; last step: " in t]
    assert len(old) == 11
    for text in old:
        reading = pagestate.read_state_line(text)
        assert reading.kind == "unknown" and not reading.ready
        assert "dcws.js:274-276" in reading.source and "fpga.html:144-146" in reading.source


def test_a_step_in_the_live_sites_wording_is_read():
    # No record at 4b19559 names a step yet: the line as show_state builds it (dcws.js:274-275) from the record's.
    text = ("Restarting: its power was cut at 00:07:27 UTC and switched on again at 00:07:37 UTC; last step: "
            "fpga-verifying, heard at 00:08:29 UTC. This line says when it is ready again.")
    reading = pagestate.read_state_line(text)
    assert reading.kind == "power-cut"
    assert reading.times == {"cut": "00:07:27", "on": "00:07:37", "heard": "00:08:29"}


def test_a_wording_with_more_around_it_is_unknown():
    line = state_lines(RESET_309, "A")[0]
    for text in ("Note: " + line, line + " Updated.", "x" + state_lines(RESET_309, "A")[2]):
        assert pagestate.read_state_line(text).kind == "unknown"


@pytest.mark.parametrize("text, kind", [
    # each as the code at 4b19559 builds it (dcws.js:430-431, 359-363, 372-373, 288 with 456)
    ("Offline: its Raspberry Pi was last heard from at 01:02:03 UTC. This line says when it is ready again.",
     "offline"),
    ("Offline: its Raspberry Pi stopped answering; noticed at 01:02:03 UTC; last step: online, heard at 01:03:04 UTC. "
     "This line says when it is ready again.", "offline"),
    ("The board is not offered just now (01:02:03 UTC): load this page again to see why.", "not-said"),
    ("Could not read the board's state (01:02:03 UTC): load this page again.", "not-said"),
    ("Its boot check finished at 01:02:03 UTC; this line shows the board's state within two minutes.",
     "check-finished"),
    ("Restarting: its Raspberry Pi was first heard from again at 01:02:03 UTC. This line says when it is ready again.",
     "first-heard"),
])
def test_every_other_line_the_page_can_give_is_read_and_is_not_ready(text, kind):
    reading = pagestate.read_state_line(text)
    assert reading.kind == kind and not reading.ready


# -- the gateway's power lines ---------------------------------------------------------------------------------------


def test_the_pressing_pages_own_log_has_the_resets_off_and_its_on():
    cycle, why = pagestate.power_cycle(log_text(RESET_309, "A"))
    assert why == ""
    assert (cycle.off_at, cycle.due_at, cycle.on_at, cycle.by) == ("00:07:27", "00:07:37", "00:07:37", "the Reset")
    assert cycle.off_seconds == 10
    assert pagestate.off_time_verdict(cycle)[0]


def test_a_pressing_page_without_the_off_line_has_no_cycle():
    # run 2, 23 Dec: page A got only "reset: the power is cut, ..."; the off line went to page B alone (issue 305)
    cycle, why = pagestate.power_cycle(log_text(RUN_2, "A"))
    assert cycle is None and "views.py:407" in why


def test_an_on_line_that_does_not_say_who_switched_it_on_ends_no_cycle():
    # run 2's page B has the off line, and "snmp: set power on at 20:09:26 UTC" with no "by"
    cycle, why = pagestate.power_cycle(log_text(RUN_2, "B"))
    assert cycle is None
    assert "set power on at 20:09:26 UTC" in why and "views.py:438" in why


def test_the_switch_pollers_on_ends_a_reset_and_fails_the_off_time_by_design():
    # the poller acts FINISH_AFTER (15 s) past the due time (poe owed.py:44): its on comes 25 s or more after the off
    text = log_text(RESET_309, "A").replace(
        "set power on at 00:07:37 UTC, by the Reset",
        "set power on at 00:07:53 UTC, by the switch poller: the power cycle's own on did not come")
    cycle, _ = pagestate.power_cycle(text)
    assert cycle.by.startswith("the switch poller") and cycle.off_seconds == 26
    ok, detail = pagestate.off_time_verdict(cycle)
    assert not ok and "26 s off" in detail and "by the switch poller" in detail


def test_an_on_the_switch_did_not_confirm_is_no_cycle():
    text = log_text(RESET_309, "A").replace(
        "snmp: set power on at 00:07:37 UTC, by the Reset",
        "snmp: the switch did not confirm switching the power back on at 00:07:37 UTC; the switch poller tries again")
    cycle, why = pagestate.power_cycle(text)
    assert cycle is None and "not confirmed" in why


@pytest.mark.parametrize("on_at, ok", [("00:07:35", False), ("00:07:36", True), ("00:07:47", True),
                                       ("00:07:48", False), ("00:07:27", False)])
def test_the_off_time_band(on_at, ok):
    text = log_text(RESET_309, "A").replace("set power on at 00:07:37 UTC", f"set power on at {on_at} UTC")
    cycle, _ = pagestate.power_cycle(text)
    assert pagestate.off_time_verdict(cycle)[0] is ok


def test_the_off_time_across_midnight():
    cycle = pagestate.PowerCycle("23:59:55", "00:00:05", "00:00:05", "the Reset", "", "")
    assert cycle.off_seconds == 10


def test_the_resets_first_answer_with_the_finisher_is_a_reset_report():
    # 309's page A: "reset: the power is cut, and comes back on by itself in a few seconds; ..." (dcws.js:60)
    assert RESET_REPORT.search(log_text(RESET_309, "A"))


# -- the state line against the gateway's lines ----------------------------------------------------------------------


def test_the_state_lines_agree_with_the_gateways_lines():
    cycle, _ = pagestate.power_cycle(log_text(RESET_309, "A"))
    readings = [pagestate.read_state_line(t) for t in state_lines(RESET_309, "A")]
    wrong, compared = pagestate.disagreements(cycle, readings)
    assert wrong == [] and compared == 2


def test_a_state_line_a_second_off_disagrees():
    cycle, _ = pagestate.power_cycle(log_text(RESET_309, "A"))
    texts = [t.replace("switched on again at 00:07:37", "switched on again at 00:07:38") for t in
             state_lines(RESET_309, "A")]
    wrong, _ = pagestate.disagreements(cycle, [pagestate.read_state_line(t) for t in texts])
    assert len(wrong) == 1 and "on 00:07:38" in wrong[0]
    texts = [t.replace("cut at 00:07:27 UTC, and comes", "cut at 00:07:26 UTC, and comes") for t in
             state_lines(RESET_309, "A")]
    wrong, _ = pagestate.disagreements(cycle, [pagestate.read_state_line(t) for t in texts])
    assert len(wrong) == 1 and "cut 00:07:26" in wrong[0]


def test_no_line_with_the_on_is_never_agreement():
    cycle, _ = pagestate.power_cycle(log_text(RESET_309, "A"))
    readings = [pagestate.read_state_line(t) for t in state_lines(RESET_309, "A") if "switched on again" not in t]
    wrong, _ = pagestate.disagreements(cycle, readings)
    assert len(wrong) == 1 and "no state line said the power was switched on again" in wrong[0]


def test_a_line_by_the_pages_own_clock_is_not_compared():
    # restarting()'s line (dcws.js:288), before the gateway's off line: run 2's page B said 20:09:17, a second after
    # the gateway's 20:09:16 (site issue 304)
    cycle = pagestate.PowerCycle("20:09:16", "20:09:26", "20:09:26", "the Reset", "", "")
    plain = pagestate.read_state_line(state_lines(RUN_2, "B")[1])
    assert plain.kind == "power-cut" and plain.times == {"cut": "20:09:17"}
    on = pagestate.read_state_line("Restarting: its power was cut at 20:09:16 UTC and switched on again at 20:09:26 "
                                   "UTC. This line says when it is ready again.")
    assert pagestate.disagreements(cycle, [plain, on]) == ([], 1)


# -- the status log's socket -----------------------------------------------------------------------------------------


def test_the_heartbeat_was_answered_and_the_socket_stayed_open():
    got = frames(RESET_309, "A")
    ok, detail = pagestate.heartbeat_verdict(got, now=got[-1].at)
    assert ok, detail
    assert detail.count("answered in") == 8 and "heartbeat 1 answered in 0.28 s" in detail


def test_a_heartbeat_not_answered_fails_once_the_page_would_have_given_up():
    got = [f for f in frames(RESET_309, "A") if f.payload != '{"heartbeat": 3}']
    sent = next(f.at for f in got if f.payload == '{"heartbeat":3}')
    assert pagestate.heartbeat_verdict(got, now=sent + 9.9)[0]
    ok, detail = pagestate.heartbeat_verdict(got, now=sent + 10)
    assert not ok and "heartbeat 3 sent and not answered within 10 s" in detail


def test_an_answer_later_than_the_page_waits_fails():
    got = frames(RESET_309, "A")
    late = [pagestate.Frame(f.at + 10.5, f.what, f.payload) if f.payload == '{"heartbeat": 2}' else f for f in got]
    ok, detail = pagestate.heartbeat_verdict(late, now=late[-1].at)
    assert not ok and "heartbeat 2 answered after 10.7" in detail


def test_an_answer_with_another_number_is_not_an_answer():
    got = [pagestate.Frame(f.at, f.what, '{"heartbeat": 99}') if f.what == "answered" else f
           for f in frames(RESET_309, "A")]
    ok, detail = pagestate.heartbeat_verdict(got, now=got[-1].at)
    assert not ok and "no heartbeat was answered" in detail


def test_a_closed_or_second_socket_fails():
    got = frames(RESET_309, "A")
    ok, detail = pagestate.heartbeat_verdict(got + [pagestate.Frame(got[-1].at + 1, "close")], now=got[-1].at + 1)
    assert not ok and "closed 1 time" in detail
    ok, detail = pagestate.heartbeat_verdict(got + [pagestate.Frame(got[-1].at + 1, "open")], now=got[-1].at + 1)
    assert not ok and "2 status sockets opened" in detail


def test_a_page_with_no_heartbeat_fails():
    # run 2 was recorded before the heartbeat (site PR 309): its pages sent none
    assert frames(RUN_2, "A") == []
    ok, detail = pagestate.heartbeat_verdict([pagestate.Frame(0.0, "open")], now=40.0)
    assert not ok and "no heartbeat was answered" in detail


@pytest.mark.parametrize("payload, n", [('{"heartbeat":1}', 1), ('{"heartbeat": 8}', 8), ('{"heartbeat": "1"}', None),
                                        ('{"heartbeat": 1, "message": "x"}', None), ('{"message": "x"}', None),
                                        ("not json", None), ('{"heartbeat": true}', None)])
def test_heartbeat_number(payload, n):
    assert pagestate.heartbeat_number(payload) == n


def test_the_record_has_no_lost_socket_lines():
    assert pagestate.lost_lines(log_text(RESET_309, "A")) == []
    assert pagestate.lost_lines(log_text(RESET_309, "B")) == []


def test_a_lost_socket_line_is_found():
    # No record has one: each as the code at 4b19559 writes it (dcws.js:550-551 and 636-638), in 309's log.
    box = log_text(RESET_309, "A")
    lost = ("00:08:00 UTC: status log: no answer from the site since 00:07:47 UTC; connecting again in 1 s. Lines sent "
            "in between may be missing.\n")
    closed = "00:08:01 UTC: socket closed, reconnecting in 2 s.\n"
    assert pagestate.lost_lines(box + lost) == [lost.strip()]
    assert pagestate.lost_lines(box + closed) == [closed.strip()]


# -- the registry's row ----------------------------------------------------------------------------------------------


def registry_document(row: dict, hostname: str = "pi-sw2-p44", serial: str = SERIAL) -> str:
    """A registry document with one recorded row in it, as /fleet/registry.json lists machines."""
    machine = {"serial": serial, "hostname": hostname, "condition": row["condition"], "offered": row["offered"],
               "check": row["check"]}
    return json.dumps({"site": "welland", "machines": [machine]})


def recorded_rows(path: Path) -> list[dict]:
    return [r for r in events(path, "registry") if r["what"] in ("before", "changed")]


def test_the_recorded_rows_read_and_never_say_offline():
    rows = recorded_rows(RESET_309)
    samples = [registrywatch.read_row(registry_document(r), SERIAL, float(i)) for i, r in enumerate(rows)]
    assert [s.condition for s in samples] == ["operational", "operational", "checking", "checking", "checking",
                                              "operational"]
    ok, detail = registrywatch.verdict(samples)
    assert ok, detail
    assert "6 reads, 0 not operational or checking" in detail


@pytest.mark.parametrize("condition", ["attention", "missing", None])
def test_one_row_that_says_offline_fails(condition):
    rows = recorded_rows(RESET_309)
    rows[3] = {**rows[3], "condition": condition}
    samples = [registrywatch.read_row(registry_document(r), SERIAL, float(i)) for i, r in enumerate(rows)]
    ok, detail = registrywatch.verdict(samples)
    assert not ok and f"first: 3 s: {condition}" in detail


def test_an_unreadable_read_fails_and_no_reads_fail():
    rows = recorded_rows(RESET_309)
    samples = [registrywatch.read_row(registry_document(r), SERIAL, float(i)) for i, r in enumerate(rows)]
    samples.append(registrywatch.read_row("<html>", SERIAL, 6.0))
    assert not registrywatch.verdict(samples)[0]
    assert registrywatch.verdict([]) == (False, "the registry was never read")


def test_the_machine_is_found_by_its_hostname_and_then_followed_by_its_serial():
    row = recorded_rows(RESET_309)[0]
    assert registrywatch.find_serial(registry_document(row), "pi-sw2-p44") == (SERIAL, "")
    missing = json.dumps({"machines": [{"serial": "0" * 16, "hostname": "pi-sw2-p44", "condition": "missing"},
                                       json.loads(registry_document(row))["machines"][0]]})
    assert registrywatch.find_serial(missing, "pi-sw2-p44") == (SERIAL, "")
    serial, why = registrywatch.find_serial(registry_document(row), "pi-sw2-p45")
    assert serial == "" and "0 machines" in why
    # a row read later by serial, at whatever hostname, and never another machine's
    moved = registry_document({**row, "condition": "checking"}, hostname="")
    assert registrywatch.read_row(moved, SERIAL, 1.0).condition == "checking"
    other = {"serial": "1" * 16, "hostname": "pi-sw2-p45", "condition": "attention", "offered": False, "check": None}
    both = json.dumps({"machines": [other, json.loads(moved)["machines"][0]]})
    assert registrywatch.read_row(both, SERIAL, 1.0).condition == "checking"


def test_two_rows_with_one_serial_are_no_reading():
    row = json.loads(registry_document(recorded_rows(RESET_309)[0]))["machines"][0]
    sample = registrywatch.read_row(json.dumps({"machines": [row, row]}), SERIAL, 1.0)
    assert sample.error == f"2 rows for serial {SERIAL}" and not registrywatch.verdict([sample])[0]


def test_the_watch_reads_until_stopped(monkeypatch):
    rows = recorded_rows(RESET_309)
    texts = iter([registry_document(rows[0])] + [registry_document(r) for r in rows])

    def fetch(url):
        if url == "https://welland.fpgas.online/fpgas/":
            return "<main></main>"  # the board list's reads: tests/unit/test_board_list_watch.py
        assert url == "https://welland.fpgas.online/fleet/registry.json"
        try:
            return next(texts)
        except StopIteration:
            return registry_document(rows[-1])

    monkeypatch.setattr(registrywatch, "PERIOD", 0.01)
    watch = registrywatch.RegistryWatch("https://welland.fpgas.online/", "pi-sw2-p44", fetch=fetch)
    watch.start()
    deadline = time.monotonic() + 10
    while len(watch.samples) < len(rows) and time.monotonic() < deadline:
        time.sleep(0.01)
    samples = watch.stop()
    assert watch.serial == SERIAL
    assert [s.condition for s in samples[: len(rows)]] == [r["condition"] for r in rows]
    assert registrywatch.verdict(samples)[0]


def test_a_watch_that_cannot_find_the_machine_does_not_start():
    watch = registrywatch.RegistryWatch("https://welland.fpgas.online", "pi-sw2-p45",
                                        fetch=lambda url: registry_document(recorded_rows(RESET_309)[0]))
    with pytest.raises(ValueError, match="no one machine at pi-sw2-p45"):
        watch.start()


# -- the frame recorder and the sites it runs at --------------------------------------------------------------------


class FakeSocket:
    def __init__(self, url):
        self.url = url
        self.handlers = {}

    def on(self, event, handler):
        self.handlers[event] = handler

    def emit(self, event, payload=None):
        self.handlers[event](payload if payload is not None else self)


class FakePage:
    def __init__(self, url="https://welland.fpgas.online/fpgas/pi-sw2-p44.html", lines=1):
        self.url = url
        self.handlers = {}
        self.lines = lines

    def on(self, event, handler):
        self.handlers[event] = handler

    def locator(self, selector):
        assert selector == pagestate.STATE_LINE
        page = self

        class Located:
            def count(self):
                return page.lines

        return Located()


def test_socket_frames_keep_only_the_status_sockets_opens_closes_and_heartbeats():
    # the frames as 309's page A sent and got them, with the terminal's socket and a log line besides
    ticks = iter(range(100))
    page, recorder = FakePage(), pagestate.SocketFrames(clock=lambda: float(next(ticks)))
    recorder.attach(page)
    terminal = FakeSocket("wss://welland.fpgas.online/wssh/ws?id=1")
    status = FakeSocket("wss://welland.fpgas.online/ws/pistat/pi-sw2-p44/")
    page.handlers["websocket"](terminal)
    page.handlers["websocket"](status)
    assert terminal.handlers == {}
    status.emit("framesent", '{"heartbeat":1}')
    status.emit("framereceived", '{"message": "snmp: set power on at 00:07:37 UTC, by the Reset"}')
    status.emit("framereceived", b"\x00binary")
    status.emit("framereceived", '{"heartbeat": 1}')
    status.emit("close")
    assert [(f.what, f.payload) for f in recorder.frames] == [
        ("open", ""), ("sent", '{"heartbeat":1}'), ("answered", '{"heartbeat": 1}'), ("close", "")]
    assert recorder.opened_at() == 0.0


def test_the_page_state_is_checked_only_at_the_sites_it_was_read_from():
    from e2e import journeys
    from e2e.evidence import EvidenceLog

    assert journeys.site_of("https://welland.fpgas.online/fpgas/x.html") == "welland"
    assert journeys.site_of("https://ps1.fpgas.online/fpgas/x.html") == "ps1"
    assert "ps1" not in journeys.PAGE_STATE_SITES and "welland" in journeys.PAGE_STATE_SITES

    class Session:
        def __init__(self, page):
            self.page = page

    older = EvidenceLog()
    journeys.state_line_says_ready(Session(FakePage("https://ps1.fpgas.online/fpgas/pi3.html", lines=0)), older)
    journeys.status_log_stays_connected(Session(FakePage("https://ps1.fpgas.online/fpgas/pi3.html", lines=0)), older)
    assert [e.passed for e in older.entries] == [True]
    newer = EvidenceLog()
    journeys.state_line_says_ready(Session(FakePage("https://ps1.fpgas.online/fpgas/pi3.html", lines=1)), newer)
    assert [e.passed for e in newer.entries] == [False]
    assert "add ps1 to PAGE_STATE_SITES" in newer.entries[0].detail


# -- offered from the cut until the new boot's check passed (issue 108) ----------------------------------------------

DAYS = {RESET_309: "2026-12-24", RUN_2: "2026-12-23"}


def timed_samples(path: Path) -> list[registrywatch.Sample]:
    """The record's registry rows as the watch reads them now: each with when its read began, in UTC."""
    rows = recorded_rows(path)
    start = datetime.datetime.fromisoformat(f"{DAYS[path]}T{rows[0]['at']}+00:00")
    samples = []
    for r in rows:
        at = datetime.datetime.fromisoformat(f"{DAYS[path]}T{r['at']}+00:00")
        samples.append(registrywatch.read_row(registry_document(r), SERIAL, (at - start).total_seconds(), at))
    return samples


def the_cut(path: Path) -> datetime.datetime:
    """The gateway's off line's time (the 23 Dec record's on line predates the words power_cycle needs)."""
    offs = [m["at"] for _, t in pagestate.log_lines(log_text(path, "B")) if (m := pagestate.POWER_OFF.fullmatch(t))]
    return registrywatch.cut_time(offs[0], timed_samples(path)[0].at)


@pytest.mark.parametrize("path", [RESET_309, RUN_2])
def test_both_records_offer_the_board_only_after_the_new_boots_check(path):
    ok, detail = registrywatch.offered_verdict(timed_samples(path), the_cut(path))
    assert ok, detail
    assert "offered False until" in detail and "after the cut" in detail


def test_the_times_are_printed_in_utc():
    ok, detail = registrywatch.offered_verdict(timed_samples(RESET_309), the_cut(RESET_309))
    assert detail.startswith("the gateway cut the power at 00:07:27 UTC; the registry stopped offering it at "
                             "00:07:29.8 UTC (+3 s): checking, offered False, check pass, 2.9 s after the off line's "
                             "second began: ")
    assert "until 00:08:30.6 UTC (+64 s): checking, offered False, check verifying" in detail
    assert "then 00:09:05.2 UTC (+98 s): operational, offered True, check pass, its check set at 00:09:04 UTC" in detail
    assert "00:07:29.8 UTC (+3 s): checking" in registrywatch.verdict(timed_samples(RESET_309))[1]


def filled(path: Path) -> list[registrywatch.Sample]:
    """The record with the reads it did not log put back: it logged a row only when it changed, reading once a second
    (fixtures/pagestate/README.md), so each gap holds reads that said what the row before said."""
    samples, out = timed_samples(path), []
    for here, there in zip(samples, samples[1:] + [None]):
        out.append(here)
        if there is None:
            break
        at = here.at + datetime.timedelta(seconds=1)
        while at < there.at - datetime.timedelta(seconds=0.3):
            out.append(dataclasses.replace(here, at=at, t=here.t + (at - here.at).total_seconds()))
            at += datetime.timedelta(seconds=1)
    return out


@pytest.mark.parametrize("path", [RESET_309, RUN_2])
def test_reads_still_offering_the_board_just_after_the_cut_are_the_registrys_lag_not_a_fault(path):
    """Review of PR 109: at the recorder's 1 s, both records hold an unlogged read 1 to 2 s after the off line's
    second that still offered the board; the window opens at the registry's own flip."""
    samples = filled(path)
    cut = the_cut(path)
    lag = [s for s in samples if s.at >= cut + datetime.timedelta(seconds=1) and s.offered is True and s.t < 10]
    assert lag, "the filled record holds a read after the cut's second that still offered the board"
    ok, detail = registrywatch.offered_verdict(samples, cut)
    assert ok, detail


def test_a_registry_that_does_not_stop_offering_the_board_within_its_bound_fails():
    cut = the_cut(RESET_309)
    samples = [dataclasses.replace(s, offered=True, condition="operational") if s.at < cut + datetime.timedelta(
        seconds=12) else s for s in filled(RESET_309)]
    ok, detail = registrywatch.offered_verdict(samples, cut)
    assert not ok and "did not stop offering the board by 00:07:38 UTC (10 s after the off line's second)" in detail
    never = [dataclasses.replace(s, offered=True) for s in timed_samples(RESET_309)]
    assert "none of" in registrywatch.offered_verdict(never, cut)[1]


def test_a_check_time_with_no_zone_is_no_check_time():
    row = {**recorded_rows(RESET_309)[-1]}
    row["check"] = {**row["check"], "at": "2026-12-24T00:09:04.174444"}
    sample = registrywatch.read_row(registry_document(row), SERIAL, 1.0)
    assert sample.check_at is None and sample.check == "pass"
    samples = timed_samples(RESET_309)
    samples[-1] = dataclasses.replace(samples[-1], check_at=None)
    ok, detail = registrywatch.offered_verdict(samples, the_cut(RESET_309))
    assert not ok and "with no check time after the cut" in detail


def _replace(samples, i, **changes):
    samples = list(samples)
    samples[i] = dataclasses.replace(samples[i], **changes)
    return samples


def test_still_offered_after_the_cut_fails():
    """Site issue 331's second case: the row stays operational and offered after the power is cut."""
    samples = _replace(timed_samples(RESET_309), 2, condition="operational", offered=True)
    ok, detail = registrywatch.offered_verdict(samples, the_cut(RESET_309))
    assert not ok and "the registry did not stop offering the board by 00:07:38 UTC" in detail


def test_offered_again_between_the_flip_and_the_new_check_fails():
    """Site issue 331's case as it was seen: offered False after the cut, then offered on the old pass when the new
    boot registers, before its check."""
    samples = _replace(timed_samples(RESET_309), 3, condition="operational", offered=True, check="pass")
    ok, detail = registrywatch.offered_verdict(samples, the_cut(RESET_309))
    assert not ok
    assert "00:08:29.2 UTC (+62 s): operational, offered True, check pass, before any read said verifying" in detail


def test_offered_on_the_old_pass_after_verifying_fails():
    samples = timed_samples(RESET_309)
    old = samples[2].check_at  # the check of the boot before the cut
    samples = _replace(samples, -1, check_at=old)
    ok, detail = registrywatch.offered_verdict(samples, the_cut(RESET_309))
    assert not ok and "with no check time after the cut" in detail


def test_offered_with_no_verifying_read_fails_even_with_a_new_check_time():
    samples = [s for s in timed_samples(RESET_309) if s.check != "verifying"]
    ok, detail = registrywatch.offered_verdict(samples, the_cut(RESET_309))
    assert not ok and "before any read said verifying" in detail


@pytest.mark.parametrize("offered", [None, "yes"])
def test_an_offered_field_that_is_not_false_counts_as_offered(offered):
    samples = _replace(timed_samples(RESET_309), 3, offered=offered)
    assert not registrywatch.offered_verdict(samples, the_cut(RESET_309))[0]


def test_an_unreadable_read_in_the_window_fails():
    samples = _replace(timed_samples(RESET_309), 3, error="URLError: timed out", condition=None, offered=None)
    ok, detail = registrywatch.offered_verdict(samples, the_cut(RESET_309))
    assert not ok and "unreadable (URLError: timed out), so whether the board was offered then is not known" in detail


def test_a_watch_that_ends_before_the_board_is_offered_again_passes_and_says_so():
    samples = timed_samples(RESET_309)[:-1]
    ok, detail = registrywatch.offered_verdict(samples, the_cut(RESET_309))
    assert ok and "the board was not offered again before the watch ended" in detail


def test_no_read_after_the_cut_or_no_time_fails():
    samples = timed_samples(RESET_309)
    assert not registrywatch.offered_verdict(samples[:2], the_cut(RESET_309))[0]
    untimed = [dataclasses.replace(s, at=None) for s in samples]
    assert "has no time" in registrywatch.offered_verdict(untimed, the_cut(RESET_309))[1]


@pytest.mark.parametrize(
    ("off_at", "near", "cut"),
    [
        ("00:07:27", "2026-12-24T00:07:26", "2026-12-24T00:07:27"),
        ("23:59:59", "2026-12-25T00:00:01", "2026-12-24T23:59:59"),  # the click just before midnight
        ("00:00:01", "2026-12-24T23:59:58", "2026-12-25T00:00:01"),
    ],
)
def test_the_cut_is_put_on_the_day_nearest_the_watch(off_at, near, cut):
    near = datetime.datetime.fromisoformat(near + "+00:00")
    assert registrywatch.cut_time(off_at, near) == datetime.datetime.fromisoformat(cut + "+00:00")


def test_the_journey_places_the_window_at_the_gateways_off_line_or_fails():
    cycle, why = pagestate.power_cycle(log_text(RESET_309, "B"))
    assert cycle is not None, why
    samples = timed_samples(RESET_309)
    ok, detail = journeys.registry_offered([cycle], samples)
    assert ok and detail.startswith("the gateway cut the power at 00:07:27 UTC")
    assert journeys.registry_offered([], samples) == (
        False, "the gateway's off line was not read, so the cut cannot be placed")
    assert journeys.registry_offered([cycle], []) == (False, "the registry was never read with a time")


def test_a_watch_that_ends_before_the_flip_bound_says_so_and_does_not_blame_the_registry():
    """Delta review of PR 109: a test that stopped within seconds of the cut ends the watch before the bound."""
    cut = the_cut(RESET_309)
    early = [s for s in filled(RESET_309) if s.at < cut + datetime.timedelta(seconds=2)]
    ok, detail = registrywatch.offered_verdict(early, cut)
    assert not ok and "the watch ended at 00:07:28" in detail and "so whether it did is not known" in detail
