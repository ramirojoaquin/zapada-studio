"""Images that the style sheet asks for as files: the spin box arrows, the checkbox tick and the radio button dot.
They are drawn once with the theme colors and stored in the app's cache folder."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QPointF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPolygonF

from zapada.runtime import locations

ARROW_SIZE = 10
INDICATOR_MARK_SIZE = 12  # the inside of the 14 px checkbox, without its 1 px border
IMAGE_SCALE = 2


def _draw_image(size: int, paint: Callable[[QPainter, float], None]) -> QImage:
    pixels = size * IMAGE_SCALE
    image = QImage(QSize(pixels, pixels), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    paint(painter, pixels)
    painter.end()
    return image


def _paint_arrow(is_up: bool, color: QColor) -> Callable[[QPainter, float], None]:
    def paint(painter: QPainter, size: float) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        top, bottom = size * 0.34, size * 0.66
        left, middle, right = size * 0.2, size * 0.5, size * 0.8
        if is_up:
            points = [QPointF(left, bottom), QPointF(middle, top), QPointF(right, bottom)]
        else:
            points = [QPointF(left, top), QPointF(middle, bottom), QPointF(right, top)]
        painter.drawPolygon(QPolygonF(points))
    return paint


def _paint_check(color: QColor) -> Callable[[QPainter, float], None]:
    def paint(painter: QPainter, size: float) -> None:
        pen = QPen(color, size * 0.14)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        path = QPainterPath(QPointF(size * 0.2, size * 0.52))
        path.lineTo(QPointF(size * 0.42, size * 0.74))
        path.lineTo(QPointF(size * 0.8, size * 0.28))
        painter.drawPath(path)
    return paint


def _paint_dot(color: QColor) -> Callable[[QPainter, float], None]:
    def paint(painter: QPainter, size: float) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(size / 2, size / 2), size * 0.26, size * 0.26)
    return paint


def _cache_folder(name: str) -> Path:
    folder = locations.resolve(locations.CACHE) / "theme" / name
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _write_image(path: Path, draw: Callable[[], QImage]) -> str:
    """The path with forward slashes, ready for url(); the image is drawn only if it is not in the cache yet."""
    if not path.is_file() and not draw().save(str(path)):
        raise OSError(f"No se pudo guardar la imagen del tema en {path}")
    return path.as_posix()


def write_spin_arrows(color: QColor) -> dict[str, str]:
    """Paths of the "up" and "down" arrows of the given color."""
    folder = _cache_folder("spin-arrows")
    return {name: _write_image(folder / f"{name}-{color.name().lstrip('#')}.png",
                               lambda is_up=is_up: _draw_image(ARROW_SIZE, _paint_arrow(is_up, color)))
            for name, is_up in (("up", True), ("down", False))}


def write_indicator_marks(color: QColor) -> dict[str, str]:
    """Paths of the checkbox tick ("check") and the radio button dot ("dot"), of the given color."""
    folder = _cache_folder("indicator-marks")
    painters = {"check": _paint_check(color), "dot": _paint_dot(color)}
    return {name: _write_image(folder / f"{name}-{color.name().lstrip('#')}.png",
                               lambda paint=paint: _draw_image(INDICATOR_MARK_SIZE, paint))
            for name, paint in painters.items()}
