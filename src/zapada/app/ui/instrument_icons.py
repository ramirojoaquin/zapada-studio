"""Íconos propios de instrumentos: un SVG por instrumento de assets/instruments, con el de familia de respaldo.

Los SVG dibujan con currentColor; acá se cambia por el color que pida el llamador (por defecto el texto del tema)
y se arma un QIcon con varios tamaños para que se lea igual en 16 y en 48 píxeles.
"""
from __future__ import annotations

from functools import cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from zapada.app.ui import theme

INSTRUMENT_ICON_DIR = Path(__file__).resolve().parents[4] / "assets" / "instruments"
FAMILY_ICON_DIR = INSTRUMENT_ICON_DIR / "families"
ICON_SIZES = (16, 24, 32, 48)


def instrument_icon_path(instrument_id: str, family_id: str) -> Path:
    """Ruta del SVG del instrumento; si no tiene dibujo propio, la de su familia."""
    own_path = INSTRUMENT_ICON_DIR / f"{instrument_id}.svg"
    if own_path.is_file():
        return own_path
    return FAMILY_ICON_DIR / f"{family_id}.svg"


@cache
def _read_svg_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def instrument_icon(instrument_id: str, family_id: str, color: QColor | None = None) -> QIcon:
    """Ícono del instrumento en el color dado (opaco), con el de la familia como respaldo."""
    svg_text = _read_svg_text(instrument_icon_path(instrument_id, family_id))
    svg_bytes = svg_text.replace("currentColor", (color or theme.TEXT).name()).encode("utf-8")
    renderer = QSvgRenderer(QByteArray(svg_bytes))
    icon = QIcon()
    for size in ICON_SIZES:
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter, QRectF(0, 0, size, size))
        painter.end()
        icon.addPixmap(pixmap)
    return icon
