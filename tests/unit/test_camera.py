from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from e2e import camera, ocr
from e2e.camera import CameraNotShown, clock_advanced


def _solid(colour, size=(320, 200)):
    return Image.new("RGB", size, colour)


def _with_led(colour, size=(320, 200)):
    img = Image.new("RGB", size, "black")
    ImageDraw.Draw(img).rectangle([10, 170, 120, 195], fill=colour)
    return img


def test_identical_images_have_zero_difference():
    assert camera.difference(_solid("black"), _solid("black")) == 0.0


def test_black_and_white_are_maximally_different():
    assert camera.difference(_solid("black"), _solid("white")) > 0.99


def test_a_small_change_is_a_small_whole_image_difference():
    assert 0.0 < camera.difference(_with_led("black"), _with_led("red")) < 0.2


def test_restricting_to_the_led_region_amplifies_that_same_change():
    led = (0.0, 0.8, 0.45, 0.2)
    whole = camera.difference(_with_led("black"), _with_led("red"))
    region = camera.difference(_with_led("black"), _with_led("red"), region=led)
    assert region > whole * 3


def test_crop_fraction_takes_fractions_of_the_image():
    cropped = camera.crop_fraction(_solid("black", (400, 200)), 0.0, 0.0, 0.5, 0.25)
    assert cropped.size == (200, 50)


def test_images_of_different_sizes_are_compared_after_resizing():
    assert camera.difference(_solid("black", (320, 200)), _solid("black", (640, 400))) == 0.0


def test_clock_advanced_accepts_a_plausible_step():
    assert clock_advanced("05:44:25", "05:44:28", gap=3.0)


def test_clock_advanced_rejects_a_frozen_clock():
    assert not clock_advanced("05:44:25", "05:44:25", gap=3.0)


def test_clock_advanced_rejects_two_misreadings_of_the_same_frozen_clock():
    """OCR misreads the leading digit: '05:50:42' comes back as '25:50:42'.

    Asking only "did the string change?" lets noise counterfeit a live feed,
    which is the one thing this assertion exists to prove.
    """
    assert not clock_advanced("05:44:25", "25:44:25", gap=3.0)


def test_clock_advanced_rejects_time_running_backwards():
    assert not clock_advanced("05:44:28", "05:44:25", gap=3.0)


def test_clock_advanced_copes_with_midnight():
    assert clock_advanced("23:59:59", "0:00:02", gap=3.0)


def test_clock_advanced_needs_both_readings():
    assert not clock_advanced(None, "05:44:28", gap=3.0)
    assert not clock_advanced("05:44:25", None, gap=3.0)


def _frame(clock_step: int | None, size=(320, 200)):
    """A picture with a fake 'clock' in the clock region: a block whose
    position encodes the time, or nothing at all for a dark player."""
    img = Image.new("RGB", size, "black")
    if clock_step is not None:
        x = 4 + (clock_step % 20) * 3
        ImageDraw.Draw(img).rectangle([x, 4, x + 12, 16], fill="white")
    return img


class _FakeCamera:
    """A camera whose shots follow a script, then keep going in the same spirit.

    A fake that ran out and returned one frame forever would itself look
    exactly like a stuck picture, so after the script the clock keeps
    ticking (`then="ticking"`) or stays put (`then="stuck"`).
    """

    def __init__(self, steps, then="ticking"):
        self.steps = list(steps)
        self.then = then
        self.last = steps[-1]

    def shot(self):
        if self.steps:
            self.last = self.steps.pop(0)
        elif self.then == "ticking" and self.last is not None:
            self.last += 1
        return _frame(self.last)

    def shot_with_selector(self):
        return self.shot(), "#video-player1 video"

    def box_words(self):
        return None  # a page with no camera-lost box (site issue 333)

    _read = camera.Camera._read

    def check_stopped(self, *a, **k):
        return camera.Camera.check_stopped(self, *a, **k)


def test_check_stopped_does_not_fire_on_a_player_seeking_in_its_buffer(monkeypatch):
    """Measured on welland pi37: '15:59:01' -> '15:59:45' -> '15:59:13'.

    A stalled player that jumps to the live edge is not a board that lost
    power: the clock's pixels keep moving, however implausibly the digits
    read.
    """
    monkeypatch.setattr(camera.ocr, "read_clock", lambda _img: None)
    cam = _FakeCamera([1, 45, 13, 16, 19], then="ticking")
    stopped, detail = cam.check_stopped(timeout=0.5, gap=0.0)
    assert not stopped, detail


def test_check_stopped_fires_on_a_picture_that_really_sticks(monkeypatch):
    monkeypatch.setattr(camera.ocr, "read_clock", lambda _img: "15:59:07")
    cam = _FakeCamera([1, 4, 7, 7, 7, 7, 7, 7], then="stuck")
    stopped, detail = cam.check_stopped(timeout=1.0, gap=0.0)
    assert stopped
    assert "stuck at '15:59:07'" in detail
    assert "did not move" in detail


def test_check_stopped_does_not_fire_on_a_faint_clock_that_ocr_cannot_read(monkeypatch):
    """welland p33/p37: the digits are unreadable but plainly ticking."""
    monkeypatch.setattr(camera.ocr, "read_clock", lambda _img: None)
    cam = _FakeCamera([1, 2, 3, 4, 5, 6], then="ticking")
    stopped, _ = cam.check_stopped(timeout=0.3, gap=0.0)
    assert not stopped


