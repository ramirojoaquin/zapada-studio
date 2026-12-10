"""Approach rings (VIS-23, VIS-27): over the drawing of the bandoneon and the button accordion, each coming note shows a
ring that shrinks over its button and reaches the exact size of the button at the instant of the attack. A chord has
several at once.

The ring is a texture of a hollow circle (one per color) scaled on each frame: the engine shaders are precompiled
binaries without a stroke mode, and the panel is an image uploaded once per note, so the rings, which change on every
frame, are shapes of the scene batch.

The lead (`RING_LEAD_SECONDS`) is 1.5 s: between 1 and 2 s, the time an eye takes to go from the lane to the drawing
and a finger to get ready, and short enough that a melody of 4 notes per second never has more than 6 rings at once
(with 2 s there would be 8 and the drawing fills up). The ring is born 3.2 times larger than the button and fades in,
so it does not jump to the eye.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen

from zapada.app.ui.gpu import LAYER_FORMAT, ImageSink, QuadBatch

RING_LEAD_SECONDS = 1.5
RING_START_SCALE = 3.2
RING_MIN_OPACITY = 0.2
RING_TEXTURE_SIZE = 128
RING_STROKE_FRACTION = 0.07


def ring_scale(seconds_until: float, lead: float = RING_LEAD_SECONDS, start_scale: float = RING_START_SCALE
               ) -> float | None:
    """The size of the ring relative to the button (1 is the button size) `seconds_until` before the attack:
    `start_scale` on entering the lead and 1 at the attack. None if it has not entered yet or already attacked (the
    button is lit)."""
    if seconds_until <= 0 or seconds_until > lead:
        return None
    return 1.0 + (start_scale - 1.0) * seconds_until / lead


def ring_opacity(seconds_until: float, lead: float = RING_LEAD_SECONDS) -> float:
    """The opacity: rises from `RING_MIN_OPACITY` to 1 from entering the lead until the attack."""
    progress = 1.0 - max(0.0, min(lead, seconds_until)) / lead
    return RING_MIN_OPACITY + (1.0 - RING_MIN_OPACITY) * progress


@dataclass(frozen=True)
class RingTargets:
    """The notes that can have a ring: their start (seconds, ascending), the button (the diagram key) and the color
    (RGBA)."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    places: tuple[tuple, ...] = ()
    colors: tuple[int, ...] = ()


def upcoming_rings(targets: RingTargets, now: float, lead: float = RING_LEAD_SECONDS) -> list[tuple[tuple, int, float]]:
    """(button, color, seconds until the attack) of each note attacking in (now, now + lead]."""
    first = int(np.searchsorted(targets.starts, now, side="right"))
    last = int(np.searchsorted(targets.starts, now + lead, side="right"))
    return [(targets.places[index], targets.colors[index], float(targets.starts[index]) - now)
            for index in range(first, last)]


def ring_image(rgba: int) -> QImage:
    """The hollow circle of color `rgba` touching the edge of the image."""
    image = QImage(RING_TEXTURE_SIZE, RING_TEXTURE_SIZE, LAYER_FORMAT)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    stroke = RING_TEXTURE_SIZE * RING_STROKE_FRACTION
    pen = QPen(QColor.fromRgba(rgba), stroke)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(QRectF(stroke / 2, stroke / 2, RING_TEXTURE_SIZE - stroke, RING_TEXTURE_SIZE - stroke))
    painter.end()
    return image


class ApproachRings:
    """Draws the rings of a scene into a `QuadBatch`."""

    def __init__(self, key: str) -> None:
        self._key = key
        self._images: dict[int, QImage] = {}

    def paint(self, batch: QuadBatch, renderer: ImageSink, targets: RingTargets,
              places: dict[tuple, tuple[QPointF, float]], now: float) -> int:
        """Adds the rings and returns how many it drew."""
        count = 0
        for place, rgba, seconds_until in upcoming_rings(targets, now):
            scale = ring_scale(seconds_until)
            geometry = places.get(place)
            if scale is None or geometry is None:
                continue
            center, radius = geometry
            image_key = f"{self._key}.ring.{rgba:08x}"
            if rgba not in self._images:
                self._images[rgba] = ring_image(rgba)
            renderer.set_image(image_key, self._images[rgba], 0)
            half = radius * scale
            batch.add_image(image_key, center.x() - half, center.y() - half, 2 * half, 2 * half,
                            ring_opacity(seconds_until))
            count += 1
        return count
