"""Does 'turn it off and on again' actually turn the board off and on again?

The claim is the status box. The ground truth is that the camera stops seeing
a live picture -- the camera runs on the Pi, so the feed dying IS the Pi
dying -- and that the Pi's own uptime went backwards afterwards.
"""

import pytest

from e2e import journeys
from e2e.presscheck import InUseBeforePress
from tests.busy import skip_for_busy_terminal


@pytest.mark.live
@pytest.mark.disruptive
def test_reset_button_power_cycles_the_board(board_page, evidence):
    session = board_page()
    try:
        journeys.reset_power_cycles_the_board(session, evidence)
    except InUseBeforePress as exc:  # read in use just before the press, which was not made (issue 146)
        skip_for_busy_terminal(evidence, exc)