def test_changed_fraction_counts_pixels_not_brightness():
    """A small LED in a big dark frame: the mean is nothing, the count is not."""
    fraction = camera.changed_fraction(_with_led("black"), _with_led("red"))
    assert abs(fraction - (111 * 26) / (320 * 200)) < 0.001


def test_changed_fraction_ignores_compression_noise():
    noisy = _solid((10, 10, 10))
    assert camera.changed_fraction(_solid("black"), noisy) == 0.0


def _scripted_reads(monkeypatch, readings, then=None):
    """Make OCR return `readings` in turn, then `then` (a repeated reading) forever."""
    queue = list(readings)
    monkeypatch.setattr(camera.ocr, "read_clock", lambda _img: queue.pop(0) if queue else then)


def test_check_stopped_does_not_take_an_unreadable_picture_as_evidence_of_stopping(monkeypatch):
    """Five Nones are five failures to read the overlay, not a board that lost power.

    The pixels do not move here either (a dark player), which is exactly the
    case that must still not be called stopped.
    """
    _scripted_reads(monkeypatch, [], then=None)
    cam = _FakeCamera([None] * 5, then="stuck")
    stopped, detail = cam.check_stopped(timeout=1.0, gap=0.0)
    assert not stopped
    assert "unreadable" in detail


def test_check_stopped_does_not_take_a_clock_that_goes_unreadable_as_stopped(monkeypatch):
    _scripted_reads(monkeypatch, ["15:59:01"], then=None)
    cam = _FakeCamera([1, None, None, None, None], then="stuck")
    stopped, detail = cam.check_stopped(timeout=1.0, gap=0.0)
    assert not stopped
    assert "unreadable" in detail


def test_check_stopped_does_not_fire_on_an_advancing_clock(monkeypatch):
    seconds = iter(range(1000))
    monkeypatch.setattr(camera.ocr, "read_clock", lambda _img: f"15:59:{next(seconds) % 60:02d}")
    cam = _FakeCamera([1, 2], then="ticking")
    stopped, detail = cam.check_stopped(timeout=0.3, gap=0.0)
    assert not stopped, detail


def test_check_stopped_needs_the_pixels_still_as_well_as_the_digits(monkeypatch):
    """One misread digit string repeated over a clock that is plainly ticking is not a stopped board."""
    monkeypatch.setattr(camera.ocr, "read_clock", lambda _img: "15:59:07")
    cam = _FakeCamera([1, 2, 3, 4, 5, 6], then="ticking")
    stopped, detail = cam.check_stopped(timeout=0.3, gap=0.0)
    assert not stopped, detail


def test_check_stopped_does_not_fire_when_readable_and_unreadable_readings_alternate(monkeypatch):
    """Frozen pixels, but every second reading is unreadable.

    Unreadable readings must reset the run, not be skipped over: otherwise the
    readable ones would add up to a run of identical readings and call a
    picture stopped that was never once read twice in a row.
    """
    readings = iter(["15:59:07", None] * 50)
    monkeypatch.setattr(camera.ocr, "read_clock", lambda _img: next(readings))
    cam = _FakeCamera([7] * 20, then="stuck")
    stopped, detail = cam.check_stopped(timeout=0.5, gap=0.0)
    assert not stopped, detail


# --- the displayed player can change while a check is comparing shots ---

WHEP = '.whep-live[data-hls-id="video-player1"] video'
HLS = "#video-player1 video"


class _SwitchingCamera(camera.Camera):
    """A Camera whose shots, and the player each came from, follow a script; nothing touches a page."""

    def __init__(self, script):
        self.script = list(script)
        self.last = script[-1]

    def shot_with_selector(self):
        if self.script:
            self.last = self.script.pop(0)
        item = self.last
        if isinstance(item, Exception):
            raise item
        image, selector = item
        return image, selector

    def player_state(self):
        return {}

    def box_words(self):
        return None  # a page with no camera-lost box (site issue 333)


def _picture(colour, selector):
    return _solid(colour), selector


def test_wait_for_change_fails_loudly_when_the_player_switched_after_the_baseline(monkeypatch):
    """The baseline predates the action, so it cannot be retaken, and white-on-WHEP vs black-on-HLS is no change."""
    monkeypatch.setattr(camera.time, "sleep", lambda _s: None)
    cam = _SwitchingCamera([_picture("white", HLS)])
    with pytest.raises(camera.PlayerSwitched, match="player switched mid-check"):
        cam.wait_for_change(_solid("black"), WHEP, threshold=0.01, timeout=5, gap=0.0)


def test_wait_for_change_still_sees_a_real_change_on_the_same_player(monkeypatch):
    monkeypatch.setattr(camera.time, "sleep", lambda _s: None)
    cam = _SwitchingCamera([_picture("white", WHEP)])
    changed, _ = cam.wait_for_change(_solid("black"), WHEP, threshold=0.01, timeout=5, gap=0.0)
    assert changed


def test_keeps_changing_does_not_count_a_player_switch_as_a_moving_picture(monkeypatch):
    """One switch: the baseline is retaken from the new player; a still picture on it is still still."""
    monkeypatch.setattr(camera.time, "sleep", lambda _s: None)
    cam = _SwitchingCamera([_picture("black", WHEP)] + [_picture("white", HLS)] * 6)
    moving, detail = cam.keeps_changing(threshold=0.01, gap=0.0, pairs=5)
    assert not moving
    assert "0.0000%" in detail


