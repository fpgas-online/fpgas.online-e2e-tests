"""The board list's reads during a Reset (e2e.registrywatch.read_listing and listed_verdict; e2e-tests issue 108).

The /fpgas/ page lists only the boards the site offers, by a reader of its own (site issue 331), so a Reset's board
must be absent from it from the cut until the registry offers it again. The registry's side is the real record of
24 Dec 2026 (fixtures/pagestate, reset-309), with its unlogged reads put back; the list's reads are made to follow it.
"""

from __future__ import annotations

import dataclasses
import datetime
import time

import pytest

from e2e import journeys, registrywatch
from tests.unit.test_pagestate import RESET_309, filled, recorded_rows, registry_document, the_cut

HOST = "pi-sw2-p44"
CARD = """
<div class="board" data-hostname="{host}">
  <h1>acorn-olive</h1>
  <p class="type">Acorn CLE-215+</p>
  <a class="use" href="{host}.html">Use this board</a>
  <video id="video-player{port}"></video>
</div>
"""
LAG = datetime.timedelta(seconds=0.3)  # a list read begins this long after the registry read of its round
TAKES = datetime.timedelta(seconds=0.3)  # and takes this long


def page(*hosts: str) -> str:
    return "<main>" + "".join(CARD.format(host=h, port=h.rsplit("p", 1)[1]) for h in hosts) + "</main>"


def following(samples: list[registrywatch.Sample]) -> list[registrywatch.Listing]:
    """One list read in each round, just after the registry's, listing the board when the registry offered it."""
    return [registrywatch.Listing(s.t + LAG.total_seconds(), bool(s.offered), at=s.at + LAG, done=s.at + LAG + TAKES)
            for s in samples]


# -- one read ---------------------------------------------------------------------------------------------------------

def test_a_card_for_the_board_is_listed_and_none_is_not():
    assert registrywatch.read_listing(page(HOST, "pi-sw2-p45"), HOST, 1.0).listed is True
    assert registrywatch.read_listing(page("pi-sw2-p45"), HOST, 1.0).listed is False
    assert registrywatch.read_listing(page(), HOST, 1.0).listed is False


def test_a_list_that_cannot_be_read_is_an_unreadable_read():
    broken = registrywatch.read_listing(page(HOST).replace("<h1>acorn-olive</h1>", ""), HOST, 1.0)
    assert broken.listed is None and "cannot be read" in broken.error
    twice = registrywatch.read_listing(page(HOST, HOST), HOST, 1.0)
    assert twice.listed is None and twice.error == f"2 cards for {HOST}"


# -- the verdict ------------------------------------------------------------------------------------------------------

def test_a_list_that_follows_the_registry_passes_and_prints_its_changes():
    samples, cut = filled(RESET_309), the_cut(RESET_309)
    ok, detail = registrywatch.listed_verdict(following(samples), samples, cut)
    assert ok, detail
    assert detail.startswith("the gateway cut the power at 00:07:27 UTC; "
                             "the board list left it out from 00:07:30.1 UTC")
    again = "with the registry offering it again at 00:09:05.2 UTC (+98 s): operational, offered True, check pass"
    assert again in detail
    assert f"the list changed ({registrywatch.LISTED_FROM}), in {len(samples)} reads: " in detail
    assert "00:09:05.5 UTC (+99 s): listed" in detail


def test_one_read_that_lists_the_board_while_the_registry_says_not_offered_fails():
    """fo-visitor's race (site issue 331): the new boot's first beat committed mid-read offers the board once."""
    samples, cut = filled(RESET_309), the_cut(RESET_309)
    listings = following(samples)
    i = next(i for i, x in enumerate(listings) if x.at >= cut + datetime.timedelta(seconds=61))
    listings[i] = dataclasses.replace(listings[i], listed=True)
    ok, detail = registrywatch.listed_verdict(listings, samples, cut)
    assert not ok
    assert f"{listings[i].said()}, while the registry, read after this read ended, said " in detail
    assert "offered while the board was off or not yet checked" in detail


def test_a_list_that_offers_the_board_before_the_registry_does_fails():
    samples, cut = filled(RESET_309), the_cut(RESET_309)
    listings = following(samples)
    before = [s for s in samples if s.offered is not True or s.at < cut]  # the registry's watch ended before its offer
    listings[-1] = dataclasses.replace(listings[-1], listed=True)
    ok, detail = registrywatch.listed_verdict(listings, before, cut)
    assert not ok and "the registry did not offer it again while the watch ran" in detail


