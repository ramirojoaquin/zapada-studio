"""Approach cues: on the drawing of an instrument (the keys, the neck, the drum kit, the percussion set, the fingering
of the winds, the voice), the next note to sound is announced on the spot where it will sound. Only those drawings
have cues: the notation views (the rolls, the falling notes, the lanes, the staff, the tablature, the lyrics) never
change with them.

- Closing ring (`CueMode.RING`): a thin outline in the accent color, born slightly larger than the spot, closes onto
  it and reaches the spot's own size at the instant of the attack, fading in. A round spot (a drum, a string
  position, a button) gets a circle; a piano key gets a rounded rectangle that follows the key's shape. It is never
  larger than the spot's room (half the distance to the neighbors), so it never covers a neighbor, and it is
  translucent, so it never hides the drawing.
- Fade in (`CueMode.FADE`): the spot itself lights up softly, from nothing to `FADE_MAX_OPACITY`, as the note
  approaches.
- Each spot has at most one cue, that of its next note, and it disappears the instant that note sounds.

The window is `UpcomingNotes.seconds`: how long before the attack the cue appears (`DEFAULT_CUE_SECONDS`, between
`MIN_CUE_SECONDS` and `MAX_CUE_SECONDS`), a setting of the app. "No cue" is the same as Upcoming off.

The outlines are drawn by the engine shader (mode ring) analytically smoothed at the device's resolution, so they are
crisp at any size and pixel ratio.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

import numpy as np
from PySide6.QtCore import QPointF, QRectF

from zapada.app.ui import theme
from zapada.app.ui.gpu import QuadBatch, premultiplied


class CueMode(StrEnum):
    OFF = "off"
    FADE = "fade"
    RING = "ring"


CUE_MODES = tuple(CueMode)
DEFAULT_CUE_MODE = CueMode.RING
DEFAULT_CUE_SECONDS = 0.5
MIN_CUE_SECONDS = 0.25
MAX_CUE_SECONDS = 2.0
# The slider of the window moves in quarters of a second.
CUE_STEPS_PER_SECOND = 4
RING_START_SCALE = 1.4
RING_MIN_OPACITY = 0.25
RING_MAX_OPACITY = 0.9
RING_STROKE = 1.5
KEY_START_GROWTH = 7.0
KEY_CORNER_RADIUS = 3.0
FADE_MAX_OPACITY = 0.6


def clamp_cue_seconds(seconds: float) -> float:
    """`seconds` kept between `MIN_CUE_SECONDS` and `MAX_CUE_SECONDS`."""
    return max(MIN_CUE_SECONDS, min(MAX_CUE_SECONDS, float(seconds)))


# A round spot of a cue: its center, the radius of the note's own dot (where the ring ends) and its room (the largest
# radius the ring may start at without covering a neighbor).
type RoundSpot = tuple[QPointF, float, float]


@dataclass(frozen=True)
class KeySpot:
    """A spot shaped like a rectangle (a piano key): the ring closes onto `rect` keeping its shape."""

    rect: QRectF


type CueSpot = RoundSpot | KeySpot


@dataclass
class UpcomingNotes:
    """What the instrument drawings show of the notes that are coming (one shared state, set from the settings)."""

    cue: CueMode = DEFAULT_CUE_MODE
    last_style: CueMode = DEFAULT_CUE_MODE
    seconds: float = DEFAULT_CUE_SECONDS

    @property
    def is_shown(self) -> bool:
        return self.cue != CueMode.OFF

    def cue_mode(self) -> CueMode:
        return self.cue

    def choose(self, mode: CueMode) -> None:
        """Sets the cue; the last style other than "No cue" is what the toggle brings back."""
        self.cue = mode
        if mode != CueMode.OFF:
            self.last_style = mode

    def toggled(self) -> CueMode:
        """The cue the toggle leads to: off if there is one, the last style if there is none."""
        return CueMode.OFF if self.is_shown else self.last_style


UPCOMING = UpcomingNotes()


def ring_scale(seconds_until: float, lead: float = DEFAULT_CUE_SECONDS, start_scale: float = RING_START_SCALE
               ) -> float | None:
    """The size of the ring relative to the spot (1 is the spot size) `seconds_until` before the attack:
    `start_scale` on entering the lead and 1 at the attack. None if it has not entered yet or already attacked (the
    spot is lit)."""
    if seconds_until <= 0 or seconds_until > lead:
        return None
    return 1.0 + (start_scale - 1.0) * seconds_until / lead


def ring_opacity(seconds_until: float, lead: float = DEFAULT_CUE_SECONDS) -> float:
    """The opacity of a ring: rises from `RING_MIN_OPACITY` to `RING_MAX_OPACITY` from entering the lead until the
    attack."""
    progress = 1.0 - max(0.0, min(lead, seconds_until)) / lead
    return RING_MIN_OPACITY + (RING_MAX_OPACITY - RING_MIN_OPACITY) * progress


def fade_opacity(seconds_until: float, lead: float = DEFAULT_CUE_SECONDS) -> float:
    """The opacity of a fade-in cue: 0 on entering the lead, `FADE_MAX_OPACITY` at the attack, eased (smoothstep) so
    it starts gently. 0 outside the lead."""
    if seconds_until <= 0 or seconds_until > lead:
        return 0.0
    progress = 1.0 - seconds_until / lead
    return FADE_MAX_OPACITY * progress * progress * (3.0 - 2.0 * progress)


@dataclass(frozen=True)
class RingTargets:
    """The notes that can have a cue: their start (seconds, ascending) and the spot (the key of the viewer's places)."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    places: tuple[tuple, ...] = ()


def upcoming_rings(targets: RingTargets, now: float, lead: float = DEFAULT_CUE_SECONDS) -> list[tuple[tuple, float]]:
    """(spot, seconds until the attack) of each note attacking in (now, now + lead]."""
    first = int(np.searchsorted(targets.starts, now, side="right"))
    last = int(np.searchsorted(targets.starts, now + lead, side="right"))
    return [(targets.places[index], float(targets.starts[index]) - now)
            for index in range(first, last)]


def with_rooms(places: Mapping[tuple, tuple[QPointF, float]]) -> dict[tuple, CueSpot]:
    """The spots of a drawing with their room: half the distance to the nearest other spot's center (never less than
    the spot's own radius), so the rings of 2 neighbors never overlap."""
    keys = list(places)
    if not keys:
        return {}
    points = np.array([(places[key][0].x(), places[key][0].y()) for key in keys], dtype=np.float64)
    distances = np.hypot(points[:, None, 0] - points[None, :, 0], points[:, None, 1] - points[None, :, 1])
    np.fill_diagonal(distances, np.inf)
    # Two keys of the same spot (the same button reached from 2 places) are not neighbors.
    distances[distances < 0.5] = np.inf
    nearest = distances.min(axis=1)
    return {key: (places[key][0], places[key][1], max(places[key][1], float(nearest[index]) / 2))
            for index, key in enumerate(keys)}


def cue_rect(spot: CueSpot, seconds_until: float, lead: float, is_filled: bool) -> tuple[QRectF, float]:
    """The rectangle of the cue of `spot` `seconds_until` before the attack, and its corner radius. A round spot gives
    a square with corners of half its side (a circle); a key keeps its shape and its corners."""
    if isinstance(spot, KeySpot):
        growth = 0.0 if is_filled else KEY_START_GROWTH * seconds_until / lead
        return spot.rect.adjusted(-growth, -growth, growth, growth), KEY_CORNER_RADIUS + growth
    center, radius, room = spot
    scale = 1.0 if is_filled else ring_scale(seconds_until, lead, max(1.0, min(RING_START_SCALE, room / radius)))
    half = radius * (scale or 1.0)
    return QRectF(center.x() - half, center.y() - half, 2 * half, 2 * half), half


def faded(color: tuple[float, float, float, float], opacity: float) -> tuple[float, float, float, float]:
    """A premultiplied color at `opacity` of its own."""
    return tuple(channel * opacity for channel in color)


def paint_cues(batch: QuadBatch, targets: RingTargets,
               places: Mapping[tuple, CueSpot] | Callable[[tuple], CueSpot | None], now: float,
               mode: CueMode | None = None, seconds: float | None = None) -> int:
    """Adds the approach cues of a scene to `batch`, in the mode and with the window of `UPCOMING` unless the caller
    gives them, and returns how many it drew. `places` gives the spot of each place: a mapping, or a function for the
    viewers that compute only the spots about to sound. A spot gets only the cue of its next note."""
    mode = UPCOMING.cue_mode() if mode is None else mode
    seconds = UPCOMING.seconds if seconds is None else seconds
    if mode == CueMode.OFF:
        return 0
    is_filled = mode == CueMode.FADE
    accent = premultiplied(theme.ACCENT)
    count = 0
    cued: set[tuple[int, int]] = set()
    for place, seconds_until in upcoming_rings(targets, now, seconds):
        spot = places(place) if callable(places) else places.get(place)
        if spot is None:
            continue
        rect, corner = cue_rect(spot, seconds_until, seconds, is_filled)
        cell = (round(rect.center().x()), round(rect.center().y()))
        if cell in cued:
            continue
        cued.add(cell)
        opacity = fade_opacity(seconds_until, seconds) if is_filled else ring_opacity(seconds_until, seconds)
        rows = np.array([[rect.x(), rect.y(), rect.width(), rect.height()]])
        if is_filled:
            batch.add_shapes(rows, faded(accent, opacity), radius=corner)
        else:
            batch.add_rings(rows, faded(accent, opacity), RING_STROKE, corner)
        count += 1
    return count
