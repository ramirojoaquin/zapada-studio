"""Approach cues: in the viewers that do not draw the notes coming (the keys alone, the necks, the valves, the slide,
the harmonica, the bandoneon and the accordions, the drum kit, the percussion set and the voice), each coming note is
announced on the spot where it will sound.

- Closing ring (`CueMode.RING`): a ring born larger than the spot closes onto it and reaches the spot's own size at
  the instant of the attack, fading in so it does not jump to the eye. It is born at most `RING_START_SCALE` times
  the spot and never larger than the spot's room (the `room` of its geometry: half the distance to the neighboring
  strings, buttons or pieces, the key width on the piano), so it never covers a neighbor; and each spot has at most
  one cue, that of its nearest coming note.
- Fade in (`CueMode.FADE`): the spot itself lights up softly, from nothing to `FADE_MAX_OPACITY`, as the note
  approaches.

The lead follows the lookahead of the notes (`UpcomingNotes.lead`, the Lookahead setting of Falling): the same
seconds the rolls show ahead. "Upcoming notes" off (`UpcomingNotes.is_shown`) turns every cue off, together with the
lookahead of the rolls, the next frame and the coming hits.

The cue is a texture of a hollow (ring) or filled (fade) circle, one per color, scaled on each frame: the engine
shaders are precompiled binaries without a stroke mode, so the cues, which change on every frame, are images of the
scene batch drawn on the QRhi path.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen

from zapada.app.ui.gpu import LAYER_FORMAT, ImageSink, QuadBatch
from zapada.works.view_state import DEFAULT_LOOKAHEAD_SECONDS


class CueMode(StrEnum):
    OFF = "off"
    FADE = "fade"
    RING = "ring"


CUE_MODES = tuple(CueMode)
DEFAULT_CUE_MODE = CueMode.RING
RING_LEAD_SECONDS = 1.5
RING_START_SCALE = 3.2
RING_MIN_OPACITY = 0.2
FADE_MAX_OPACITY = 0.6
CUE_TEXTURE_SIZE = 128
RING_STROKE_FRACTION = 0.07


# A spot of a cue: its center, the radius of the note's own dot (where the ring ends) and its room (the largest radius
# the ring may start at without covering a neighbor).
type CueSpot = tuple[QPointF, float, float]


@dataclass
class UpcomingNotes:
    """What every viewer shows of the notes that are coming (one shared state, set from the settings)."""

    is_shown: bool = True
    cue: CueMode = DEFAULT_CUE_MODE
    lead: float = DEFAULT_LOOKAHEAD_SECONDS

    def cue_mode(self) -> CueMode:
        """The cue the viewers draw now: none while the upcoming notes are hidden."""
        return self.cue if self.is_shown else CueMode.OFF


UPCOMING = UpcomingNotes()


def without_upcoming(starts: np.ndarray, positions: np.ndarray, now: float) -> np.ndarray:
    """The positions of the notes that already started while the upcoming notes are hidden; all of them otherwise."""
    if UPCOMING.is_shown:
        return positions
    return positions[starts[positions] <= now]


def ring_scale(seconds_until: float, lead: float = RING_LEAD_SECONDS, start_scale: float = RING_START_SCALE
               ) -> float | None:
    """The size of the ring relative to the spot (1 is the spot size) `seconds_until` before the attack:
    `start_scale` on entering the lead and 1 at the attack. None if it has not entered yet or already attacked (the
    spot is lit)."""
    if seconds_until <= 0 or seconds_until > lead:
        return None
    return 1.0 + (start_scale - 1.0) * seconds_until / lead


def ring_opacity(seconds_until: float, lead: float = RING_LEAD_SECONDS) -> float:
    """The opacity of a ring: rises from `RING_MIN_OPACITY` to 1 from entering the lead until the attack."""
    progress = 1.0 - max(0.0, min(lead, seconds_until)) / lead
    return RING_MIN_OPACITY + (1.0 - RING_MIN_OPACITY) * progress


def fade_opacity(seconds_until: float, lead: float = RING_LEAD_SECONDS) -> float:
    """The opacity of a fade-in cue: 0 on entering the lead, `FADE_MAX_OPACITY` at the attack, eased (smoothstep) so
    it starts gently. 0 outside the lead."""
    if seconds_until <= 0 or seconds_until > lead:
        return 0.0
    progress = 1.0 - seconds_until / lead
    return FADE_MAX_OPACITY * progress * progress * (3.0 - 2.0 * progress)


@dataclass(frozen=True)
class RingTargets:
    """The notes that can have a cue: their start (seconds, ascending), the spot (the key of the viewer's places)
    and the color (RGBA)."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    places: tuple[tuple, ...] = ()
    colors: tuple[int, ...] = ()


def upcoming_rings(targets: RingTargets, now: float, lead: float = RING_LEAD_SECONDS) -> list[tuple[tuple, int, float]]:
    """(spot, color, seconds until the attack) of each note attacking in (now, now + lead]."""
    first = int(np.searchsorted(targets.starts, now, side="right"))
    last = int(np.searchsorted(targets.starts, now + lead, side="right"))
    return [(targets.places[index], targets.colors[index], float(targets.starts[index]) - now)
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


def cue_image(rgba: int, is_filled: bool) -> QImage:
    """The circle of color `rgba` touching the edge of the image: hollow for the ring, filled for the fade."""
    image = QImage(CUE_TEXTURE_SIZE, CUE_TEXTURE_SIZE, LAYER_FORMAT)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if is_filled:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor.fromRgba(rgba))
        painter.drawEllipse(QRectF(0, 0, CUE_TEXTURE_SIZE, CUE_TEXTURE_SIZE))
    else:
        stroke = CUE_TEXTURE_SIZE * RING_STROKE_FRACTION
        painter.setPen(QPen(QColor.fromRgba(rgba), stroke))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QRectF(stroke / 2, stroke / 2, CUE_TEXTURE_SIZE - stroke, CUE_TEXTURE_SIZE - stroke))
    painter.end()
    return image


