"""Flechas de los botones de los spin boxes: Qt las pide como archivos de imagen en la hoja de estilos, así que
se dibujan una vez con los colores del tema y se guardan en la carpeta de caché de la app."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QSize, QStandardPaths, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPolygonF

ARROW_SIZE = 10
ARROW_SCALE = 2


def _draw_arrow(is_up: bool, color: QColor) -> QImage:
    size = ARROW_SIZE * ARROW_SCALE
    image = QImage(QSize(size, size), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    top, bottom = size * 0.34, size * 0.66
    left, middle, right = size * 0.2, size * 0.5, size * 0.8
    if is_up:
        points = [QPointF(left, bottom), QPointF(middle, top), QPointF(right, bottom)]
    else:
        points = [QPointF(left, top), QPointF(middle, bottom), QPointF(right, top)]
    painter.drawPolygon(QPolygonF(points))
    painter.end()
    return image


def write_spin_arrows(color: QColor) -> dict[str, str]:
    """Rutas (con barras normales, listas para url()) de las flechas "up" y "down" del color dado."""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
    folder = Path(base or Path.home() / ".cache" / "piano-lab") / "spin-arrows"
    folder.mkdir(parents=True, exist_ok=True)
    paths: dict[str, str] = {}
    for name, is_up in (("up", True), ("down", False)):
        path = folder / f"{name}-{color.name().lstrip('#')}.png"
        if not path.is_file() and not _draw_arrow(is_up, color).save(str(path)):
            raise OSError(f"No se pudo guardar la flecha del spin box en {path}")
        paths[name] = path.as_posix()
    return paths
