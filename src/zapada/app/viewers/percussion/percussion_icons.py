"""The drawings of the percussion set: one self-made drawing per instrument (lane) of `percussion_sounds.toml`, in the
colors of the app theme, that lights up when its instrument sounds with a brightness that follows the strength of the
hit, like the pieces of the drum kit (`drum_kit`). A lane without a drawing of its own (the unnamed ones) gets a plain
disc, or the catalog icon of its track when the scene has one (`IconImages.fallback`). Pure drawing: the scene paints
each lane's icon into an image only redone when its light changes (`IconImages`)."""
from __future__ import annotations

from collections.abc import Callable

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPen, QPolygonF, QRadialGradient

from zapada.app.ui import theme
from zapada.app.ui.gpu import ImageSink, QuadBatch, new_layer
from zapada.app.viewers.drums.drum_kit import LIGHT_STEPS, MIN_BRIGHTNESS, velocity_share

# The icons are drawn on a virtual canvas of this size, which is scaled to the lane.
ICON_SIZE = 100.0
SET_ROW_LIMIT = 3
# How long a hit stays lit (the light fades linearly): a shaker keeps its light a little longer than a stick.
DECAY_SECONDS = 0.30
LONG_DECAY_SECONDS = 0.45
LONG_DECAY_LANES = frozenset({"shaker", "shakers", "tambourine", "cabasa", "gong", "bells", "triangle", "timpani"})
OUTLINE_WIDTH = 2.0


def lane_levels(starts: np.ndarray, velocities: np.ndarray, lanes: np.ndarray, lane_ids: tuple[str, ...],
                now: float) -> dict[str, float]:
    """The light of each lane at `now` (0 to 1): each hit already played adds its brightness (from its velocity) by
    what is left of its linear decay; the brightest hit of a lane wins. Future hits do not count."""
    first = int(np.searchsorted(starts, now - LONG_DECAY_SECONDS, side="left"))
    last = int(np.searchsorted(starts, now, side="right"))
    levels: dict[str, float] = {}
    shares = velocity_share(velocities[first:last])
    for position in range(first, last):
        lane = lane_ids[int(lanes[position])]
        decay = LONG_DECAY_SECONDS if lane in LONG_DECAY_LANES else DECAY_SECONDS
        remaining = 1.0 - (now - float(starts[position])) / decay
        if remaining <= 0.0:
            continue
        level = (MIN_BRIGHTNESS + (1.0 - MIN_BRIGHTNESS) * float(shares[position - first])) * remaining
        levels[lane] = max(level, levels.get(lane, 0.0))
    return levels


def light_step(level: float) -> int:
    """The level in the steps the drawing is repainted at (0 is off)."""
    return round(min(1.0, level) * LIGHT_STEPS)


def icon_key(lane: str, level: float, color: QColor, width: float, height: float, ratio: float) -> tuple:
    """What changes the drawing of a lane: if it equals the previous frame's there is no need to paint it again."""
    return (lane, light_step(level), color.rgba(), round(width * ratio), round(height * ratio), ratio,
            theme.revision())


def _blend(base: QColor, lit: QColor, amount: float) -> QColor:
    return QColor(round(base.red() + (lit.red() - base.red()) * amount),
                  round(base.green() + (lit.green() - base.green()) * amount),
                  round(base.blue() + (lit.blue() - base.blue()) * amount))


class _Palette:
    """The colors of one icon at one light: the body blends toward the part color as it lights."""

    def __init__(self, color: QColor, amount: float) -> None:
        self.amount = amount
        self.color = color
        self.head = _blend(QColor(theme.DRUM_HEAD), color, amount)
        self.shell = _blend(QColor(theme.DRUM_SHELL), color, amount * 0.55)
        self.metal = _blend(QColor(theme.DRUM_CYMBAL), color, amount)
        self.outline = QColor(theme.TEXT_FAINT)
        self.stand = QColor(theme.DRUM_STAND)

    def pen(self) -> QPen:
        return QPen(self.outline, OUTLINE_WIDTH)


