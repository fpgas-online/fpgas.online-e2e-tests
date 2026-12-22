"""--boards names hardware by its label, resolved through the site's registry (#62)."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from e2e import board_names
from e2e.board_names import BoardNameError, mismatch, mismatch_now, resolve, wanted

ROOT = Path(__file__).resolve().parents[2]
# welland's /fleet/registry.json of 23 Dec 2026, trimmed to the fields board_names reads.
REGISTRY = (ROOT / "fixtures/json/welland-registry-2026-12-23.json").read_text()
AT = datetime(2026, 12, 22, 22, 32, 26, tzinfo=timezone.utc)


def test_a_boards_label_resolves_to_where_it_is_now_and_says_so_with_the_time():
    out = resolve({"acorn-sycamore 0x0058cc8664b04854"}, REGISTRY, AT)
    assert out.hostnames == {"pi-sw2-p43"}
    assert out.lines == ["--boards 'acorn-sycamore 0x0058cc8664b04854': acorn-sycamore 0x0058cc8664b04854 on Pi 5 2 GB "
                         "a01e40441f959c20 is at pi-sw2-p43 (the site's registry, read 2026-12-22 22:32:26 UTC)"]


def test_a_pis_label_and_the_whole_label_resolve_too():
    assert resolve({"Pi 5 2 GB a01e40441f959c20"}, REGISTRY, AT).hostnames == {"pi-sw2-p43"}
    whole = "acorn-sycamore 0x0058cc8664b04854 on Pi 5 2 GB a01e40441f959c20"
    assert resolve({whole}, REGISTRY, AT).hostnames == {"pi-sw2-p43"}


def test_a_label_that_matches_nothing_stops_the_run_naming_it():
    with pytest.raises(BoardNameError, match=r"'acorn-nowhere 0x00' matches no machine's label or hostname"):
        resolve({"acorn-nowhere 0x00"}, REGISTRY, AT)


def test_a_label_two_present_machines_carry_stops_the_run():
    doc = json.loads(REGISTRY)
    twins = [m for m in doc["machines"] if any(b["label"] == "TT FPGA a2961e5cac65b25f" for b in m["boards"])]
    assert len(twins) == 2  # as welland's registry has it today
    for m in twins:
        m["condition"] = "operational"
    with pytest.raises(BoardNameError, match=r"matches 2 machines by label .*name one by a label that is only its own"):
        resolve({"TT FPGA a2961e5cac65b25f"}, json.dumps(doc), AT)


def test_a_label_only_a_missing_machine_carries_stops_the_run():
    missing = next(m for m in json.loads(REGISTRY)["machines"] if m["condition"] == "missing")
    with pytest.raises(BoardNameError, match=r"matches only a machine the registry marks missing"):
        resolve({missing["label"]}, REGISTRY, AT)


def test_a_hostname_is_accepted_only_for_a_present_machine_and_its_label_is_printed():
    # pi-sw2-p11 is claimed by a present Pi 3 and a missing Pi 5 in welland's registry: the present one is there.
    out = resolve({"pi-sw2-p11"}, REGISTRY, AT)
    assert out.hostnames == {"pi-sw2-p11"}
    assert "is a hostname, a switch port: TT chip ab2a48a7ee008dd9 on Pi 3 Model B+ 1 GB 00000000665fad00 is at it" in (
        out.lines[0])
    assert out.lines[0].endswith("name the hardware by its label instead")
    with pytest.raises(BoardNameError, match="matches only a machine the registry marks missing"):
        resolve({"pi-sw2-p48"}, REGISTRY, AT)  # three machines, all missing
    with pytest.raises(BoardNameError, match="matches no machine"):
        resolve({"pi-sw9-p99"}, REGISTRY, AT)


def test_a_text_that_is_not_the_registry_stops_the_run():
    with pytest.raises(BoardNameError, match="is not the registry document"):
        resolve({"x"}, "<html>502</html>", AT)


def test_wanted_reads_the_registry_once_and_only_when_boards_are_named():
    reads = []

    def fetch(url):
        reads.append(url)
        return REGISTRY

    assert wanted(set(), "https://welland.fpgas.online", fetch).hostnames == frozenset() and reads == []
    out = wanted({"acorn-sycamore 0x0058cc8664b04854", "Pi 3 Model B+ 1 GB 00000000665fad00"},
                 "https://welland.fpgas.online", fetch, now=lambda: AT)
    assert out.hostnames == {"pi-sw2-p43", "pi-sw2-p11"}
    assert reads == ["https://welland.fpgas.online/fleet/registry.json"]


def test_wanted_stops_the_run_when_the_registry_cannot_be_read():
    def fetch(url):
        raise OSError("timed out")

    with pytest.raises(BoardNameError, match=r"could not be read: timed out"):
        wanted({"acorn-sycamore 0x0058cc8664b04854"}, "https://welland.fpgas.online", fetch)


def test_the_fixture_holds_only_the_fields_board_names_and_protection_read():
    doc = json.loads(REGISTRY)
    assert {k for m in doc["machines"] for k in m} == {"hostname", "label", "serial", "condition", "boards"}
    assert {k for m in doc["machines"] for b in m["boards"] for k in b} == {"label"}
    assert board_names.machines(REGISTRY)  # and it parses


def _doc_with(change):
    doc = json.loads(REGISTRY)
    change(doc["machines"])
    return json.dumps(doc)


def test_a_label_whose_hostname_another_present_machine_claims_stops_the_run():
    """Review of #62 (H1): the run would test whichever machine is at the port, not the one named."""
    def both_present(machines):
        for m in machines:
            if m["hostname"] == "pi-sw2-p35":
                m["condition"] = "operational"

    text = _doc_with(both_present)
    machines = json.loads(REGISTRY)["machines"]
    gone = next(m for m in machines if m["hostname"] == "pi-sw2-p35" and m["condition"] == "missing")
    with pytest.raises(BoardNameError, match=r"at pi-sw2-p35, which the site's registry also gives to .*be told"):
        resolve({gone["label"]}, text, AT)


