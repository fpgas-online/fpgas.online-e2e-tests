import hashlib

import pytest

from e2e import releasefixtures as rf

DATA = b"a bitstream"
FIXTURE = rf.ReleaseFixture("tag-1", "x.bit", hashlib.sha256(DATA).hexdigest(), len(DATA))


class Net:
    def __init__(self, content=DATA):
        self.content, self.calls = content, []

    def __call__(self, url, dest):
        self.calls.append(url)
        dest.write_bytes(self.content)


def test_a_matching_download_is_kept(tmp_path):
    net = Net()
    path = rf.fetch(FIXTURE, tmp_path, net)
    assert path.read_bytes() == DATA
    assert path == tmp_path / "tag-1" / "x.bit"
    assert net.calls == [f"https://github.com/{rf.REPO}/releases/download/tag-1/x.bit"]


def test_a_hash_mismatch_raises_and_keeps_nothing(tmp_path):
    with pytest.raises(rf.FixtureHashMismatch, match="expected sha256"):
        rf.fetch(FIXTURE, tmp_path, Net(b"another file!"))
    assert list(tmp_path.rglob("*.bit*")) == []


def test_the_cache_is_reused(tmp_path):
    net = Net()
    rf.fetch(FIXTURE, tmp_path, net)
    rf.fetch(FIXTURE, tmp_path, net)
    assert len(net.calls) == 1


def test_a_cached_file_that_changed_raises_rather_than_downloading_again(tmp_path):
    net = Net()
    path = rf.fetch(FIXTURE, tmp_path, net)
    path.write_bytes(b"tampered....")
    with pytest.raises(rf.FixtureHashMismatch):
        rf.fetch(FIXTURE, tmp_path, net)
    assert len(net.calls) == 1


def test_the_acorn_entry_is_pinned_to_the_release_sums():
    fixture = rf.RELEASE_FIXTURES[("acorn", "cle-215p")]
    assert fixture.tag == "vivado-bitstreams-acorn-pcie-20261001-ge568a408e7bd"
    assert fixture.asset == "acorn-cle-215p-sqrl_acorn.bit"
    assert fixture.sha256 == "2cf44748d5df2aa0dbff5b1bbb920dc15b1ade7171923febbe887f590a15f57d"
    assert fixture.size == 2281457


def test_the_acorn_goes_through_its_own_recipe_never_the_plain_load():
    from e2e import journeys
    from e2e.board import Board

    acorn = Board("acorn-sycamore", 37, "Acorn CLE-215+")
    assert "acorn" not in journeys.LOADABLE
    assert journeys.loadable_for(acorn) is None
    assert journeys.acorn_fixture_for(acorn) == rf.RELEASE_FIXTURES[("acorn", "cle-215p")]
    assert all(len(sha) == 64 for sha in (f.sha256 for f in rf.RELEASE_FIXTURES.values()))