def test_keeps_changing_fails_when_the_player_keeps_switching(monkeypatch):
    monkeypatch.setattr(camera.time, "sleep", lambda _s: None)
    cam = _SwitchingCamera([_picture("black", WHEP), _picture("white", HLS), _picture("black", WHEP)])
    with pytest.raises(camera.PlayerSwitched):
        cam.keeps_changing(threshold=0.01, gap=0.0, pairs=5)


def test_is_live_retakes_its_shots_once_after_a_switch(monkeypatch):
    monkeypatch.setattr(camera.time, "sleep", lambda _s: None)
    monkeypatch.setattr(camera.ocr, "read_clock", lambda _img: None)
    shots = [(_frame(n), WHEP if n else HLS) for n in range(6)]
    live, _ = _SwitchingCamera(shots).is_live(gap=0.0)
    assert live


def test_is_live_fails_when_the_player_switches_twice(monkeypatch):
    monkeypatch.setattr(camera.time, "sleep", lambda _s: None)
    shots = [(_frame(n), WHEP if n % 2 else HLS) for n in range(6)]
    with pytest.raises(camera.PlayerSwitched):
        _SwitchingCamera(shots).is_live(gap=0.0)


def test_a_player_that_is_not_displayed_is_not_a_stopped_camera():
    """check_not_live must not read 'nothing displayed' as 'the board stopped sending video'."""
    cam = _SwitchingCamera([CameraNotShown("no camera picture is displayed; found ...")])
    with pytest.raises(CameraNotShown):
        cam.check_not_live(timeout=1, gap=0.0)


def test_a_player_that_is_not_displayed_is_not_a_live_camera_either():
    cam = _SwitchingCamera([CameraNotShown("no camera picture is displayed; found ...")])
    live, detail = cam.check_live(timeout=0.05, gap=0.0)
    assert not live and "no camera picture is displayed" in detail


def test_check_stopped_does_not_join_shots_of_two_players_into_one_stuck_run(monkeypatch):
    monkeypatch.setattr(camera.ocr, "read_clock", lambda _img: "15:59:07")
    still = _frame(1)
    cam = _SwitchingCamera([(still, WHEP), (still, HLS)] * 5000)
    stopped, _ = cam.check_stopped(timeout=0.3, gap=0.0, consecutive=3)
    assert not stopped


# -- the camera journey on boards with and without a camera -------------------------------------------------------


class _Session:
    def __init__(self, board, live, detail="clock did not advance"):
        self.board = board
        self.camera = _SlowOrLiveCamera(live, detail)


class _SlowOrLiveCamera:
    def __init__(self, live, detail):
        self.live, self.detail, self.calls = live, detail, 0

    def check_live_with_recovery(self, timeout=60.0):
        self.calls += 1
        return self.live, self.detail

    def player_state(self):
        return "readyState 0"


def test_a_camera_less_board_reports_no_camera_and_never_touches_the_player():
    from e2e import journeys
    from e2e.board import Board
    from e2e.evidence import EvidenceLog

    session = _Session(Board("pi-sw2-p43", 43, "Fomu", has_camera=False), live=False)
    log = EvidenceLog()
    journeys.camera_is_live(session, log)  # no AssertionError
    assert session.camera.calls == 0
    assert log.failures == []
    assert "no camera on this board" in log.summary()


def test_a_camera_that_never_goes_live_on_a_board_that_has_one_is_a_failure():
    from e2e import journeys
    from e2e.board import Board
    from e2e.evidence import EvidenceLog

    session = _Session(Board("acorn-sycamore", 44, "Acorn", has_camera=True), live=False)
    with pytest.raises(AssertionError, match="camera is showing a live picture"):
        journeys.camera_is_live(session, EvidenceLog())
    assert session.camera.calls == 1


def test_a_board_whose_camera_the_site_does_not_say_is_checked_like_one_that_has_one():
    from e2e import journeys
    from e2e.board import Board
    from e2e.evidence import EvidenceLog

    session = _Session(Board("pi2", 2, ""), live=False)
    with pytest.raises(AssertionError):
        journeys.camera_is_live(session, EvidenceLog())


# -- the picture inside its element ---------------------------------------------

# A visitor's shot of acorn-linden's <video> element on 16 Dec 2026, in real
# Chrome: a 640x540 picture letterboxed in a 461x660 element, with the clock
# at about 22 % of the element's height, well below CLOCK_REGION's 12 %.
LETTERBOXED = Path(__file__).resolve().parents[2] / "fixtures" / "camera" / "welland-pi-sw2-p41-letterboxed.png"


def test_a_wide_picture_in_a_tall_element_has_bars_above_and_below():
    box = camera.picture_box((461, 660), (461, 660), (640, 540), "contain")
    assert box == (0, 136, 461, 524)


def test_a_tall_picture_in_a_wide_element_has_bars_left_and_right():
    assert camera.picture_box((800, 400), (800, 400), (480, 640), "contain") == (250, 0, 550, 400)


def test_the_box_follows_the_shot_in_device_pixels():
    # The element is 461x660 CSS pixels, the shot twice that.
    assert camera.picture_box((922, 1320), (461, 660), (640, 540), "contain") == (0, 271, 922, 1049)


