"""What the camera shows, as the page renders it.

Assertions use screenshots of the <video> element rather than frames drawn out
of the decoder, because a screenshot is what the user sees. The Pi burns a
clock into the picture, so "is this feed live?" is answered by OCRing that
clock twice and checking it advanced -- which a frozen picture cannot fake.

Because the camera runs on the Pi (fpgas-online-cam's cam.service), the feed
going away is itself evidence that the Pi lost power.
"""

from __future__ import annotations

import datetime
import io
import re
import time
from dataclasses import dataclass

import numpy as np
from PIL import Image

from e2e import ocr

# The board page's button that rebuilds the video player (fpgas.online-site pibfpgas/templates/fpga.html). Its
# messages name it, and e2e/audit.py matches them by it.
RESTART_VIDEO = "Restart the video"

# The Pi draws its clock in the top-left corner; the same fractions
# fpgas.online-cam/tests/measure-latency.mjs uses.
CLOCK_REGION = (0.0, 0.0, 0.30, 0.12)

# How much of the clock region has to change between two shots for the clock
# to count as ticking. Measured 2026-09-14 in real Chrome: a live feed moves
# 0.4% to 1.7% of it every 1.5s (welland p33, p37 -- the faintest clocks on
# the site); a player that never started, and a stream that is gone, move
# 0.000% of it even while an error overlay animates elsewhere in the frame.
TICK = 0.001

# Everything below the clock overlay. Use this when asking "did the picture
# change?", because the clock changes every second and would answer yes on its
# own. Deliberately NOT a box around the LEDs: each board's camera is aimed
# differently -- pi2's view is a dark oblique close-up with indicator lights
# scattered across the frame -- so any fixed LED box is wrong somewhere.
PICTURE_REGION = (0.0, 0.15, 1.0, 0.85)


def picture_box(
    shot_size: tuple[int, int], element_size: tuple[float, float], video_size: tuple[int, int], object_fit: str
) -> tuple[int, int, int, int] | None:
    """Where the picture is drawn inside a screenshot of its <video> element, as a crop box; None for all of it.

    A <video> scales its picture to fit the element ("contain", the default)
    and leaves bars where the shapes differ: a 640x540 picture in a tall
    461x660 element has black above and below it. The camera's own regions
    (the clock in the top-left corner) are fractions of the picture, not of
    the element; measured on the element, the clock region was all bar and
    every live camera on such a page read as dead (12 Dec 2026).

    The shot may be in device pixels and the element in CSS pixels, so the
    box is worked out in fractions of the element and applied to the shot.
    """
    ew, eh = element_size
    vw, vh = video_size
    if not (ew > 0 and eh > 0 and vw > 0 and vh > 0):
        return None  # no picture yet, nothing to measure against
    if object_fit not in ("contain", "scale-down"):
        return None  # "fill" stretches the picture over the element; others are not used by the pages
    scale = min(ew / vw, eh / vh)
    if object_fit == "scale-down":
        scale = min(scale, 1.0)
    pw, ph = vw * scale / ew, vh * scale / eh  # the picture, as fractions of the element
    left, top = (1 - pw) / 2, (1 - ph) / 2
    sw, sh = shot_size
    return round(left * sw), round(top * sh), round((left + pw) * sw), round((top + ph) * sh)


def crop_fraction(image: Image.Image, left: float, top: float, width: float, height: float) -> Image.Image:
    w, h = image.size
    box = (round(left * w), round(top * h), round((left + width) * w), round((top + height) * h))
    return image.crop(box)


def difference(a: Image.Image, b: Image.Image, region: tuple | None = None) -> float:
    """Mean absolute per-channel difference, normalised to 0.0 - 1.0."""
    if region is not None:
        a, b = crop_fraction(a, *region), crop_fraction(b, *region)
    if a.size != b.size:
        b = b.resize(a.size)
    left = np.asarray(a.convert("RGB"), dtype=np.int16)
    right = np.asarray(b.convert("RGB"), dtype=np.int16)
    return float(np.abs(left - right).mean() / 255.0)


def changed_fraction(a: Image.Image, b: Image.Image, region: tuple | None = None, tolerance: int = 40) -> float:
    """The fraction of pixels that changed noticeably between two shots, 0.0 - 1.0.

    A mean difference over the frame cannot see an LED: a few hundred bright
    pixels among a million dark ones move the mean by nothing. Counting the
    pixels that moved by more than a person would notice does see it, and
    reads the same however small the LED is in the frame. `tolerance` is the
    per-channel step that counts as a change; video compression noise sits
    well below it.
    """
    if region is not None:
        a, b = crop_fraction(a, *region), crop_fraction(b, *region)
    if a.size != b.size:
        b = b.resize(a.size)
    left = np.asarray(a.convert("RGB"), dtype=np.int16)
    right = np.asarray(b.convert("RGB"), dtype=np.int16)
    moved = np.abs(left - right).max(axis=2) > tolerance
    return float(moved.mean())


def player_name(selector: str) -> str:
    """Which of the page's two players a selector from Camera.video_selector is: WHEP (low latency) or HLS."""
    return "WHEP" if "whep-live" in selector else "HLS"


