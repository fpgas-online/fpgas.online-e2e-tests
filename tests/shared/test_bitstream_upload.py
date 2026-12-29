"""Can a person upload a bitstream through the form and see it running?

The claim is the site's answer. The ground truth is that the file really landed
on the Pi at the right size and just now, that openFPGALoader really programmed
the part, and that the LEDs visibly changed and are now moving.

What is loaded, and how, comes from the FPGA type the site shows for the board:
a plain load (journeys.LOADABLE), or for an Acorn CLE-215+ its own recipe with
gates (e2e.acorn). A type with neither skips the test rather than guessing, and
so does an Acorn whose card is not a converted CLE-215+, before anything is
uploaded.
"""

import pytest

from e2e import acorn, journeys
from e2e.picker import named
from e2e.presscheck import InUseBeforePress
from tests.busy import skip_for_busy_terminal


@pytest.mark.live
@pytest.mark.disruptive
def test_uploaded_bitstream_programs_the_fpga_and_changes_the_leds(board_page, evidence):
    session = board_page()
    if not journeys.can_upload(session.board):
        pytest.skip(journeys.no_bitstream_reason(session.board))
    try:
        journeys.upload_programs_the_board(session, evidence)
    except InUseBeforePress as exc:  # read in use just before a press, which was not made (issue 146)
        skip_for_busy_terminal(evidence, exc)
    except acorn.CardNotEligible as exc:
        if evidence.failures:  # a skip must not hide what already did not hold
            raise
        pytest.skip(f"{named(session.board)}: {exc}")