@pytest.mark.parametrize(
    "element, video, fit",
    [((461, 660), (0, 0), "contain"), ((0, 0), (640, 540), "contain"), ((461, 660), (640, 540), "fill")],
)
def test_no_picture_or_a_stretched_one_is_the_whole_shot(element, video, fit):
    assert camera.picture_box((461, 660), element, video, fit) is None


def test_the_clock_region_finds_the_clock_in_a_letterboxed_picture():
    """On 12 Dec 2026 every camera at welland in a tall element read as dead: the region was all bar."""
    shot = Image.open(LETTERBOXED)
    assert ocr.read_clock(camera.crop_fraction(shot, *camera.CLOCK_REGION)) is None
    picture = shot.crop(camera.picture_box(shot.size, shot.size, (640, 540), "contain"))
    assert ocr.read_clock(camera.crop_fraction(picture, *camera.CLOCK_REGION)) == "22:19:24"


# -- every reading of check_stopped is evidence (#104); none of it decides anything -------------------------------


def test_player_names_the_whep_view_and_the_hls_player():
    assert camera.player_name(WHEP) == "WHEP"
    assert camera.player_name(HLS) == "HLS"


def test_a_reading_line_says_when_what_clock_which_player_and_its_tick():
    times = iter(["17:36:28.123456", "17:36:32.500000", "17:36:36.000001"])
    when = lambda: __import__("datetime").datetime.strptime(next(times), "%H:%M:%S.%f")  # noqa: E731
    readings = camera.Readings(now=when)
    assert readings.add("17:36:19", WHEP, None) == (
        "1: 17:36:28.123 UTC, clock '17:36:19', WHEP, tick - (first shot of this player)"
    )
    assert readings.add(None, HLS, None) == (
        "2: 17:36:32.500 UTC, clock unreadable, HLS, tick - (first shot of this player)"
    )
    assert readings.add("17:35:58", HLS, 0.0123) == "3: 17:36:36.000 UTC, clock '17:35:58', HLS, tick 1.230%"
    assert str(readings).startswith("all 3 readings: 1: 17:36:28.123 UTC")


def test_check_stopped_lists_every_reading_when_it_passes(monkeypatch, capsys):
    monkeypatch.setattr(camera.ocr, "read_clock", lambda _img: "15:59:07")
    cam = _FakeCamera([1, 4, 7, 7, 7, 7, 7, 7], then="stuck")
    stopped, detail = cam.check_stopped(timeout=1.0, gap=0.0)
    assert stopped
    assert detail.startswith(
        "clock stuck at '15:59:07' across 5 readable readings 0.0s apart; its pixels did not move; "
    )
    listed = detail.split("; all ", 1)[1]
    assert listed.startswith("7 readings: 1: ")
    assert listed.count("HLS") == 7 and "tick - (first shot of this player)" in listed and "tick 0.000%" in listed
    printed = [ln for ln in capsys.readouterr().out.splitlines() if "waiting for the picture to stop" in ln]
    assert len(printed) == 7


def test_check_stopped_lists_every_reading_when_it_fails_with_each_player_named(monkeypatch, capsys):
    monkeypatch.setattr(camera.ocr, "read_clock", lambda _img: "15:59:07")
    still = _frame(1)
    cam = _SwitchingCamera([(still, WHEP), (still, HLS)] * 5000)
    stopped, detail = cam.check_stopped(timeout=0.3, gap=0.0, consecutive=3)
    assert not stopped
    assert detail.startswith("the picture never stuck at one readable clock value within 0.3s; last readings ")
    count = int(detail.split("; all ", 1)[1].split(" readings", 1)[0])
    assert detail.count(", WHEP, ") + detail.count(", HLS, ") == count
    # A change of player is the first shot of that player: no tick across two players.
    assert "tick 0" not in detail
    printed = [ln for ln in capsys.readouterr().out.splitlines() if "waiting for the picture to stop" in ln]
    assert len(printed) == count


def test_check_stopped_lists_the_readings_when_none_could_be_read(monkeypatch):
    monkeypatch.setattr(camera.ocr, "read_clock", lambda _img: None)
    cam = _FakeCamera([1, 1, 1], then="stuck")
    stopped, detail = cam.check_stopped(timeout=0.2, gap=0.0)
    assert not stopped
    assert "so whether the picture stopped cannot be told; all " in detail and "clock unreadable" in detail


def test_a_tick_that_cannot_be_measured_never_ends_the_check(monkeypatch):
    """A shot too small to crop a clock from is an unreadable reading, as on main; its tick is shown as unknown,
    and the next shot's comparison with it must not raise (review of PR 105)."""
    monkeypatch.setattr(camera.ocr, "read_clock", lambda img: "15:59:07" if img.size[1] > 0 else None)
    cam = _SwitchingCamera([(Image.new("RGB", (320, 4)), HLS)] + [(_frame(1), HLS)] * 10)
    stopped, detail = cam.check_stopped(timeout=5.0, gap=0.0)
    assert stopped, detail  # the same verdict main gives: five still, readable readings after the unreadable one
    assert "2: " in detail and "tick - (first shot of this player)" in detail


# -- the Reset's camera, judged (issue 104) --------------------------------------------------------------------------

import datetime  # noqa: E402

from e2e.camera import BOX, ClockOrder, Reading, StopJudge, box_verdict, seconds_after  # noqa: E402

