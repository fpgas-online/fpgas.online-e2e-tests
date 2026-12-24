"""The two things a board page has to give you before anything else matters:
a terminal you can type in, and a camera you can watch.

Every other test in the suite builds on these, so when something deeper fails
this test says whether the foundation was sound. It deliberately does not care
which FPGA is fitted, so it runs on any board on any site.
"""

import pytest

from e2e import journeys
from tests.busy import on_an_idle_board


@pytest.mark.live
def test_a_board_page_gives_you_a_live_camera_and_a_working_terminal(board_page, evidence):
    def journey(session):
        journeys.camera_is_live(session, evidence)
        journeys.camera_and_terminal_are_large_enough(session, evidence)
        journeys.terminal_reaches_the_board(session, evidence)
        # What the page says of the board and of its own connection (issue 91): last, so the heartbeat's wait
        # overlaps the steps above.
        journeys.state_line_says_ready(session, evidence)
        journeys.status_log_stays_connected(session, evidence)

    # A visitor on the shared terminal: nothing typed, and the next idle board
    # of the same kind is tested; a skip only when there is none. A dead
    # terminal is not this: it fails as it always did.
    on_an_idle_board(board_page, evidence, journey)