class Readings:
    """Every reading a check takes, in order: when, the clock it read, which player, and its clock-region tick.

    Evidence only (#104): one line per reading, so a check that fails can be
    read reading by reading afterwards. Nothing here decides a result. The
    tick is the share of the clock region that changed since the reading
    before, and is shown only when both came from the same player: shots of
    two players are not one picture.
    """

    def __init__(self, now=None):
        self._now = now or (lambda: datetime.datetime.now(datetime.UTC))
        self.lines: list[str] = []
        self.items: list[Reading] = []

    def add(self, reading: str | None, selector: str, tick: float | None) -> str:
        return self._keep(Reading(self._now(), reading, player_name(selector), tick))

    def add_box(self, words: str, frames: tuple) -> str:
        """A reading in which the page's camera-lost box covered the picture (site issue 333): its words, and each
        <video>'s frame count and time, which the browser keeps counting under the box."""
        return self._keep(Reading(self._now(), None, BOX, None, words, frames))

    def _keep(self, item: Reading) -> str:
        self.items.append(item)
        line = f"{len(self.lines) + 1}: {item.said()}"
        self.lines.append(line)
        return line

    def __str__(self) -> str:
        return f"all {len(self.lines)} readings: " + "; ".join(self.lines)


BOX = "box"  # a reading of the page's camera-lost box, in place of a player's name
NONE = "none"  # a reading in which no picture could be taken, in check_back only

# The box the board page puts over the low-latency view while no picture comes (site issue 333), as site PR 334
# merged it.
NO_PICTURE_FROM = (
    "fpgas.online-site 35b01db (PR 334's merge) pibfpgas/src/pibfpgas/static/js/whep-live.js:199-200 (the words) "
    "and 229-232 (the element)"
)
NO_PICTURE = '.no-picture.whep-gone[role="status"]'
NO_PICTURE_WORDS = re.compile(
    r"Camera reconnecting: no picture since (?P<since>\d\d:\d\d:\d\d) UTC"
    r"(?:; the board's power was cut at (?P<cut>\d\d:\d\d:\d\d) UTC)?"
)
# The gateway's clock and the camera's agree to about a second (run 51647102565: the picture froze on 19:01:40, the
# gateway cut at 19:01:41), and both are truncated to whole seconds. A clock read more than this past the cut came from
# a camera that was still sending. A frozen frame misread by more than this, every reading alike, is not seen as a stop
# on a page with no camera-lost box (review of PR 110): the check then fails, never passes.
CUT_SLACK = 2
# The box's "no picture since" may differ from the cut by this much: both clocks are whole seconds and agree to about
# one.
SINCE_SLACK = 2
# A clock this much older than one already shown and confirmed, in two readings running, is old video shown as live.
# Between them lie what a correct page can show and what site issue 333 showed:
# - a correct page may fall back from the low-latency view (within 1 s of the camera) to HLS at its live edge, up to
#   about 12 s behind the camera:
#   - 7.4 to 9.9 s behind when shown, in five simulated losses in real Chrome on 24 Dec 2026 UTC (site PR 334's
#     check: the page's connections closed while the camera kept running; the Acorn 0x0044a48664b0485c, shown at
#     20:05:43.3 with 20:05:35 in the first), drifting to 10.2 to 12.0 s 25 to 31 s later;
#   - 3 to 4 s after the one real Reset with the fix live (run 51671988792: 21:51:44 shown at 21:51:47.1);
#   - 4.1-6.7 s in the Aug-Sep 2026 measurements; about 4 s when opened by the page's rewind.
#   With whole-second clocks the step back at a switch is up to about 11 s. The drift after it is no step back: each
#   reading still moves on. A live edge more than about 14 s behind at the switch would fail a correct page;
# - run 51647102565 replayed video 38 s old (19:01:02 after 19:01:40), then stayed on it.
# OCR: 103 pairs of live readings in the shared jobs of the last 120 e2e runs had 4 misreads (2 %), each a single
# reading (a digit dropped or changed: 06:51:48 read as 06:51:44); never two running, which a finding needs.
BACKWARDS = 15
# No camera frame carries a clock later than the moment it is read, give or take the two clocks' difference: a
# reading further ahead than this is a misread, and is listed but never taken as the newest clock shown.
AHEAD = 5


@dataclass(frozen=True)
class Reading:
    """One reading: when (UTC), the clock read (None if unreadable or a box), which player or BOX, its tick, and for a
    box its words and the frame counts under it."""

    at: datetime.datetime
    clock: str | None
    player: str
    tick: float | None
    box: str = ""
    frames: tuple = ()

    def said(self) -> str:
        at = self.at.strftime("%H:%M:%S.%f")[:-3]
        if self.player == BOX:
            return f"{at} UTC, box {self.box!r}, frames {list(self.frames)}"
        if self.player == NONE:
            return f"{at} UTC, no picture: {self.box}"
        clock = repr(self.clock) if self.clock is not None else "unreadable"
        moved = f"tick {self.tick:.3%}" if self.tick is not None else "tick - (first shot of this player)"
        return f"{at} UTC, clock {clock}, {self.player}, {moved}"


def seconds_after(clock: str, cut: str) -> int:
    """How many seconds `clock` is after `cut` (negative if before), both HH:MM:SS, across midnight."""
    step = (_seconds(clock) - _seconds(cut)) % 86400
    return step - 86400 if step >= 43200 else step