# Run 51647102565 (welland, acorn-olive 0x0054e48664b04854, 24 Dec 2026): all 20 readings of its Reset, as its job log
# printed them; the gateway cut the power at 19:01:41 and the board said cam-streaming at 19:02:42.
RUN_51647102565 = [
    ("19:01:52.148", "19:01:40", "WHEP", None), ("19:01:55.683", "19:01:40", "WHEP", 0.0),
    ("19:01:59.283", "19:01:40", "WHEP", 0.0), ("19:02:03.771", "19:01:40", "WHEP", 0.0),
    ("19:02:07.358", "19:01:02", "HLS", None), ("19:02:11.101", "19:01:06", "HLS", 0.01158),
    ("19:02:14.556", "19:01:10", "HLS", 0.01920), ("19:02:17.986", "19:01:13", "HLS", 0.00841),
    ("19:02:21.432", "19:01:17", "HLS", 0.00873), ("19:02:24.872", "19:01:20", "HLS", 0.02047),
    ("19:02:28.341", "19:01:23", "HLS", 0.00873), ("19:02:32.772", "19:01:27", "HLS", 0.00889),
    ("19:02:37.172", "19:01:31", "HLS", 0.01619), ("19:02:40.619", "19:01:36", "HLS", 0.01079),
    ("19:02:44.092", "19:01:38", "HLS", 0.00825), ("19:02:48.937", "19:01:40", "HLS", 0.01872),
    ("19:02:54.510", "19:01:40", "HLS", 0.0), ("19:02:59.195", "19:01:40", "HLS", 0.0),
    ("19:03:02.863", "19:01:40", "HLS", 0.0), ("19:03:08.586", "19:01:40", "HLS", 0.0),
]
CUT = "19:01:41"