def test_a_machine_with_no_hostname_still_counts_and_cannot_be_resolved_alone():
    """Review of #62 (M3): dropped, it made a label two machines carry look like one machine's."""
    def twin_without_hostname(machines):
        twin = dict(next(m for m in machines if m["hostname"] == "pi-sw2-p43"), hostname=None, serial="ffff")
        machines.append(twin)

    with pytest.raises(BoardNameError, match=r"matches 2 machines by label .*no hostname"):
        resolve({"acorn-sycamore 0x0058cc8664b04854"}, _doc_with(twin_without_hostname), AT)

    def no_hostname(machines):
        next(m for m in machines if m["hostname"] == "pi-sw2-p43")["hostname"] = "  "

    with pytest.raises(BoardNameError, match=r"gives no hostname .*where it is cannot be told"):
        resolve({"acorn-sycamore 0x0058cc8664b04854"}, _doc_with(no_hostname), AT)


def test_a_hostname_is_matched_after_stripping_and_a_machine_with_no_label_is_described():
    def padded_and_unlabelled(machines):
        m = next(m for m in machines if m["hostname"] == "pi-sw2-p43")
        m["hostname"], m["label"], m["boards"] = " pi-sw2-p43 ", None, []

    out = resolve({"pi-sw2-p43"}, _doc_with(padded_and_unlabelled), AT)
    assert out.hostnames == {"pi-sw2-p43"}
    assert "a switch port: a machine with no label (serial a01e40441f959c20) is at it" in out.lines[0]


def test_what_was_resolved_is_kept_with_its_serial():
    out = resolve({"acorn-sycamore 0x0058cc8664b04854"}, REGISTRY, AT)
    machine = out.machines["pi-sw2-p43"]
    assert (machine.serial, machine.label) == ("a01e40441f959c20",
                                               "acorn-sycamore 0x0058cc8664b04854 on Pi 5 2 GB a01e40441f959c20")


def test_a_board_whose_label_changed_since_the_start_is_not_tested_as_the_one_named():
    out = resolve({"acorn-sycamore 0x0058cc8664b04854"}, REGISTRY, AT)
    assert mismatch(out, "pi-sw2-p43", "acorn-sycamore 0x0058cc8664b04854 on Pi 5 2 GB a01e40441f959c20") == ""
    assert mismatch(out, "pi-sw2-p10", None) == ""  # not a board --boards named
    said = mismatch(out, "pi-sw2-p43", "Pi 4 Model B 2 GB 10000000de0c73e5")
    assert said.startswith("--boards named acorn-sycamore 0x0058cc8664b04854 on Pi 5 2 GB a01e40441f959c20, at "
                           "pi-sw2-p43 when the run started; the site's registry now gives pi-sw2-p43 'Pi 4 Model B")
    assert "now gives pi-sw2-p43 no single label" in mismatch(out, "pi-sw2-p43", None)


def test_mismatch_now_reads_the_registry_again_and_refuses_a_changed_or_unreadable_one():
    """The audit's check before each named board is opened (review of #62, LOW 2)."""
    out = resolve({"acorn-sycamore 0x0058cc8664b04854"}, REGISTRY, AT)
    reads = []

    def fetch(path):
        reads.append(path)
        return REGISTRY

    assert mismatch_now(out, "pi-sw2-p43", fetch) == "" and reads == ["/fleet/registry.json"]
    assert mismatch_now(out, "pi-sw2-p10", fetch) == "" and len(reads) == 1  # not named: no read

    def swapped(machines):
        next(m for m in machines if m["hostname"] == "pi-sw2-p43")["hostname"] = "pi-sw2-p44"

    moved = _doc_with(swapped)
    assert "now gives pi-sw2-p43 no single label" in mismatch_now(out, "pi-sw2-p43", lambda path: moved)

    def down(path):
        raise RuntimeError("https://welland.fpgas.online/fleet/registry.json answered 502")

    assert "could not be read to check that pi-sw2-p43 is still acorn-sycamore" in mismatch_now(out, "pi-sw2-p43", down)