def _ellipse(painter: QPainter, x: float, y: float, rx: float, ry: float, fill: QColor, palette: _Palette) -> None:
    painter.setPen(palette.pen())
    painter.setBrush(fill)
    painter.drawEllipse(QPointF(x, y), rx, ry)


def _drum(painter: QPainter, palette: _Palette, x: float, y: float, rx: float, height: float,
          ry: float | None = None) -> None:
    """A drum seen from the side: the shell and, on top, its head."""
    ry = rx * 0.38 if ry is None else ry
    painter.setPen(palette.pen())
    painter.setBrush(palette.shell)
    painter.drawRect(QRectF(x - rx, y, rx * 2, height))
    painter.drawEllipse(QPointF(x, y + height), rx, ry)
    _ellipse(painter, x, y, rx, ry, palette.head, palette)


def _snare(painter: QPainter, palette: _Palette) -> None:
    _drum(painter, palette, 50.0, 38.0, 34.0, 26.0)
    painter.setPen(QPen(palette.outline, 1.2))
    for x in (38.0, 50.0, 62.0):
        painter.drawLine(QPointF(x, 40.0), QPointF(x, 64.0))


def _bass_drum(painter: QPainter, palette: _Palette) -> None:
    _ellipse(painter, 50.0, 50.0, 38.0, 38.0, palette.shell, palette)
    _ellipse(painter, 50.0, 50.0, 29.0, 29.0, palette.head, palette)
    _ellipse(painter, 50.0, 50.0, 7.0, 7.0, palette.shell, palette)


def _tall_drums(painter: QPainter, palette: _Palette, count: int, height: float, rx: float) -> None:
    """Congas, bongos, timbales: `count` drums side by side, the first one the highest."""
    gap = rx * 2 + 4.0
    left = 50.0 - gap * (count - 1) / 2
    for number in range(count):
        top = 30.0 + number * 7.0
        _drum(painter, palette, left + number * gap, top, rx, height - number * 5.0)


def _cajon(painter: QPainter, palette: _Palette) -> None:
    painter.setPen(palette.pen())
    painter.setBrush(palette.shell)
    painter.drawRect(QRectF(24.0, 22.0, 52.0, 58.0))
    painter.setBrush(palette.head)
    painter.drawRect(QRectF(30.0, 28.0, 40.0, 34.0))
    _ellipse(painter, 50.0, 45.0, 6.0, 6.0, palette.shell, palette)


def _hand_drum(painter: QPainter, palette: _Palette) -> None:
    _drum(painter, palette, 36.0, 34.0, 24.0, 34.0)
    _drum(painter, palette, 66.0, 44.0, 20.0, 26.0)


def _toms(painter: QPainter, palette: _Palette) -> None:
    _drum(painter, palette, 33.0, 30.0, 22.0, 18.0)
    _drum(painter, palette, 67.0, 30.0, 22.0, 18.0)
    _drum(painter, palette, 50.0, 56.0, 28.0, 22.0)


def _timpani(painter: QPainter, palette: _Palette) -> None:
    painter.setPen(palette.pen())
    painter.setBrush(palette.metal)
    painter.drawChord(QRectF(20.0, 28.0, 60.0, 56.0), 180 * 16, 180 * 16)
    _ellipse(painter, 50.0, 42.0, 30.0, 11.0, palette.head, palette)


def _steelpan(painter: QPainter, palette: _Palette) -> None:
    _ellipse(painter, 50.0, 56.0, 36.0, 12.0, palette.shell, palette)
    _ellipse(painter, 50.0, 46.0, 36.0, 14.0, palette.metal, palette)
    painter.setBrush(palette.head)
    for x, y in ((36.0, 44.0), (50.0, 40.0), (64.0, 44.0), (50.0, 50.0)):
        painter.drawEllipse(QPointF(x, y), 5.0, 2.5)