def test_the_registrys_own_lag_after_the_cut_does_not_let_the_list_offer_the_board():
    """The registry still offers the board for a read or two after the cut (PR 109's review); an offer from the list
    then is not the registry's re-offer."""
    samples, cut = filled(RESET_309), the_cut(RESET_309)
    lag = next(s for s in samples if s.at >= cut + datetime.timedelta(seconds=1) and s.offered is True)
    listings = [
        registrywatch.Listing(0.0, True, at=cut - datetime.timedelta(seconds=1), done=cut - TAKES),
        registrywatch.Listing(1.0, False, at=cut + datetime.timedelta(seconds=0.5), done=cut + 2 * TAKES),
        registrywatch.Listing(2.0, True, at=lag.at + LAG, done=lag.at + LAG + TAKES),
    ]
    ok, detail = registrywatch.listed_verdict(listings, samples, cut)
    assert not ok and "offered while the board was off or not yet checked" in detail


def round_before_the_reoffer(samples, listings):
    reoffer = next(i for i, s in enumerate(samples) if s.offered is True and s.condition == "operational" and s.t > 10)
    return reoffer, reoffer - 1


def test_a_check_that_passes_between_the_registry_read_and_the_list_read_of_one_round_is_no_fault():
    """Review of PR 116: the round's registry read says offered False, its list read, a moment later, lists the board;
    the next registry read offers it. A correct site does that whenever the check passes inside one round."""
    samples, cut = filled(RESET_309), the_cut(RESET_309)
    listings = following(samples)
    _, before = round_before_the_reoffer(samples, listings)
    assert samples[before].offered is False
    listings[before] = dataclasses.replace(listings[before], listed=True)
    ok, detail = registrywatch.listed_verdict(listings, samples, cut)
    assert ok, detail
    assert f"then {listings[before].said()}, with the registry offering it again at 00:09:05.2 UTC" in detail


def test_a_listing_two_rounds_ahead_of_the_registry_fails():
    samples, cut = filled(RESET_309), the_cut(RESET_309)
    listings = following(samples)
    _, before = round_before_the_reoffer(samples, listings)
    listings[before - 1] = dataclasses.replace(listings[before - 1], listed=True)
    ok, detail = registrywatch.listed_verdict(listings, samples, cut)
    assert not ok and f"while the registry, read after this read ended, said {samples[before].said()}" in detail


def test_an_unreadable_registry_read_between_a_listing_and_the_reoffer_fails():
    """Review of PR 116: a listing two rounds ahead, with the registry read between unreadable, is not known to be
    one round ahead, so it fails rather than passing on the missing read."""
    samples, cut = filled(RESET_309), the_cut(RESET_309)
    listings = following(samples)
    _, before = round_before_the_reoffer(samples, listings)
    listings[before - 1] = dataclasses.replace(listings[before - 1], listed=True)
    samples[before] = dataclasses.replace(samples[before], offered=None, condition=None, error="URLError: timed out")
    ok, detail = registrywatch.listed_verdict(listings, samples, cut)
    assert not ok and "so whether the list was ahead of it then is not known" in detail


def test_a_registry_read_between_a_listing_and_the_reoffer_that_does_not_say_offered_fails():
    """Review of docs PR 414: a row with no `offered` there is no evidence the list was only one round ahead."""
    samples, cut = filled(RESET_309), the_cut(RESET_309)
    listings = following(samples)
    _, before = round_before_the_reoffer(samples, listings)
    listings[before - 1] = dataclasses.replace(listings[before - 1], listed=True)
    samples[before] = dataclasses.replace(samples[before], offered=None)
    ok, detail = registrywatch.listed_verdict(listings, samples, cut)
    assert not ok and "so whether the list was ahead of it then is not known" in detail


def test_the_longest_gap_is_printed_when_the_list_never_leaves_the_board_out():
    """Review of docs PR 414: the gap is printed on every path, not only after the list's flip."""
    samples, cut = filled(RESET_309), the_cut(RESET_309)
    gaps = [(b.at - a.at).total_seconds() for a, b in zip(samples, samples[1:])]
    listings = [dataclasses.replace(x, listed=True) for x in following(samples)]
    ok, detail = registrywatch.listed_verdict(listings, samples, cut)
    assert not ok and "did not leave the board out" in detail
    assert detail.endswith(f"; the longest gap between two registry reads: {max(gaps):.1f} s")
    short = [x for x in listings if x.at < cut + datetime.timedelta(seconds=5)]
    ok, detail = registrywatch.listed_verdict(short, samples, cut)
    assert not ok and "so whether it did is not known" in detail and "the longest gap between" in detail


