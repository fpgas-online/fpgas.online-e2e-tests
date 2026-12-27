"""Bitstreams the upload check loads that come from a release of fpgas-online/fpgas.online-test-designs.

Nothing new is committed to `fixtures/`. Each entry is pinned by the release tag and by the SHA-256 that the release's
own `SHA256SUMS` asset gives for the file (the API gives assets no digest). `fetch` downloads into a cache directory
and refuses, loudly, a file whose hash differs: from the network, and from the cache.
"""

from __future__ import annotations

import hashlib
import os
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

REPO = "fpgas-online/fpgas.online-test-designs"
# The repo's `tmp/` is ignored by git. Never /tmp.
DEFAULT_CACHE = Path(__file__).parents[1] / "tmp" / "release-fixtures"


class ReleaseFixture(NamedTuple):
    tag: str
    asset: str
    sha256: str  # from the release's SHA256SUMS asset
    size: int

    @property
    def url(self) -> str:
        return f"https://github.com/{REPO}/releases/download/{self.tag}/{self.asset}"


class FixtureHashMismatch(RuntimeError):
    """A file's SHA-256 is not the pinned one. Nothing was kept."""


# Keyed by (FPGA type, variant).
#
# NOT in journeys.LOADABLE, on purpose: the Acorn is loaded only by its recipe with gates (e2e.acorn: detach from the
# PCIe bus, gpiochip0, load, rescan), which journeys.acorn_fixture_for hands this entry to. Listed there, it would let
# the plain journey try a one-command `openFPGALoader` on an Acorn. The Arty fixture stays the local file,
# fixtures/counter_test/top.bit.
RELEASE_FIXTURES: dict[tuple[str, str], ReleaseFixture] = {
    # load.md step 5's ready design (the fpgas.online Acorn design), for a converted CLE-215+. Hash and size: line
    # "2cf44748...  acorn-cle-215p-sqrl_acorn.bit" of the SHA256SUMS asset of this tag, and the asset's size in the API.
    ("acorn", "cle-215p"): ReleaseFixture(
        tag="vivado-bitstreams-acorn-pcie-20261001-ge568a408e7bd",
        asset="acorn-cle-215p-sqrl_acorn.bit",
        sha256="2cf44748d5df2aa0dbff5b1bbb920dc15b1ade7171923febbe887f590a15f57d",
        size=2281457,
    ),
}


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _download(url: str, dest: Path) -> None:
    with urllib.request.urlopen(url, timeout=120) as response, dest.open("wb") as out:  # noqa: S310 - https, fixed host
        while block := response.read(1 << 20):
            out.write(block)


def verify(path: Path, fixture: ReleaseFixture) -> None:
    """Raise FixtureHashMismatch unless the file is the pinned one."""
    actual = sha256_of(path)
    if actual != fixture.sha256 or path.stat().st_size != fixture.size:
        raise FixtureHashMismatch(
            f"{fixture.asset} of {fixture.tag}: expected sha256 {fixture.sha256} ({fixture.size} bytes), "
            f"got {actual} ({path.stat().st_size} bytes)"
        )


def fetch(
    fixture: ReleaseFixture,
    cache: Path = DEFAULT_CACHE,
    download: Callable[[str, Path], None] = _download,
) -> Path:
    """The pinned file, from the cache when it is there and still matches, else downloaded and checked.

    A cached file that no longer matches is an error, not a reason to download again: something changed it.
    A download that does not match is deleted and raises.
    """
    target = cache / fixture.tag / fixture.asset
    if target.exists():
        verify(target, fixture)
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f"{target.name}.{os.getpid()}.part")
    try:
        download(fixture.url, partial)
        verify(partial, fixture)
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    return target