def _ahead_of_its_reading(item: Reading) -> bool:
    shown = _seconds(item.clock)
    read = item.at.hour * 3600 + item.at.minute * 60 + item.at.second
    return 0 < (shown - read) % 86400 - AHEAD < 43200 - AHEAD


class ClockOrder:
    """Every readable clock the page showed after the gateway's power lines until the picture was back (issue 104).

    It is made once _power_cycle_is_told has waited for the gateway's off and on lines (journeys.py), not at the
    click, and it gathers readings across both players.

    A clock more than BACKWARDS seconds older than the newest confirmed clock, in two readings running, is the picture
    going back in time: old video shown as live (site issue 333). A clock becomes the newest only once the next
    readable reading confirms it (the same clock, or a plausible step on from it), so one misread ahead cannot make
    later true readings look old; one misread behind is not two running. A clock later than the moment it was read is
    a misread, listed and never taken as newest. Any reading with no clock (the box, unreadable) ends a run behind."""

    def __init__(self):
        self.newest: Reading | None = None  # confirmed
        self.candidate: Reading | None = None
        self.behind: list[Reading] = []
        self.finding = ""
        self.misreads: list[Reading] = []
        self.count = 0

    def add(self, item: Reading) -> None:
        try:
            _seconds(item.clock) if item.clock is not None else None
        except ValueError:
            item = Reading(item.at, None, item.player, item.tick)
        if item.clock is None:
            self.behind = []
            return
        self.count += 1
        if _ahead_of_its_reading(item):
            self.misreads.append(item)
            self.behind = []
            return
        candidate, self.candidate = self.candidate, None
        if candidate is not None:
            step = seconds_after(item.clock, candidate.clock)
            if 0 <= step <= (item.at - candidate.at).total_seconds() + 5:
                self.newest, self.behind = item, []
                return
            if (self.newest is None and item.player != candidate.player
                    and seconds_after(candidate.clock, item.clock) > BACKWARDS):
                # Old video straight after the first clock, on another player (review of PR 110): two readings
                # running far behind the unconfirmed first clock, which confirm each other, are a finding; one is
                # not. One player's frozen frame read once ahead and then right is not a replay.
                self.candidate = candidate
                before = self.behind[-1] if self.behind else None
                self.behind = [item]
                if before is not None and 0 <= seconds_after(item.clock, before.clock) <= (
                        item.at - before.at).total_seconds() + 5 and not self.finding:
                    self.finding = (f"{before.said()} came after {candidate.said()}: "
                                    f"{seconds_after(candidate.clock, before.clock)} s back in time, "
                                    f"and {item.said()} after it")
                return
        if self.newest is None or seconds_after(item.clock, self.newest.clock) >= 0:
            if self.newest is not None and item.clock == self.newest.clock:
                self.newest = item
            else:
                self.candidate = item
            self.behind = []
            return
        if seconds_after(self.newest.clock, item.clock) <= BACKWARDS:
            self.behind = []
            return
        self.behind.append(item)
        if len(self.behind) >= 2 and not self.finding:
            self.finding = (f"{self.behind[0].said()} came after {self.newest.said()}: "
                            f"{seconds_after(self.newest.clock, self.behind[0].clock)} s back in time, "
                            f"and {self.behind[1].said()} after it")

    def verdict(self) -> tuple[bool, str]:
        misread = f"; {len(self.misreads)} readings ahead of their own time, taken as misreads" if self.misreads else ""
        if self.finding:
            return False, f"{self.finding}{misread}"
        if not self.count:
            return False, ("no clock was readable from the power lines until the picture was back, so the order is "
                           "not known")
        return True, (f"{self.count} readable clocks, never two running more than {BACKWARDS} s older than a "
                      f"confirmed clock shown before{misread}")


def _decoded(frames: tuple) -> tuple:
    """Each <video>'s frames-decoded count, from (count, current time) pairs: the only part that is evidence."""
    return tuple(f[0] if f is not None else None for f in frames)