class ApproachRings:
    """Draws the approach cues of a scene into a `QuadBatch`, in the mode and with the lead of `UPCOMING` unless the
    caller gives them."""

    def __init__(self, key: str) -> None:
        self._key = key
        self._images: dict[tuple[int, bool], QImage] = {}

    def paint(self, batch: QuadBatch, renderer: ImageSink, targets: RingTargets,
              places: Mapping[tuple, CueSpot] | Callable[[tuple], CueSpot | None],
              now: float, mode: CueMode | None = None, lead: float | None = None) -> int:
        """Adds the cues and returns how many it drew. `places` gives the spot of each place (`CueSpot`): a mapping,
        or a function for the viewers that compute only the spots about to sound. A spot gets only the cue of its
        nearest coming note."""
        mode = UPCOMING.cue_mode() if mode is None else mode
        lead = UPCOMING.lead if lead is None else lead
        if mode == CueMode.OFF:
            return 0
        is_filled = mode == CueMode.FADE
        count = 0
        cued: set[tuple[int, int]] = set()
        for place, rgba, seconds_until in upcoming_rings(targets, now, lead):
            geometry = places(place) if callable(places) else places.get(place)
            if geometry is None:
                continue
            center, radius, room = geometry
            spot = (round(center.x()), round(center.y()))
            if spot in cued:
                continue
            cued.add(spot)
            if is_filled:
                scale, opacity = 1.0, fade_opacity(seconds_until, lead)
            else:
                start_scale = max(1.0, min(RING_START_SCALE, room / radius))
                scale = ring_scale(seconds_until, lead, start_scale)
                opacity = ring_opacity(seconds_until, lead)
            if scale is None or opacity <= 0:
                continue
            image_key = f"{self._key}.cue.{'fill' if is_filled else 'ring'}.{rgba:08x}"
            if (rgba, is_filled) not in self._images:
                self._images[(rgba, is_filled)] = cue_image(rgba, is_filled)
            renderer.set_image(image_key, self._images[(rgba, is_filled)], 0)
            half = radius * scale
            batch.add_image(image_key, center.x() - half, center.y() - half, 2 * half, 2 * half, opacity)
            count += 1
        return count