def _cymbal(painter: QPainter, palette: _Palette, is_gong: bool = False, is_hihat: bool = False) -> None:
    painter.setPen(QPen(palette.stand, 3.0))
    painter.drawLine(QPointF(50.0, 50.0), QPointF(50.0, 88.0))
    if is_gong:
        painter.drawLine(QPointF(18.0, 14.0), QPointF(82.0, 14.0))
        _ellipse(painter, 50.0, 46.0, 30.0, 30.0, palette.metal, palette)
        _ellipse(painter, 50.0, 46.0, 9.0, 9.0, palette.shell, palette)
        return
    if is_hihat:
        _ellipse(painter, 50.0, 52.0, 34.0, 8.0, palette.metal, palette)
    _ellipse(painter, 50.0, 44.0, 38.0, 9.0, palette.metal, palette)
    _ellipse(painter, 50.0, 44.0, 6.0, 3.0, palette.shell, palette)


def _bell(painter: QPainter, palette: _Palette) -> None:
    """A cowbell or an agogo: a hollow metal body, narrower on top."""
    painter.setPen(palette.pen())
    painter.setBrush(palette.metal)
    painter.drawPolygon(QPolygonF([QPointF(36.0, 26.0), QPointF(64.0, 26.0), QPointF(76.0, 74.0), QPointF(24.0, 74.0)]))
    _ellipse(painter, 50.0, 74.0, 26.0, 6.0, palette.shell, palette)
    _ellipse(painter, 50.0, 26.0, 14.0, 4.0, palette.head, palette)


def _chime(painter: QPainter, palette: _Palette) -> None:
    """The bells: a bell hanging from its handle."""
    painter.setPen(palette.pen())
    painter.setBrush(palette.metal)
    painter.drawChord(QRectF(24.0, 24.0, 52.0, 56.0), 0, 180 * 16)
    painter.drawRect(QRectF(24.0, 52.0, 52.0, 18.0))
    _ellipse(painter, 50.0, 74.0, 26.0, 6.0, palette.shell, palette)
    _ellipse(painter, 50.0, 78.0, 5.0, 5.0, palette.head, palette)
    painter.drawLine(QPointF(50.0, 24.0), QPointF(50.0, 12.0))


