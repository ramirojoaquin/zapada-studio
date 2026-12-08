"""Anillos de aproximación (VIS-23, VIS-27): sobre el dibujo del bandoneón y del acordeón de botones, cada nota que
viene muestra un anillo que se achica sobre su botón y llega al tamaño exacto del botón en el instante del ataque.
Con un acorde hay varios a la vez.

El anillo es una textura de un círculo hueco (una por color) que se escala en cada cuadro: los shaders del motor son
binarios precompilados y no tienen un modo de trazo, y el panel es una imagen que se sube una vez por nota, así que
los anillos, que cambian en cada cuadro, son formas del lote de la escena.

El adelanto (`RING_LEAD_SECONDS`) es de 1,5 s: entre 1 y 2 s, el tiempo que un ojo tarda en ir del carril al dibujo
y un dedo en prepararse, y lo bastante corto para que en una melodía de 4 notas por segundo no haya más de 6 anillos
a la vez (con 2 s serían 8 y el dibujo se llena). El anillo nace 3,2 veces más grande que el botón y aparece con la
opacidad subiendo, para que no salte a la vista."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen

from zapada.app.ui.gpu import LAYER_FORMAT, QuadBatch, QuadRenderer

RING_LEAD_SECONDS = 1.5
RING_START_SCALE = 3.2
RING_MIN_OPACITY = 0.2
RING_TEXTURE_SIZE = 128
RING_STROKE_FRACTION = 0.07


def ring_scale(seconds_until: float, lead: float = RING_LEAD_SECONDS, start_scale: float = RING_START_SCALE
               ) -> float | None:
    """El tamaño del anillo respecto del botón (1 es el tamaño del botón) a `seconds_until` del ataque: `start_scale`
    al entrar en el adelanto y 1 en el ataque. None si todavía no entró o ya atacó (el botón está encendido)."""
    if seconds_until <= 0 or seconds_until > lead:
        return None
    return 1.0 + (start_scale - 1.0) * seconds_until / lead


def ring_opacity(seconds_until: float, lead: float = RING_LEAD_SECONDS) -> float:
    """La opacidad: sube de `RING_MIN_OPACITY` a 1 desde que entra en el adelanto hasta el ataque."""
    progress = 1.0 - max(0.0, min(lead, seconds_until)) / lead
    return RING_MIN_OPACITY + (1.0 - RING_MIN_OPACITY) * progress


@dataclass(frozen=True)
class RingTargets:
    """Las notas que pueden tener anillo: su inicio (segundos, de menor a mayor), el botón (la clave del diagrama) y
    el color (RGBA)."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    places: tuple[tuple, ...] = ()
    colors: tuple[int, ...] = ()


def upcoming_rings(targets: RingTargets, now: float, lead: float = RING_LEAD_SECONDS) -> list[tuple[tuple, int, float]]:
    """(botón, color, segundos hasta el ataque) de cada nota que ataca en (now, now + lead]."""
    first = int(np.searchsorted(targets.starts, now, side="right"))
    last = int(np.searchsorted(targets.starts, now + lead, side="right"))
    return [(targets.places[index], targets.colors[index], float(targets.starts[index]) - now)
            for index in range(first, last)]


def ring_image(rgba: int) -> QImage:
    """El círculo hueco del color `rgba` que toca el borde de la imagen."""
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
    """Dibuja los anillos de una escena en un `QuadBatch`."""

    def __init__(self, key: str) -> None:
        self._key = key
        self._images: dict[int, QImage] = {}

    def paint(self, batch: QuadBatch, renderer: QuadRenderer, targets: RingTargets,
              places: dict[tuple, tuple[QPointF, float]], now: float) -> int:
        """Suma los anillos y devuelve cuántos dibujó."""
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