def _at(clock: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(f"2026-12-24T{clock}+00:00")


def _readings(rows) -> list[Reading]:
    return [Reading(_at(at), clock, player, tick) for at, clock, player, tick in rows]


def _box(at: str, words: str, frames=((1200, 40.05), (900, 31.2))) -> Reading:
    return Reading(_at(at), None, BOX, None, words, frames)


def test_seconds_after_counts_across_midnight_both_ways():
    assert seconds_after("19:01:45", CUT) == 4
    assert seconds_after("19:01:02", CUT) == -39
    assert seconds_after("00:00:02", "23:59:58") == 4
    assert seconds_after("23:59:58", "00:00:02") == -4


def test_run_51647102565_was_not_a_stop_its_frozen_whep_had_four_readings_and_hls_replayed_older_video():
    """It passed on readings 16 to 20, the HLS replay ending on the frame WHEP froze on. Judged now: no stop before
    the replay; and the five HLS readings of '19:01:40' at the end are still a stop, as that frame did stick."""
    judge = StopJudge(5, CUT)
    verdicts = [judge.feed(item) for item in _readings(RUN_51647102565)]
    assert verdicts[:19] == [""] * 19
    assert verdicts[19].startswith("clock stuck at '19:01:40' across 5 readable readings")


def test_run_51647102565_shows_a_clock_going_back_in_time_at_reading_5():
    order = ClockOrder()
    for item in _readings(RUN_51647102565):
        order.add(item)
    ok, detail = order.verdict()
    assert not ok
    assert detail.startswith("19:02:07.358 UTC, clock '19:01:02', HLS, tick - (first shot of this player) came after "
                             "19:02:03.771 UTC, clock '19:01:40', WHEP, tick 0.000%: 38 s back in time, and "
                             "19:02:11.101 UTC, clock '19:01:06', HLS, tick 1.158% after it")


def test_a_frozen_clock_carries_across_a_change_of_player():
    rows = RUN_51647102565[:4] + [("19:02:07.358", "19:01:40", "HLS", None)]
    judge = StopJudge(5, CUT)
    verdicts = [judge.feed(item) for item in _readings(rows)]
    assert verdicts[-1] == ("clock stuck at '19:01:40' across 5 readable readings (across a change of player: HLS, "
                            "WHEP)")


def test_a_run_needs_still_pixels_between_two_readings_of_one_player():
    alternating = [(f"19:01:{50 + i}.0", "19:01:40", "WHEP" if i % 2 else "HLS", None) for i in range(8)]
    judge = StopJudge(5, CUT)
    assert not any(judge.feed(item) for item in _readings(alternating))
    moving = [("19:01:50.0", "19:01:40", "WHEP", None)] + [(f"19:01:5{i}.0", "19:01:40", "WHEP", 0.02)
                                                           for i in range(1, 6)]
    judge = StopJudge(5, CUT)
    assert not any(judge.feed(item) for item in _readings(moving))


def test_a_clock_after_the_cut_came_from_a_camera_still_sending():
    rows = [(f"19:01:5{i}.0", "19:01:45", "WHEP", 0.0 if i else None) for i in range(7)]
    judge = StopJudge(5, CUT)
    assert not any(judge.feed(item) for item in _readings(rows))
    assert "7 readings showed a clock more than 2 s after the cut at 19:01:41 UTC" in judge.why_not()


WORDS = "Camera reconnecting: no picture since 19:01:40 UTC; the board's power was cut at 19:01:41 UTC"


def test_the_box_with_no_frame_decoded_under_it_is_a_stop():
    items = _readings(RUN_51647102565[:1]) + [_box(f"19:01:5{i}.5", WORDS) for i in range(5)]
    judge = StopJudge(5, CUT)
    verdicts = [judge.feed(item) for item in items]
    assert verdicts[-1].startswith("the page's camera-lost box stayed up across 5 readings and no <video> under it "
                                   "decoded a frame (frames [(1200, 40.05), (900, 31.2)]); the last clock before it "
                                   "'19:01:40'")
    assert verdicts[:-1] == [""] * 5


def test_the_box_is_no_stop_while_frames_still_arrive_under_it():
    items = [_box(f"19:01:5{i}.5", WORDS, ((1200 + i, 40.0 + i), None)) for i in range(7)]
    judge = StopJudge(5, CUT)
    assert not any(judge.feed(item) for item in items)


def test_the_box_needs_a_frame_count_and_the_box_of_a_host_with_no_stream_is_not_it():
    judge = StopJudge(5, CUT)
    assert not any(judge.feed(_box(f"19:01:5{i}.5", WORDS, (None, None))) for i in range(7))
    judge = StopJudge(5, CUT)
    other = "No camera picture from this board right now"
    assert not any(judge.feed(_box(f"19:01:5{i}.5", other)) for i in range(7))


def test_the_box_is_no_stop_after_a_clock_from_after_the_cut():
    items = _readings([("19:01:50.0", "19:01:49", "WHEP", None)]) + [_box(f"19:01:5{i}.5", WORDS) for i in range(6)]
    judge = StopJudge(5, CUT)
    assert not any(judge.feed(item) for item in items)


def test_a_clock_ahead_of_when_it_was_read_is_a_misread_never_the_newest():
    """Measured on welland pi37: '15:59:01' -> '15:59:45' -> '15:59:13', read at about 15:59:05 to 15:59:13."""
    order = ClockOrder()
    for at, clock in [("15:59:05.0", "15:59:01"), ("15:59:09.0", "15:59:45"), ("15:59:13.0", "15:59:13"),
                      ("15:59:16.0", "15:59:16")]:
        order.add(Reading(datetime.datetime.fromisoformat(f"2026-12-24T{at}+00:00"), clock, "HLS", 0.01))
    ok, detail = order.verdict()
    assert ok, detail
    assert "1 readings ahead of their own time, taken as misreads" in detail


def test_one_misread_back_in_time_is_not_a_finding_two_running_are():
    def order_of(clocks):
        order = ClockOrder()
        for i, clock in enumerate(clocks):
            order.add(Reading(_at("19:01:50.0") + datetime.timedelta(seconds=3 * i), clock, "WHEP", 0.01))
        return order.verdict()

    assert order_of(["19:01:49", "19:01:52", "19:01:25", "19:01:58", "19:02:01"])[0]
    assert order_of(["19:01:49", "19:01:52", "19:01:54"])[0]  # 2 s: OCR and a second boundary
    assert not order_of(["19:01:49", "19:01:52", "19:01:25", "19:01:28"])[0]
    assert order_of([None, None]) == (False, "no clock was readable from the power lines until the picture was back, "
                                             "so the order is not known")


def test_the_box_claim_on_time_in_its_words_with_the_gateways_cut():
    assert box_verdict((_at("19:01:42.300"), WORDS), CUT)[0]
    ok, detail = box_verdict((_at("19:01:49.200"), WORDS), CUT)
    assert not ok and detail.startswith("on 8.2 s after the cut, against 7 s")
    # Real Chrome, site PR 334's check: 5.4 s after the picture stopped, which a cut late in its second makes 6.4.
    assert box_verdict((_at("19:01:47.400"), WORDS), CUT)[0]
    ok, detail = box_verdict((_at("19:01:42.300"), WORDS.replace("since 19:01:40", "since 19:01:30")), CUT)
    assert not ok and "its 'since' is -11 s from the cut" in detail
    ok, detail = box_verdict((_at("19:01:42.300"), WORDS.replace("cut at 19:01:41", "cut at 19:01:39")), CUT)
    assert not ok and "it says the power was cut at 19:01:39, the gateway at 19:01:41" in detail
    assert box_verdict((_at("19:01:44.0"), "Camera reconnecting: no picture since 19:01:41 UTC"), CUT)[0]
    ok, detail = box_verdict((_at("19:01:42.300"), "Camera gone"), CUT)
    assert not ok and "not in the words" in detail
    assert box_verdict(None, CUT) == (False, f"the page never showed its camera-lost box ({camera.NO_PICTURE}) after "
                                             "the cut at 19:01:41 UTC")


class _ScriptedCamera(_SwitchingCamera):
    """Shots, the clock read from each, and the box, by script: (clock or None, player selector, frame step) or
    ("box", words, frames)."""

    def __init__(self, script):
        self.script = list(script)
        self.item = None
        self.selector = "#video-player1"
        self.port = "1"

    def _next(self):
        if self.script:
            self.item = self.script.pop(0)
        return self.item

    def box_words(self):
        item = self._next()
        return item[1] if item[0] == "box" else None

    def frames(self):
        return self.item[2]

    def shot_with_selector(self):
        clock, selector, step = self.item
        self.clock_now = clock
        return _frame(step), selector


@pytest.fixture
def scripted_ocr(monkeypatch):
    holder = {}
    monkeypatch.setattr(camera.ocr, "read_clock", lambda _img: holder["camera"].clock_now)
    monkeypatch.setattr(camera.time, "sleep", lambda _s: None)
    return holder


def test_check_stopped_stops_on_the_box_and_feeds_the_order(scripted_ocr, capsys):
    frames = ((500, 20.0), None)
    cam = _ScriptedCamera([("19:01:40", WHEP, 1)] + [("box", WORDS, frames)] * 10)
    scripted_ocr["camera"] = cam
    order = ClockOrder()
    stopped, detail = cam.check_stopped(timeout=5.0, gap=0.0, cut=CUT, order=order)
    assert stopped, detail
    assert "camera-lost box stayed up across 5 readings" in detail and f"box {WORDS!r}" in detail
    assert order.count == 1
    assert sum("waiting for the picture to stop" in ln for ln in capsys.readouterr().out.splitlines()) == 6


def test_check_back_needs_an_advancing_clock_after_the_cut_not_a_replay(scripted_ocr):
    replay = [(f"19:01:{i:02d}", HLS, i) for i in range(2, 40, 3)]
    after = [(f"19:03:{i:02d}", WHEP, i) for i in range(21, 30, 3)]
    cam = _ScriptedCamera(replay + after)
    scripted_ocr["camera"] = cam
    order = ClockOrder()
    back, detail = cam.check_back(timeout=5.0, cut=CUT, order=order, gap=3.0)
    assert back, detail
    assert detail.startswith("clock '19:03:21' -> '19:03:24' on WHEP, after the cut at 19:01:41 UTC")
    cam = _ScriptedCamera(replay)
    scripted_ocr["camera"] = cam
    back, detail = cam.check_back(timeout=0.2, cut=CUT, gap=3.0)
    assert not back and detail.startswith("the picture was not back within 0.2s with a clock after the cut")


def test_one_misread_ahead_on_a_player_behind_live_does_not_make_true_readings_look_old():
    """Review of PR 110: HLS 6 s behind, '19:03:18' misread as '19:03:28' (within AHEAD of its reading)."""
    order = ClockOrder()
    for at, clock in [("19:03:20.0", "19:03:14"), ("19:03:23.5", "19:03:28"), ("19:03:27.0", "19:03:21"),
                      ("19:03:31.0", "19:03:25"), ("19:03:34.0", "19:03:28")]:
        order.add(Reading(_at(at), clock, "HLS", 0.01))
    ok, detail = order.verdict()
    assert ok, detail


def test_two_readings_behind_with_a_box_between_are_not_two_running():
    order = ClockOrder()
    items = [Reading(_at("19:01:50.0"), "19:01:40", "WHEP", None), Reading(_at("19:01:53.0"), "19:01:40", "WHEP", 0.0),
             Reading(_at("19:01:56.0"), "19:01:20", "WHEP", 0.0)]
    items += [_box(f"19:02:0{i}.0", WORDS) for i in range(5)]
    items += [Reading(_at("19:02:10.0"), "19:01:21", "WHEP", 0.0)]
    for item in items:
        order.add(item)
    assert order.verdict()[0]


def test_a_frozen_frame_misread_past_the_cut_is_no_stop_so_the_check_fails_not_passes():
    rows = [(f"19:01:5{i}.0", "19:01:47", "WHEP", 0.0 if i else None) for i in range(8)]
    judge = StopJudge(5, CUT)
    assert not any(judge.feed(item) for item in _readings(rows))
    within = [(f"19:01:5{i}.0", "19:01:43", "WHEP", 0.0 if i else None) for i in range(5)]
    judge = StopJudge(5, CUT)
    assert [judge.feed(item) for item in _readings(within)][-1].startswith("clock stuck at '19:01:43'")


def test_a_fall_back_to_the_slower_view_is_not_old_video_but_the_replay_of_issue_333_is():
    """BACKWARDS lies between HLS's lag behind the low-latency view (up to about 8 s) and the 38 s replay."""
    order = ClockOrder()
    for at, clock, player in [("19:00:00.0", "19:00:00", "WHEP"), ("19:00:03.0", "19:00:03", "WHEP"),
                              ("19:00:06.0", "18:59:58", "HLS"), ("19:00:09.0", "19:00:01", "HLS"),
                              ("19:00:12.0", "19:00:04", "HLS")]:
        order.add(Reading(_at(at), clock, player, 0.01))
    assert order.verdict()[0], order.verdict()[1]
    order = ClockOrder()
    for at, clock, player in [("19:01:52.0", "19:01:40", "WHEP"), ("19:01:55.0", "19:01:40", "WHEP"),
                              ("19:02:07.0", "19:01:02", "HLS"), ("19:02:11.0", "19:01:06", "HLS")]:
        order.add(Reading(_at(at), clock, player, 0.01))
    ok, detail = order.verdict()
    assert not ok and "38 s back in time" in detail


def test_a_replay_straight_after_the_first_clock_is_old_video():
    """Review of PR 110, case A: one low-latency clock, unconfirmed, then a 38 s replay on HLS."""
    order = ClockOrder()
    for at, clock, player in [("19:01:52.0", "19:01:40", "WHEP"), ("19:02:07.0", "19:01:02", "HLS"),
                              ("19:02:11.0", "19:01:06", "HLS")]:
        order.add(Reading(_at(at), clock, player, 0.01))
    ok, detail = order.verdict()
    assert not ok and "38 s back in time" in detail


def test_one_reading_far_behind_the_first_clock_is_not_a_finding():
    order = ClockOrder()
    for at, clock in [("19:01:52.0", "19:01:40"), ("19:01:55.0", "19:01:10"), ("19:01:58.0", "19:01:46"),
                      ("19:02:01.0", "19:01:49")]:
        order.add(Reading(_at(at), clock, "WHEP", 0.01))
    assert order.verdict()[0], order.verdict()[1]


def test_one_players_frozen_frame_read_once_ahead_then_right_is_not_a_replay():
    """Review of PR 110, case G: the first clock misread 18 s ahead, then the same frozen frame read right twice."""
    order = ClockOrder()
    for at, clock in [("19:02:03.0", "19:01:58"), ("19:02:06.0", "19:01:40"), ("19:02:09.0", "19:01:40")]:
        order.add(Reading(_at(at), clock, "WHEP", 0.0))
    assert order.verdict()[0], order.verdict()[1]


# Run 51671988792 (24 Dec 2026, welland, site 35b01db live): the 39 readings of check_stopped, from job 159727228949's
# log. The box stayed up from the cut at 21:50:02 to 21:51:43; under it the low-latency view's frame count stood at
# 112 (113 from reading 6) while its currentTime ran on, and HLS sat at 20 until the camera came back.
RUN_51671988792_WORDS = ("Camera reconnecting: no picture since 21:50:01 UTC; the board's power was cut at "
                         "21:50:02 UTC")
RUN_51671988792_BOXES = [
    ("21:50:12.908", ((112, 28.2), (20, 627.84))), ("21:50:15.941", ((112, 31.24), (20, 627.84))),
    ("21:50:18.954", ((112, 34.26), (20, 627.84))), ("21:50:21.972", ((112, 37.28), (20, 627.84))),
    ("21:50:25.033", ((112, 40.34), (20, 627.84))), ("21:50:28.048", ((113, 43.35), (20, 627.84))),
    ("21:50:31.106", ((113, 46.41), (20, 627.84))), ("21:50:34.121", ((113, 49.42), (20, 627.84))),
    ("21:50:37.139", ((113, 52.44), (20, 627.84))), ("21:50:40.154", ((113, 55.46), (20, 627.84))),
    ("21:50:43.211", ((113, 58.52), (20, 627.84))), ("21:50:46.227", ((113, 61.53), (20, 627.84))),
    ("21:50:49.271", ((113, 64.57), (20, 627.84))), ("21:50:52.314", ((113, 67.62), (20, 627.84))),
    ("21:50:55.331", ((113, 70.63), (20, 627.84))), ("21:50:58.347", ((113, 73.65), (20, 627.84))),
    ("21:51:01.365", ((113, 76.67), (20, 627.84))), ("21:51:04.387", ((113, 79.69), (20, 627.84))),
    ("21:51:07.410", ((113, 82.71), (20, 627.84))), ("21:51:10.430", ((113, 85.73), (20, 627.84))),
    ("21:51:13.448", ((113, 88.75), (20, 627.84))), ("21:51:16.475", ((113, 91.78), (20, 627.84))),
    ("21:51:19.491", ((113, 94.79), (24, 628.48))), ("21:51:22.512", ((113, 97.81), (24, 628.48))),
    ("21:51:25.527", ((113, 100.83), (24, 628.48))), ("21:51:28.544", ((113, 103.85), (0, 0))),
    ("21:51:31.561", ((113, 106.86), (21, 627.06))), ("21:51:34.609", ((113, 109.91), (21, 627.54))),
    ("21:51:37.667", ((113, 112.97), (21, 627.54))), ("21:51:40.684", ((113, 115.99), (21, 627.54))),
    ("21:51:43.718", ((113, 119.02), (32, 628.87))),
]
RUN_51671988792_CLOCKS = [
    ("21:51:47.148", "21:51:44", "HLS", None), ("21:51:50.575", "21:51:47", "HLS", 0.01016),
    ("21:51:53.905", "21:51:53", "WHEP", None), ("21:51:57.318", "21:51:56", "WHEP", 0.00984),
    ("21:52:00.976", "21:52:00", "WHEP", 0.02507), ("21:52:04.408", "21:52:03", "WHEP", 0.00841),
    ("21:52:07.790", "21:52:07", "WHEP", 0.00857), ("21:52:11.212", "21:52:10", "WHEP", 0.02396),
]


def _run_51671988792() -> list[Reading]:
    return [_box(at, RUN_51671988792_WORDS, frames) for at, frames in RUN_51671988792_BOXES] + _readings(
        RUN_51671988792_CLOCKS)


def test_run_51671988792_stops_at_reading_5_on_the_frame_counts_not_the_running_current_time():
    """It failed: the judge compared currentTime too, which a live stream runs on without frames."""
    judge = StopJudge(5, "21:50:02")
    verdicts = [judge.feed(item) for item in _run_51671988792()]
    assert verdicts[:4] == [""] * 4
    assert verdicts[4].startswith("the page's camera-lost box stayed up across 5 readings and no <video> under it")
    assert _run_51671988792()[4].at == _at("21:50:25.033")


def test_run_51671988792_clocks_go_forward_after_the_box():
    order = ClockOrder()
    for item in _run_51671988792():
        order.add(item)
    assert order.verdict()[0], order.verdict()[1]


def test_a_frame_count_that_moves_under_the_box_is_still_no_stop():
    frames = [((112 + i, 28.2 + 3 * i), (20, 627.84)) for i in range(6)]
    judge = StopJudge(5, "21:50:02")
    assert not any(judge.feed(_box(f"21:50:1{i}.0", RUN_51671988792_WORDS, f)) for i, f in enumerate(frames))
