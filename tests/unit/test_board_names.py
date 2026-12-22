"""--boards names hardware by its label, resolved through the site's registry (#62)."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from e2e import board_names
from e2e.board_names import BoardNameError, resolve, wanted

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


def test_the_fixture_holds_only_the_fields_board_names_reads():
    doc = json.loads(REGISTRY)
    assert {k for m in doc["machines"] for k in m} == {"hostname", "label", "condition", "boards"}
    assert {k for m in doc["machines"] for b in m["boards"] for k in b} == {"label"}
    assert board_names.machines(REGISTRY)  # and it parses