class StopJudge:
    """Has the picture stopped? Fed every reading of check_stopped in order (issue 104).

    Two ways, one per page:
    - A clock that stays at one readable value for `consecutive` readings running, across a change of player too:
      the page switching players is not the picture moving. Its pixels must not move between any two readings of
      one player in the run, and there must be at least one such pair, since shots of two players are not one
      picture. A clock more than CUT_SLACK seconds after the cut came from a camera still sending, and ends a run.
    - The page's camera-lost box (site issue 333) over the picture for `consecutive` readings running, with no
      <video> under it decoding a frame meanwhile (the browser's own frame counts), and the last clock read before it,
      if any, no later than the cut. The box's words are the page's claim; the frame counts are the evidence. A
      <video>'s currentTime is not: on a live stream (the low-latency view's MediaStream) it runs on with the wall
      clock while no frame comes (run 51671988792: 28 s to 119 s under the box, 112 frames throughout).
    """

    def __init__(self, consecutive: int, cut: str | None = None):
        self.consecutive = consecutive
        self.cut = cut
        self.run: list[Reading] = []
        self.boxes: list[Reading] = []
        self.before_box: Reading | None = None  # the last readable clock
        self.after_cut: list[Reading] = []

    def feed(self, item: Reading) -> str:
        """The verdict's words once the picture has stopped, else ""."""
        if item.player == BOX:
            self.run = []
            if not NO_PICTURE_WORDS.match(item.box):
                self.boxes = []
                return ""
            self.boxes.append(item)
            return self._box_stopped()
        self.boxes = []
        if item.clock is None:
            self.run = []
            return ""
        self.before_box = item
        if self.cut is not None and seconds_after(item.clock, self.cut) > CUT_SLACK:
            self.after_cut.append(item)
            self.run = []
            return ""
        if self.run and self.run[-1].clock != item.clock:
            self.run = []
        self.run.append(item)
        return self._clock_stopped()

    def _clock_stopped(self) -> str:
        if len(self.run) < self.consecutive:
            return ""
        run = self.run[-self.consecutive :]
        pairs = [(a, b) for a, b in zip(run, run[1:]) if a.player == b.player]
        if not pairs or any(b.tick is None or b.tick > TICK for _, b in pairs):
            return ""
        players = sorted({r.player for r in run})
        across = f" (across a change of player: {', '.join(players)})" if len(players) > 1 else ""
        return f"clock stuck at {run[0].clock!r} across {self.consecutive} readable readings{across}"

    def _box_stopped(self) -> str:
        if len(self.boxes) < self.consecutive:
            return ""
        boxes = self.boxes[-self.consecutive :]
        counted = [f for f in boxes[0].frames if f is not None and f[0] is not None]
        if not counted or any(_decoded(b.frames) != _decoded(boxes[0].frames) for b in boxes):
            return ""
        last = self.before_box
        if last is not None and self.cut is not None and seconds_after(last.clock, self.cut) > CUT_SLACK:
            return ""
        before = f"the last clock before it {last.clock!r}" if last else "no clock read before it"
        return (f"the page's camera-lost box stayed up across {self.consecutive} readings and no <video> under it "
                f"decoded a frame (frames {list(boxes[0].frames)}); {before}")

    def why_not(self) -> str:
        if self.after_cut:
            return (f"; {len(self.after_cut)} readings showed a clock more than {CUT_SLACK} s after the cut at "
                    f"{self.cut} UTC, first {self.after_cut[0].said()}")
        return ""


# At a Reset the gateway's power-off line draws the box at once (within about 0.4 s of the cut in runs 51671988792 and
# 51675285474). A page that only sees the frames stop draws it 5.1-5.4 s after the picture stops (simulated losses in
# site PR 334's check in real Chrome, 24 Dec 2026 UTC: 3 s without a new frame, then up to two 1 s checks). The box is
# looked for every quarter second or so while the gateway's lines are awaited. box_verdict measures from the start of
# the gateway's truncated second and allows BOX_WITHIN + 1 from there: BOX_WITHIN after the end of that second.
BOX_WITHIN = 7.0


def box_verdict(seen: tuple[datetime.datetime, str] | None, cut: str, within: float = BOX_WITHIN) -> tuple[bool, str]:
    """The page's camera-lost box at a Reset (site issue 333; NO_PICTURE_FROM): on within `within` seconds of the
    gateway's off second, in its words, with its "since" (the last new frame, by the browser's clock) within
    SINCE_SLACK seconds of the cut, and its "power was cut at", when given, the gateway's own time. `seen` is when it
    was first seen and its words."""
    if seen is None:
        return False, f"the page never showed its camera-lost box ({NO_PICTURE}) after the cut at {cut} UTC"
    at, words = seen
    shown = f"{at:%H:%M:%S.%f}"[:-3] + f" UTC: {words!r}"
    match = NO_PICTURE_WORDS.fullmatch(words)
    if not match:
        return False, f"first seen {shown}, not in the words {NO_PICTURE_WORDS.pattern!r} ({NO_PICTURE_FROM})"
    late = seconds_after(f"{at:%H:%M:%S}", cut) + at.microsecond / 1e6
    since = seconds_after(match["since"], cut)
    wrong = []
    if late > within + 1:  # the gateway's second is truncated
        wrong.append(f"on {late:.1f} s after the cut, against {within:.0f} s")
    if abs(since) > SINCE_SLACK:
        wrong.append(f"its 'since' is {since:+d} s from the cut")
    if match["cut"] and match["cut"] != cut:
        wrong.append(f"it says the power was cut at {match['cut']}, the gateway at {cut}")
    detail = f"first seen {shown}; the gateway cut the power at {cut} UTC ({NO_PICTURE_FROM})"
    return not wrong, (f"{'; '.join(wrong)}: {detail}" if wrong else detail)


def clock_advanced(first: str | None, second: str | None, gap: float) -> bool:
    """True when the second clock reading is a plausible step on from the first.

    Asking only whether the string changed lets OCR noise counterfeit a live
    feed: the reader misreads a leading zero as a 2, so a frozen clock can
    come back as '05:44:25' then '25:44:25' and pass. Requiring a step of
    roughly the sampling gap means a reading has to be both self-consistent
    and moving, which noise does not manage twice in a row.
    """
    if first is None or second is None:
        return False
    try:
        start, end = _seconds(first), _seconds(second)
    except ValueError:
        return False
    step = (end - start) % 86400  # a run can straddle midnight
    return 1 <= step <= gap + 5


