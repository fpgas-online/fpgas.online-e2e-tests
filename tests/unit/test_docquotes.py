"""e2e/docquotes.py: every quote is word for word in the files that quote it, and a page that drops one is caught."""

from pathlib import Path

import pytest

from e2e import docquotes
from e2e.docquotes import QUOTES, Quote, flat, missing, says

ROOT = Path(__file__).parents[2]


@pytest.mark.parametrize("quote", QUOTES, ids=lambda q: q.text[:40])
def test_each_quote_is_word_for_word_in_every_file_that_quotes_it(quote):
    for path in quote.used_in:
        assert flat(quote.text) in flat((ROOT / path).read_text()), f"{path} does not quote {quote.text!r}"


@pytest.mark.parametrize("quote", QUOTES, ids=lambda q: q.text[:40])
def test_each_quote_says_why_its_words_matter_and_names_a_known_page(quote):
    assert quote.why and quote.used_in
    assert quote.page in {docquotes.LOAD, docquotes.GPIOCHIP0, docquotes.DESIGN}


def test_line_breaks_links_and_comment_markers_are_not_changes_of_words():
    page = "The ready design has a bridge\nthere, [UARTBone](uartbone.md), and  no console, so it gives no prompt.\n"
    assert missing(QUOTES[-1:], {docquotes.LOAD: page}) == []
    comment = '# The page: "The ready design has a bridge there, UARTBone,\n# and no console, so it gives no prompt."'
    assert flat(QUOTES[-1].text) in flat(comment)


def test_there_are_quotes_to_check():
    assert len(QUOTES) >= 6


def test_a_page_that_rewords_a_quote_loses_it():
    quote = Quote(docquotes.LOAD, "Wait one second, then rescan the bus.", ("e2e/acorn.py",), "why")
    assert missing([quote], {docquotes.LOAD: "7. Wait a second, then rescan the bus."}) == [quote]
    assert missing([quote], {docquotes.LOAD: "7. Wait one second, then rescan the bus. Then list it."}) == []


def test_a_quote_must_stand_between_word_boundaries():
    assert not says("then rescan the buses twice.", "rescan the bus")
    # a whole sentence, capital to full stop, cannot be found in a page that turned its meaning round
    assert not says("Never load the design into SRAM with it.", "Load the design into SRAM with it.")
    assert says("Then rescan the bus.", "rescan the bus")


def test_bold_on_the_page_is_not_a_change_of_words():
    assert says("1. Upload it with the page's **upload** button.", "Upload it with the page's upload button.")