def _triangle(painter: QPainter, palette: _Palette) -> None:
    painter.setPen(QPen(_blend(QColor(theme.TEXT_FAINT), palette.color, palette.amount), 5.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPolygon(QPolygonF([QPointF(50.0, 22.0), QPointF(80.0, 74.0), QPointF(20.0, 74.0)]))
    painter.setPen(QPen(palette.stand, 2.0))
    painter.drawLine(QPointF(50.0, 22.0), QPointF(50.0, 10.0))


def _tambourine(painter: QPainter, palette: _Palette) -> None:
    """A tambourine: a frame with its jingles."""
    _ellipse(painter, 50.0, 50.0, 36.0, 36.0, palette.shell, palette)
    _ellipse(painter, 50.0, 50.0, 28.0, 28.0, palette.head, palette)
    for step in range(6):
        angle = step * np.pi / 3
        painter.setBrush(palette.metal)
        painter.drawEllipse(QPointF(50.0 + 32.0 * np.cos(angle), 50.0 + 32.0 * np.sin(angle)), 6.0, 6.0)


def _shakers(painter: QPainter, palette: _Palette) -> None:
    """A pair of maracas: a rounded body on a short handle."""
    for x, tilt in ((34.0, -18.0), (66.0, 18.0)):
        painter.save()
        painter.translate(x, 50.0)
        painter.rotate(tilt)
        painter.setPen(palette.pen())
        painter.setBrush(palette.shell)
        painter.drawRoundedRect(QRectF(-4.0, 6.0, 8.0, 30.0), 3.0, 3.0)
        _ellipse(painter, 0.0, -8.0, 15.0, 20.0, palette.head, palette)
        painter.restore()


def _sticks(painter: QPainter, palette: _Palette) -> None:
    """Claves and the wood block: two sticks crossing over a block of wood."""
    painter.setPen(palette.pen())
    painter.setBrush(palette.metal)
    painter.drawRoundedRect(QRectF(24.0, 50.0, 52.0, 26.0), 5.0, 5.0)
    painter.setBrush(palette.shell)
    painter.drawRoundedRect(QRectF(34.0, 60.0, 32.0, 5.0), 2.0, 2.0)
    painter.setPen(QPen(palette.head, 7.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(QPointF(30.0, 24.0), QPointF(62.0, 44.0))
    painter.drawLine(QPointF(70.0, 24.0), QPointF(38.0, 44.0))


def _guiro(painter: QPainter, palette: _Palette) -> None:
    """The guiro: a ridged gourd."""
    painter.setPen(palette.pen())
    painter.setBrush(palette.metal)
    painter.drawRoundedRect(QRectF(14.0, 38.0, 72.0, 28.0), 14.0, 14.0)
    painter.setPen(QPen(palette.shell, 2.0))
    for x in range(26, 78, 7):
        painter.drawLine(QPointF(x, 43.0), QPointF(x, 61.0))


def _bars(painter: QPainter, palette: _Palette) -> None:
    """Mallet percussion: bars of growing length."""
    painter.setPen(palette.pen())
    for number in range(5):
        painter.setBrush(palette.metal if number % 2 == 0 else palette.head)
        length = 30.0 + (4 - number) * 8.0
        painter.drawRoundedRect(QRectF(16.0 + number * 14.0, 70.0 - length, 11.0, length), 2.0, 2.0)


def _hands(painter: QPainter, palette: _Palette) -> None:
    """Hand claps: two open hands meeting."""
    painter.setPen(palette.pen())
    painter.setBrush(palette.head)
    painter.drawRoundedRect(QRectF(22.0, 34.0, 26.0, 36.0), 10.0, 10.0)
    painter.setBrush(palette.metal)
    painter.drawRoundedRect(QRectF(52.0, 34.0, 26.0, 36.0), 10.0, 10.0)


def _disc(painter: QPainter, palette: _Palette) -> None:
    _ellipse(painter, 50.0, 50.0, 28.0, 28.0, palette.head, palette)
    _ellipse(painter, 50.0, 50.0, 8.0, 8.0, palette.shell, palette)


ICON_PAINTERS: dict[str, Callable[[QPainter, _Palette], None]] = {
    "crash": lambda painter, palette: _cymbal(painter, palette),
    "ride": lambda painter, palette: _cymbal(painter, palette),
    "hihat": lambda painter, palette: _cymbal(painter, palette, is_hihat=True),
    "gong": lambda painter, palette: _cymbal(painter, palette, is_gong=True),
    "triangle": _triangle,
    "bells": _chime,
    "tambourine": _tambourine,
    "shaker": _shakers,
    "cabasa": _shakers,
    "shakers": _tambourine,
    "guiro": _guiro,
    "claves": _sticks,
    "wood-block": _sticks,
    "claves-wood-block": _sticks,
    "cowbell": _bell,
    "agogo": _bell,
    "cowbell-agogo": _bell,
    "mallets": _bars,
    "steelpan": _steelpan,
    "clap": _hands,
    "side-stick": _sticks,
    "snare": _snare,
    "timbales": lambda painter, palette: _tall_drums(painter, palette, 2, 30.0, 18.0),
    "bongos": lambda painter, palette: _tall_drums(painter, palette, 2, 28.0, 17.0),
    "congas": lambda painter, palette: _tall_drums(painter, palette, 2, 44.0, 17.0),
    "hand-drum": _hand_drum,
    "hand-drums": _hand_drum,
    "cajon": _cajon,
    "toms": _toms,
    "timpani": _timpani,
    "kick": _bass_drum,
    "kick-low-tom": _bass_drum,
}


def has_drawing(lane: str) -> bool:
    return lane in ICON_PAINTERS


def paint_icon(painter: QPainter, width: float, height: float, lane: str, level: float, color: QColor,
               fallback: QIcon | None = None) -> None:
    """Draws the icon of `lane` centered in `width` x `height` (its proportion does not change) with its light `level`
    (0 off to 1 full): the body takes the part color and a halo shines around it. A lane without a drawing takes the
    `fallback` icon (the catalog icon of its track) at that size, or a plain disc."""
    scale = min(width / ICON_SIZE, height / ICON_SIZE)
    amount = min(1.0, level)
    palette = _Palette(color, amount)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate((width - ICON_SIZE * scale) / 2, (height - ICON_SIZE * scale) / 2)
    painter.scale(scale, scale)
    if amount > 0.0:
        glow = QColor(color)
        gradient = QRadialGradient(QPointF(50.0, 50.0), 62.0)
        glow.setAlphaF(0.55 * amount)
        gradient.setColorAt(0.0, glow)
        glow.setAlphaF(0.0)
        gradient.setColorAt(1.0, glow)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(gradient))
        painter.drawEllipse(QPointF(50.0, 50.0), 62.0, 62.0)
    if lane in ICON_PAINTERS:
        ICON_PAINTERS[lane](painter, palette)
    elif fallback is not None and not fallback.isNull():
        painter.drawPixmap(QRectF(10.0, 10.0, 80.0, 80.0).toRect(), fallback.pixmap(round(80 * scale) or 1))
    else:
        _disc(painter, palette)
    painter.restore()


class IconImages:
    """The drawings a scene paints (the instruments of a set, the instrument of a single one, the icon of each row),
    each an image redone only when its light, color or size change. `fallback` is the catalog icon of the part, for
    an instrument without a drawing of its own."""

    def __init__(self, prefix: str) -> None:
        self.prefix = prefix
        self.fallback: QIcon | None = None
        self._keys: dict[str, tuple] = {}
        self._images: dict[str, object] = {}

    def add(self, batch: QuadBatch, renderer: ImageSink, name: str, lane: str, level: float, area: QRectF,
            color: QColor, ratio: float) -> None:
        key = (*icon_key(lane, level, color, area.width(), area.height(), ratio), self.fallback is not None
               and self.fallback.cacheKey())
        image_name = f"{self.prefix}.{name}"
        if self._keys.get(image_name) != key:
            image = new_layer(area.width(), area.height(), ratio)
            painter = QPainter(image)
            paint_icon(painter, area.width(), area.height(), lane, level, color, self.fallback)
            painter.end()
            self._images[image_name], self._keys[image_name] = image, key
        renderer.set_image(image_name, self._images[image_name], key)
        batch.add_image(image_name, area.left(), area.top(), area.width(), area.height())


def set_layout(count: int, area: QRectF) -> list[QRectF]:
    """Where the drawings of `count` instruments (1 to 8 and more) go in `area`, as a percussion setup: up to 3 in a
    row, more in 2 rows (the far row, with the fewer, above the near one), each row centered and the drawings as large
    as the width of the widest row and the height of the rows allow."""
    if count <= 0:
        return []
    far = 0 if count <= SET_ROW_LIMIT else count // 2
    rows = [row for row in (far, count - far) if row]
    size = min(area.width() / max(rows), area.height() / len(rows))
    rects = []
    top = area.top() + (area.height() - size * len(rows)) / 2
    for row_index, in_row in enumerate(rows):
        left = area.left() + (area.width() - size * in_row) / 2
        rects.extend(QRectF(left + column * size, top + row_index * size, size, size) for column in range(in_row))
    return rects