def _seconds(clock: str) -> int:
    hours, minutes, seconds = (int(part) for part in clock.split(":"))
    return hours * 3600 + minutes * 60 + seconds


class CameraNotShown(RuntimeError):
    """No player element for this board is on screen; the message says what was found and in what state."""


class PlayerSwitched(RuntimeError):
    """The page changed which player is displayed while a check was comparing shots.

    The WHEP and video.js elements differ in size, letterboxing and delay (HLS
    is seconds behind), so a shot from one compared with a shot from the other
    reports a change that did not happen.
    """


class Camera:
    """The picture on a board page, whichever player is showing it.

    The page carries two players for one camera (fpgas.online-site
    whep-live.js): a low-latency WHEP <video> inside `.whep-live`, which is
    displayed while its picture is arriving, and the older video.js HLS
    player, which is hidden and paused meanwhile and is what the page falls
    back to when WHEP delivers nothing. Everything the suite reads comes from
    the element that is displayed now, because that is what a person sees; the
    hidden one is in the page but showing nothing.
    """

    def __init__(self, page, video_selector: str, port: int | None = None):
        self.page = page
        self.selector = video_selector
        # The page's own controls are addressed by switch port.
        self.port = port if port is not None else video_selector.rsplit("player", 1)[-1]

    def on(self, page) -> Camera:
        """The same camera on another page that shows it."""
        return Camera(page, self.selector, self.port)

    def _candidates(self) -> list[tuple[str, str]]:
        """The elements that can show this board's picture, WHEP first: (what it is, selector)."""
        hls_id = self.selector.lstrip("#")
        whep = f'.whep-live[data-hls-id="{hls_id}"] video'
        # video.js moves the author's id onto a wrapper <div> and renames the
        # media element to "<id>_html5_api", so the obvious selector resolves
        # to a div with no currentTime and no videoWidth. Before the player
        # initialises the id is still on the <video>, hence the fallback.
        inner = f"{self.selector} video"
        videojs = inner if self.page.locator(inner).count() else self.selector
        return [("the WHEP <video>", whep), ("the video.js <video>", videojs)]

    def video_selector(self) -> str:
        """The <video> that is displayed now; raises CameraNotShown, saying what was found, if none is."""
        found = []
        for what, selector in self._candidates():
            locator = self.page.locator(selector)
            if not locator.count():
                found.append(f"{what} ({selector}): not in the page")
            elif locator.is_visible():
                return selector
            else:
                found.append(f"{what} ({selector}): in the page but not visible")
        raise CameraNotShown(f"no camera picture is displayed; found {'; '.join(found)}")

    def shot_with_selector(self) -> tuple[Image.Image, str]:
        """A screenshot of the displayed picture as rendered, and the selector of the element it was taken from.

        Cropped to the picture itself (see picture_box), so that the regions
        above are fractions of what the camera sees, whatever bars the page
        puts around it.

        Anything that compares shots takes them with this and requires the same
        selector throughout.
        """
        selector = self.video_selector()
        locator = self.page.locator(selector)
        shot = Image.open(io.BytesIO(locator.screenshot()))
        geometry = locator.evaluate(
            """(v) => {
              const r = v.getBoundingClientRect();
              return {w: r.width, h: r.height, vw: v.videoWidth, vh: v.videoHeight,
                      fit: getComputedStyle(v).objectFit};
            }"""
        )
        box = picture_box(shot.size, (geometry["w"], geometry["h"]), (geometry["vw"], geometry["vh"]), geometry["fit"])
        return (shot.crop(box) if box else shot), selector

    def shot(self) -> Image.Image:
        """A screenshot of the displayed picture as rendered (see shot_with_selector)."""
        return self.shot_with_selector()[0]

    def _sample(self, count: int, pause: float) -> list[tuple[Image.Image, str]]:
        """`count` shots `pause` apart, all from one player: retaken once if the page switched players between them."""
        for _ in range(2):
            taken = [self.shot_with_selector()]
            for _ in range(count - 1):
                time.sleep(pause)
                taken.append(self.shot_with_selector())
            if len({selector for _, selector in taken}) == 1:
                return taken
        raise PlayerSwitched(f"player switched mid-check, twice running: shots came from {[sel for _, sel in taken]}")

    def box_words(self) -> str | None:
        """The words of the page's camera-lost box over this camera's low-latency view, if it is shown (site issue
        333; NO_PICTURE_FROM), else None."""
        hls_id = self.selector.lstrip("#")
        # Seen and read in one step: the page removes the box when the picture moves again, and a read after a
        # separate visibility check would wait for it (review of PR 110).
        words = self.page.evaluate(
            """(selector) => {
              const box = document.querySelector(selector);
              if (!box) return null;
              const r = box.getBoundingClientRect(), st = getComputedStyle(box);
              if (!r.width || !r.height || st.display === "none" || st.visibility === "hidden") return null;
              return box.innerText;
            }""",
            f'.whep-live[data-hls-id="{hls_id}"] {NO_PICTURE}',
        )
        return " ".join(words.split()) if words is not None else None

    def frames(self) -> tuple:
        """For each of the camera's <video> elements, shown or not: (frames decoded, current time), or None if it is not
        in the page. The browser keeps counting under the box, so a count that stands still is no picture arriving.
        The current time is printed only: a live stream's runs on without frames (run 51671988792)."""
        counts = self.page.evaluate(
            """(selectors) => selectors.map((s) => {
              const v = document.querySelector(s);
              if (!v) return null;
              const q = v.getVideoPlaybackQuality ? v.getVideoPlaybackQuality().totalVideoFrames : null;
              return [q, Number(v.currentTime.toFixed(2))];
            })""",
            [selector for _, selector in self._candidates()],
        )
        return tuple(tuple(c) if c is not None else None for c in counts)

    def _read(self, readings: Readings, last: dict, what: str) -> Reading:
        """One reading, box or picture, printed as `what`: `last` carries the previous shot and its player."""
        words = self.box_words()
        if words is not None:
            line = readings.add_box(words, self.frames())
            last.clear()
        else:
            shot, selector = self.shot_with_selector()
            try:
                reading = ocr.read_clock(crop_fraction(shot, *CLOCK_REGION))
            except Exception:  # noqa: BLE001 - an unreadable picture is a reading too
                reading = None
            tick = None
            if last.get("selector") == selector:
                try:
                    tick = changed_fraction(last["shot"], shot, region=CLOCK_REGION)
                except Exception:  # noqa: BLE001 - a reading's evidence must never end the check it records
                    tick = None
            last.update(shot=shot, selector=selector)
            line = readings.add(reading, selector, tick)
        print(f"[e2e] camera, {what}: {line}", flush=True)
        return readings.items[-1]

    def clock(self) -> str | None:
        """The clock the Pi burns into the picture, or None if it cannot be read."""
        return ocr.read_clock(crop_fraction(self.shot(), *CLOCK_REGION))

    def player_state(self) -> dict:
        """What the <video> element itself reports.

        Worth capturing alongside any camera failure: a stalled feed and a
        player that never started look identical in the picture but are very
        different faults. readyState 0 with no error and paused=True means the
        player never began -- usually the browser's autoplay policy.
        """
        try:
            selector = self.video_selector()
        except CameraNotShown as exc:
            return {"error": str(exc)}
        return self.page.evaluate(
            """
            (selector) => {
              const v = document.querySelector(selector);
              if (!v) return {error: 'no video element'};
              return {
                element: v.closest('.whep-live') ? 'whep' : v.id,
                videoWidth: v.videoWidth, readyState: v.readyState,
                currentTime: Number(v.currentTime.toFixed(1)), paused: v.paused,
                error: v.error ? `${v.error.code}: ${v.error.message}` : null,
                // The board pages play HLS, which Chromium cannot handle
                // natively -- it only works because video.js is fetched from a
                // third-party CDN. If that fetch fails the element just sits at
                // readyState 0 forever with no error, so say whether it loaded.
                videojs: typeof window.videojs,
                src: v.currentSrc || null,
                srcObject: Boolean(v.srcObject),
              };
            }
            """,
            selector,
        )

    def is_live(self, gap: float = 3.0) -> tuple[bool, str]:
        """True when the burned-in clock is ticking across `gap` seconds.

        What a person sees is the clock's digits changing every second, and
        that is what is measured: the fraction of the clock's pixels that
        moved between shots, in each of two halves of the gap. Reading the
        digits is a separate matter -- the clock on welland's p33 and p37 is
        grey on magenta and OCR returns rubbish for it while the picture is
        plainly live, which is how two live cameras were once reported dead.
        The digits go into the detail when they can be read, and a readable
        clock that stands still while the pixels move is reported too.
        """
        shots = [shot for shot, _ in self._sample(3, gap / 2)]
        ticks = [changed_fraction(a, b, region=CLOCK_REGION) for a, b in zip(shots, shots[1:])]
        live = all(tick > TICK for tick in ticks)
        first, second = (ocr.read_clock(crop_fraction(s, *CLOCK_REGION)) for s in (shots[0], shots[-1]))
        moved = ", ".join(f"{tick:.2%}" for tick in ticks)
        detail = f"clock {first!r} -> {second!r} (clock pixels moved {moved})"
        if live and first is not None and second is not None and not clock_advanced(first, second, gap):
            detail = f"{detail}; the digits read did not advance plausibly, so one reading is a misread"
        if not live:
            detail = f"{detail}; player {self.player_state()}"
        return live, detail

    def wait_for_change(
        self,
        before: Image.Image,
        before_selector: str,
        threshold: float,
        timeout: float,
        gap: float = 2.0,
        region: tuple = PICTURE_REGION,
    ) -> tuple[bool, str]:
        """Watch until the picture differs from `before`, or give up.

        `before_selector` is the selector `before` was taken from
        (shot_with_selector). The baseline predates whatever the caller did, so
        it cannot be retaken: if the page switches players, this raises
        PlayerSwitched rather than compare shots of two different elements.

        The feed runs about a minute behind the board, so a shot taken the
        moment the FPGA is programmed still shows the old design. A person
        keeps looking at the camera until the LEDs change; so does this.
        """
        deadline = time.monotonic() + timeout
        peak = 0.0
        while time.monotonic() < deadline:
            current, selector = self.shot_with_selector()
            if selector != before_selector:
                raise PlayerSwitched(
                    f"player switched mid-check: the baseline came from {before_selector}, this shot from {selector}"
                )
            fraction = changed_fraction(before, current, region=region)
            peak = max(peak, fraction)
            if fraction > threshold:
                return True, f"{fraction:.4%} of the picture changed (threshold {threshold:.2%})"
            time.sleep(gap)
        return False, f"at most {peak:.4%} of the picture changed within {timeout}s (threshold {threshold:.2%})"

    def keeps_changing(
        self, threshold: float, gap: float = 2.0, pairs: int = 5, region: tuple = PICTURE_REGION
    ) -> tuple[bool, str]:
        """Does the picture keep moving? A design that is running keeps the LEDs moving.

        Several pairs of shots, not one: a counter's LEDs can land on the same
        pattern in two shots two seconds apart (measured on ps1 pi7: about one
        pair in ten was identical while the counter ran), and one still pair
        is not a frozen design.
        """
        seen = []
        switches = 0
        previous, previous_selector = self.shot_with_selector()
        for _ in range(pairs):
            time.sleep(gap)
            current, selector = self.shot_with_selector()
            if selector != previous_selector:
                # The baseline is only seconds old, so retake it from the new player, once.
                switches += 1
                if switches > 1:
                    raise PlayerSwitched("player switched mid-check, twice: no two shots of one player to compare")
                previous, previous_selector = current, selector
                continue
            seen.append(changed_fraction(previous, current, region=region))
            previous = current
            if seen[-1] > threshold:
                break
        if not seen:
            raise PlayerSwitched("player switched mid-check: no two shots of one player to compare")
        moved = max(seen)
        readings = ", ".join(f"{s:.4%}" for s in seen)
        return moved > threshold, f"consecutive shots {gap}s apart differed by {readings} (threshold {threshold:.2%})"

    def reset_player(self) -> None:
        """Click the page's own "Restart the video" button, as a person would."""
        self.page.click(f"#refresh-video-player{self.port}")

    def press_play_if_offered(self) -> bool:
        """If the player is showing its big Play button, press it, as a person would."""
        button = self.page.locator(f"{self.selector} .vjs-big-play-button")
        if not button.is_visible():
            return False
        button.click()
        return True

    def check_live_with_recovery(self, timeout: float, gap: float = 3.0) -> tuple[bool, str]:
        """Wait for the picture, and if it does not come, do what a person does.

        A player that never started looks exactly like a dead camera: black,
        readyState 0. What a person sees is either the player's own Play
        button, which they press, or a black pane, for which the page offers
        "Restart the video". Both are tried, in that order. The detail says
        what was needed, because a picture that only comes after a press is
        itself a finding: measured on ps1 pi9 on 2026-09-14, three loads in
        four showed the Play button, and pressing it did nothing.
        """
        live, detail = self.check_live(timeout, gap=gap)
        if live:
            return True, detail
        if self.press_play_if_offered():
            live, after = self.check_live(timeout, gap=gap)
            if live:
                return True, f"the picture needed the player's Play button: {detail} -> {after}"
            detail = f"{detail}; pressing the player's Play button did not help ({after})"
        self.reset_player()
        live, after = self.check_live(timeout, gap=gap)
        return live, f"the picture needed the page's '{RESTART_VIDEO}' button: {detail} -> {after}"

    def check_stopped(
        self,
        timeout: float,
        gap: float = 3.0,
        consecutive: int = 5,
        cut: str | None = None,
        order: ClockOrder | None = None,
    ) -> tuple[bool, str]:
        """Wait until the picture is genuinely stuck, not merely discontinuous.

        "Not advancing plausibly" is too weak to mean "the board lost power".
        A player that stalls and then seeks to the live edge reports a large
        forward jump, and one recovering from a stall can even read backwards
        -- measured on welland pi37: '15:59:01' -> '15:59:45' -> '15:59:13'.
        None of that is a picture that stopped; it is a picture skipping
        about, which is what a buffer does, not what a dead board does.

        What a person sees when the power goes is a frame that sits there,
        clock and all. So require a clock that was readable and then stays at
        one readable value for several readings running, and whose pixels did
        not move across those same shots. An unreadable reading is never
        evidence of stopping: it may be OCR failing on a low-contrast overlay,
        a dark player or a page error, and "the board lost power" must not be
        concluded from "the clock could not be read" (the pixels moving or
        not is the audit's way to tell a faint clock that ticks from one that
        stopped, but only once a readable value agrees). A check that only
        ever saw unreadable readings reports that, as a failure of the check.
        Five shots three seconds apart: a player can stall for a few seconds
        on a live feed without the board having gone anywhere.

        Judged by StopJudge (issue 104): the run carries across a change of player while the clock stays the same, and
        the page's camera-lost box, with no frame decoded under it, is a stop too. `cut` is the gateway's off time
        (HH:MM:SS UTC); every reading also goes to `order`.
        """
        deadline = time.monotonic() + timeout
        judge = StopJudge(consecutive, cut)
        readings = Readings()  # every reading, printed as taken and listed in the detail (#104)
        last: dict = {}
        while time.monotonic() < deadline:
            item = self._read(readings, last, "waiting for the picture to stop")
            if order is not None:
                order.add(item)
            stopped = judge.feed(item)
            if stopped and item.player == BOX:
                return True, f"{stopped}; {readings}"
            if stopped:
                return True, f"{stopped} {gap}s apart; its pixels did not move; {readings}"
            time.sleep(gap)
        seen = [r.clock for r in readings.items if r.player != BOX]
        readable = [r for r in seen if r is not None]
        boxes = len(readings.items) - len(seen)
        if not readable and not boxes:
            return False, (
                f"the clock was unreadable on all {len(seen)} readings within {timeout}s, "
                f"so whether the picture stopped cannot be told; {readings}"
            )
        unreadable = len(seen) - len(readable)
        box = f", {boxes} of the box" if boxes else ""
        return False, (
            f"the picture never stuck at one readable clock value within {timeout}s; "
            f"last readings {seen[-6:]} ({unreadable} of {len(seen)} unreadable{box}){judge.why_not()}; {readings}"
        )

    def check_back(
        self, timeout: float, cut: str | None, order: ClockOrder | None = None, gap: float = 3.0
    ) -> tuple[bool, str]:
        """Is the picture back: two readings running, of one player, with readable clocks more than CUT_SLACK seconds
        after the cut that advance plausibly and whose pixels moved (issue 104)? Not merely the box gone: a picture
        from before the cut, replayed, is not the camera back. Every reading goes to `order`; reports, never raises."""
        deadline = time.monotonic() + timeout
        readings = Readings()
        last: dict = {}
        previous: Reading | None = None
        while time.monotonic() < deadline:
            try:
                item = self._read(readings, last, "waiting for the picture to come back")
            except Exception as exc:  # noqa: BLE001 - a player not shown yet, while the board boots, is a reading
                readings._keep(Reading(datetime.datetime.now(datetime.UTC), None, NONE, None, str(exc)[:200]))
                print(f"[e2e] camera, waiting for the picture to come back: {readings.lines[-1]}", flush=True)
                last.clear()
                previous = None
                time.sleep(gap)
                continue
            if order is not None:
                order.add(item)
            if (previous is not None and item.player != BOX and item.player == previous.player
                    and item.clock is not None and previous.clock is not None
                    and (cut is None or seconds_after(previous.clock, cut) > CUT_SLACK)
                    and clock_advanced(previous.clock, item.clock, gap)
                    and item.tick is not None and item.tick > TICK):
                after = f", after the cut at {cut} UTC" if cut else ""
                return True, (f"clock {previous.clock!r} -> {item.clock!r} on {item.player}{after} (clock pixels "
                              f"moved {item.tick:.2%}); {readings}")
            previous = item
            time.sleep(gap)
        return False, f"the picture was not back within {timeout}s with a clock after the cut; {readings}"

    def check_back_with_recovery(
        self, timeout: float, cut: str | None, order: ClockOrder | None = None, gap: float = 3.0
    ) -> tuple[bool, str]:
        """check_back, and if the picture does not come, what a person does: the player's Play button, then the page's
        'Restart the video' button (as check_live_with_recovery)."""
        back, detail = self.check_back(timeout, cut, order, gap)
        if back:
            return True, detail
        if self.press_play_if_offered():
            back, after = self.check_back(timeout, cut, order, gap)
            if back:
                return True, f"the picture needed the player's Play button: {detail} -> {after}"
            detail = f"{detail}; pressing the player's Play button did not help ({after})"
        self.reset_player()
        back, after = self.check_back(timeout, cut, order, gap)
        return back, f"the picture needed the page's '{RESTART_VIDEO}' button: {detail} -> {after}"

    def check_live(self, timeout: float, gap: float = 3.0) -> tuple[bool, str]:
        """Did the picture come alive within the timeout? Reports, never raises.

        For assertions, so the evidence log records what was actually seen.
        wait_until_live raises instead, which suits a precondition but makes
        any evidence entry built on it a constant.
        """
        try:
            return True, self._wait(True, timeout, gap)
        except TimeoutError as exc:
            return False, str(exc)

    def check_not_live(self, timeout: float, gap: float = 3.0) -> tuple[bool, str]:
        """Did the picture stop advancing within the timeout? Reports, never raises."""
        try:
            return True, self._wait(False, timeout, gap)
        except TimeoutError as exc:
            return False, str(exc)

    def wait_until_live(self, timeout: float, gap: float = 3.0) -> str:
        """Block until the feed is live. Returns the detail string; raises on timeout."""
        return self._wait(True, timeout, gap)

    def wait_until_not_live(self, timeout: float, gap: float = 3.0) -> str:
        """Block until the feed stops advancing -- i.e. the Pi stopped sending."""
        return self._wait(False, timeout, gap)

    def _wait(self, want_live: bool, timeout: float, gap: float) -> str:
        deadline = time.monotonic() + timeout
        detail = "never sampled"
        while time.monotonic() < deadline:
            try:
                live, detail = self.is_live(gap=gap)
            except (CameraNotShown, PlayerSwitched) as exc:
                if not want_live:
                    # "no player displayed" is not "the board stopped sending video".
                    raise
                live, detail = False, f"could not read the picture: {exc}"
            except Exception as exc:  # noqa: BLE001 - a dead player raises in many ways
                live, detail = False, f"could not read the picture: {exc}"
            if live == want_live:
                return detail
        state = "live" if want_live else "not live"
        raise TimeoutError(f"camera did not become {state} within {timeout}s ({detail})")