def test_a_registry_that_drops_the_board_after_its_reoffer_is_not_judged_here():
    """offered_verdict judges only the first re-offer, and so does the list's claim."""
    samples, cut = filled(RESET_309), the_cut(RESET_309)
    reoffer, _ = round_before_the_reoffer(samples, following(samples))
    last = samples[-1]
    dropped = [*samples, dataclasses.replace(last, t=last.t + 1, at=last.at + datetime.timedelta(seconds=1),
                                             offered=False, condition="checking")]
    ok, detail = registrywatch.listed_verdict(following(samples), dropped, cut)
    assert ok, detail


def test_the_longest_gap_between_registry_reads_is_printed():
    samples, cut = filled(RESET_309), the_cut(RESET_309)
    gaps = [(b.at - a.at).total_seconds() for a, b in zip(samples, samples[1:])]
    detail = registrywatch.listed_verdict(following(samples), samples, cut)[1]
    assert detail.endswith(f"; the longest gap between two registry reads: {max(gaps):.1f} s")


def test_a_list_that_does_not_leave_the_board_out_within_its_bound_fails():
    samples, cut = filled(RESET_309), the_cut(RESET_309)
    listings = [dataclasses.replace(x, listed=True) if x.at < cut + datetime.timedelta(seconds=12) else x
                for x in following(samples)]
    ok, detail = registrywatch.listed_verdict(listings, samples, cut)
    assert not ok and "did not leave the board out by 00:07:38 UTC (10 s after the off line's second)" in detail


def test_an_unreadable_list_read_in_the_window_fails_and_one_before_it_does_not():
    samples, cut = filled(RESET_309), the_cut(RESET_309)
    listings = following(samples)
    early = dataclasses.replace(listings[0], listed=None, error="URLError: timed out")
    assert registrywatch.listed_verdict([early, *listings[1:]], samples, cut)[0]
    i = next(i for i, x in enumerate(listings) if x.at >= cut + datetime.timedelta(seconds=30))
    listings[i] = dataclasses.replace(listings[i], listed=None, error="URLError: timed out")
    ok, detail = registrywatch.listed_verdict(listings, samples, cut)
    assert not ok and "so whether the board was listed then is not known" in detail


def test_a_watch_that_ends_before_the_board_is_listed_again_passes_and_says_so():
    samples, cut = filled(RESET_309), the_cut(RESET_309)
    listings = [x for x in following(samples) if x.at < cut + datetime.timedelta(seconds=40)]
    ok, detail = registrywatch.listed_verdict(listings, samples, cut)
    assert ok and "it was not listed again before the watch ended" in detail


def test_a_list_read_with_no_time_cannot_place_the_window():
    samples, cut = filled(RESET_309), the_cut(RESET_309)
    listings = following(samples)
    listings[3] = dataclasses.replace(listings[3], done=None)
    detail = registrywatch.listed_verdict(listings, samples, cut)[1]
    assert "has no time" in detail and "the longest gap between two registry reads" in detail


def test_the_journey_needs_the_off_line_and_a_timed_read():
    samples = filled(RESET_309)
    assert journeys.board_list_offered([], samples, following(samples)) == (
        False, "the gateway's off line was not read, so the cut cannot be placed")


# -- the watch ------------------------------------------------------------------------------------------------------

def test_the_watch_reads_the_board_list_after_each_registry_read(monkeypatch):
    rows = recorded_rows(RESET_309)

    def fetch(url):
        if url == "https://welland.fpgas.online/fleet/registry.json":
            return registry_document(rows[0])
        assert url == "https://welland.fpgas.online/fpgas/"
        return page(HOST)

    monkeypatch.setattr(registrywatch, "PERIOD", 0.01)
    watch = registrywatch.RegistryWatch("https://welland.fpgas.online/", HOST, fetch=fetch)
    watch.start()
    deadline = time.monotonic() + 10
    while len(watch.listings) < 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    samples = watch.stop()
    listings = list(watch.listings)
    assert len(listings) >= 3 and all(x.listed is True and not x.error for x in listings)
    assert all(x.at <= x.done for x in listings)
    assert samples[0].at <= listings[0].at


@pytest.mark.parametrize("failure", [OSError("unreachable"), ValueError("bad")])
def test_a_list_that_cannot_be_fetched_is_a_read_with_its_error(monkeypatch, failure):
    rows = recorded_rows(RESET_309)

    def fetch(url):
        if url.endswith("/registry.json"):
            return registry_document(rows[0])
        raise failure

    monkeypatch.setattr(registrywatch, "PERIOD", 0.01)
    watch = registrywatch.RegistryWatch("https://welland.fpgas.online", HOST, fetch=fetch)
    watch.start()
    deadline = time.monotonic() + 10
    while not watch.listings and time.monotonic() < deadline:
        time.sleep(0.01)
    watch.stop()
    first = watch.listings[0]
    assert first.listed is None and type(failure).__name__ in first.error and first.done is not None
