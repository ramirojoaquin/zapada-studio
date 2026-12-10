"""Íconos: Phosphor vía QtAwesome con los colores de estado del tema, más unos pocos dibujados a mano
(teclado, cascada de notas, barra lateral, piano roll) que Phosphor 1.3 no trae."""
from __future__ import annotations

import math
from collections.abc import Callable

import qtawesome
from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QIconEngine, QPainter, QPen, QPixmap, QPolygonF

from zapada.app.ui import theme


def _state_color(mode: QIcon.Mode, state: QIcon.State, color: QColor, active: QColor, checked: QColor) -> QColor:
    if mode == QIcon.Mode.Disabled:
        return theme.TEXT_DISABLED
    if state == QIcon.State.On:
        return checked
    return active if mode in (QIcon.Mode.Active, QIcon.Mode.Selected) else color


def _paint_keyboard(painter: QPainter, rect: QRectF, color: QColor) -> None:
    pen = QPen(color, max(1.4, rect.width() / 14))
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    body = rect.adjusted(rect.width() * 0.08, rect.height() * 0.2, -rect.width() * 0.08, -rect.height() * 0.2)
    painter.drawRoundedRect(body, 1.5, 1.5)
    step = body.width() / 5
    for index in range(1, 5):
        x = body.left() + index * step
        painter.drawLine(QPointF(x, body.top() + body.height() * 0.55), QPointF(x, body.bottom()))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    for index in (1, 2, 4):
        x = body.left() + index * step
        painter.drawRect(QRectF(x - step * 0.28, body.top(), step * 0.56, body.height() * 0.55))


def _paint_falling(painter: QPainter, rect: QRectF, color: QColor) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    width = rect.width()
    bars = ((0.16, 0.12, 0.42), (0.42, 0.30, 0.34), (0.68, 0.08, 0.30))
    for left, top, height in bars:
        painter.drawRoundedRect(QRectF(rect.left() + width * left, rect.top() + width * top, width * 0.17,
                                       width * height), 1.5, 1.5)
    painter.setPen(QPen(color, max(1.4, width / 14)))
    painter.drawLine(QPointF(rect.left() + width * 0.1, rect.top() + width * 0.84),
                     QPointF(rect.right() - width * 0.1, rect.top() + width * 0.84))


def _paint_roll(painter: QPainter, rect: QRectF, color: QColor) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    width = rect.width()
    bars = ((0.1, 0.22, 0.36), (0.36, 0.44, 0.44), (0.54, 0.66, 0.36), (0.2, 0.66, 0.24))
    for left, top, length in bars:
        painter.drawRoundedRect(QRectF(rect.left() + width * left, rect.top() + width * top, width * length,
                                       width * 0.13), 1.5, 1.5)


def _paint_sidebar(painter: QPainter, rect: QRectF, color: QColor) -> None:
    pen = QPen(color, max(1.4, rect.width() / 14))
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    body = rect.adjusted(rect.width() * 0.1, rect.height() * 0.16, -rect.width() * 0.1, -rect.height() * 0.16)
    painter.drawRoundedRect(body, 2, 2)
    x = body.right() - body.width() * 0.36
    painter.drawLine(QPointF(x, body.top()), QPointF(x, body.bottom()))


def _paint_metronome(painter: QPainter, rect: QRectF, color: QColor) -> None:
    pen = QPen(color, max(1.4, rect.width() / 14))
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    width, height = rect.width(), rect.height()
    left, top = rect.left(), rect.top()
    body = QPolygonF([QPointF(left + width * 0.34, top + height * 0.1),
                      QPointF(left + width * 0.66, top + height * 0.1),
                      QPointF(left + width * 0.88, top + height * 0.9),
                      QPointF(left + width * 0.12, top + height * 0.9)])
    painter.drawPolygon(body)
    painter.drawLine(QPointF(left + width * 0.5, top + height * 0.74), QPointF(left + width * 0.7, top + height * 0.22))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawEllipse(QPointF(left + width * 0.62, top + height * 0.42), width * 0.07, width * 0.07)


def _paint_tuner(painter: QPainter, rect: QRectF, color: QColor) -> None:
    """Medidor de aguja: un arco con tres marcas (bemol, justa, sostenido) y la aguja casi en el centro."""
    pen = QPen(color, max(1.4, rect.width() / 12))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    width, height = rect.width(), rect.height()
    pivot = QPointF(rect.left() + width * 0.5, rect.top() + height * 0.86)
    radius = width * 0.42
    painter.drawArc(QRectF(pivot.x() - radius, pivot.y() - radius, radius * 2, radius * 2), 20 * 16, 140 * 16)
    for degrees in (150.0, 90.0, 30.0):
        direction = QPointF(math.cos(math.radians(degrees)), -math.sin(math.radians(degrees)))
        painter.drawLine(pivot + direction * (radius * 0.62), pivot + direction * (radius * 0.82))
    needle = QPointF(math.cos(math.radians(72.0)), -math.sin(math.radians(72.0)))
    painter.drawLine(pivot, pivot + needle * (radius * 0.95))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawEllipse(pivot, width * 0.08, width * 0.08)


PAINTERS: dict[str, Callable[[QPainter, QRectF, QColor], None]] = {
    "painted.keyboard": _paint_keyboard,
    "painted.falling": _paint_falling,
    "painted.roll": _paint_roll,
    "painted.sidebar": _paint_sidebar,
    "painted.metronome": _paint_metronome,
    "painted.tuner": _paint_tuner,
}


class PaintedIconEngine(QIconEngine):
    def __init__(self, painter_function: Callable, color: QColor, active: QColor, checked: QColor) -> None:
        super().__init__()
        self._painter_function = painter_function
        self._colors = (color, active, checked)

    def paint(self, painter: QPainter, rect: QRect, mode: QIcon.Mode, state: QIcon.State) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._painter_function(painter, QRectF(rect), _state_color(mode, state, *self._colors))
        painter.restore()

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        pixmap = QPixmap(size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        self.paint(painter, QRect(0, 0, size.width(), size.height()), mode, state)
        painter.end()
        return pixmap

    def clone(self) -> PaintedIconEngine:
        return PaintedIconEngine(self._painter_function, *self._colors)


def icon(name: str, color: QColor | None = None, active: QColor | None = None, checked: QColor | None = None) -> QIcon:
    """Ícono con colores por estado: apagado tenue, hover claro, activo (checked) en acento."""
    color = color or theme.TEXT_MUTED
    active = active or theme.TEXT
    checked = checked or theme.ACCENT_TEXT
    if not name:
        return QIcon()
    if name in PAINTERS:
        return QIcon(PaintedIconEngine(PAINTERS[name], color, active, checked))
    return qtawesome.icon(
        name, color=color, color_active=active, color_selected=active, color_on=checked, color_on_active=checked,
        color_off=color, color_off_active=active, color_disabled=theme.TEXT_DISABLED,
        color_on_disabled=theme.TEXT_DISABLED,
    )


def solid_icon(name: str, color: QColor) -> QIcon:
    return icon(name, color, color, color)
