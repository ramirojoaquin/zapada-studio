"""El dibujo de la batería (VIS-16) junto a los carriles: bombo, caja, toms, hi-hat, ride y crash vistos de frente
desde el baterista, pintados con QPainter (vectorial, sin imágenes). Cada pieza se enciende en el instante de su golpe
con un brillo que sale de la velocidad y se apaga con una caída corta.

- `kit_state` dice qué tan encendida está cada pieza en un tiempo dado (lógica pura, sin pintar) y si el hi-hat suena
  abierto.
- `kit_shapes` pone las piezas en un lienzo virtual de `KIT_WIDTH` x `KIT_HEIGHT`; hay tantos toms como los que
  detectó la obra, numerados como en los carriles (1 es el más agudo).
- `paint_kit` dibuja el kit en un `QPainter` con ese estado. La escena lo pinta en una imagen que solo rehace
  cuando cambia su `kit_key` (encendidos cuantizados, piezas ocultas, color o tamaño).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QRadialGradient

from zapada.app.ui import theme

KIT_WIDTH = 100.0
KIT_HEIGHT = 80.0
# Cuánto dura encendida cada pieza desde su golpe: los platillos un poco más y el hi-hat abierto más que cerrado.
DECAY_SECONDS = {"kick": 0.18, "snare": 0.18, "toms": 0.22, "hihat": 0.15, "ride": 0.30, "crash": 0.45}
HIHAT_OPEN_DECAY_SECONDS = 0.40
MAX_DECAY_SECONDS = max(max(DECAY_SECONDS.values()), HIHAT_OPEN_DECAY_SECONDS)
MAX_VELOCITY = 127
# El brillo de un golpe a su máxima velocidad es 1; el más suave todavía se nota.
MIN_BRIGHTNESS = 0.25
# Los encendidos se cuantizan para saber cuándo hay que repintar el dibujo.
LIGHT_STEPS = 8
HIDDEN_OPACITY = 0.3
SHELL_COLOR = theme.DRUM_SHELL
HEAD_COLOR = theme.DRUM_HEAD
CYMBAL_COLOR = theme.DRUM_CYMBAL
OUTLINE_COLOR = theme.TEXT_FAINT
STAND_COLOR = theme.DRUM_STAND
HIHAT_GAP_CLOSED = 1.2
HIHAT_GAP_OPEN = 5.0
KICK_RADIUS = 17.0


def tom_piece(number: int) -> str:
    return f"tom{number}"


@dataclass(frozen=True)
class KitState:
    """Qué tan encendida está cada pieza (de 0 a 1, por id de pieza: `kick`, `snare`, `tom1`, `hihat`, `ride`,
    `crash`) y si el hi-hat suena abierto."""

    levels: dict[str, float]
    is_hihat_open: bool = False

    def level(self, piece: str) -> float:
        return self.levels.get(piece, 0.0)


def velocity_share(velocities: np.ndarray) -> np.ndarray:
    """The intensity of each hit from 0 to 1; an unknown velocity (0) counts as a medium hit. Each viewer has its own
    value for an unknown velocity on purpose: here a medium hit, so a video source neither shouts nor vanishes."""
    values = np.asarray(velocities, dtype=np.float64)
    values = np.where(values <= 0, MAX_VELOCITY / 2, values)
    return np.clip(values / MAX_VELOCITY, 0.0, 1.0)


def decay_seconds(lane: str, is_open: bool) -> float:
    return HIHAT_OPEN_DECAY_SECONDS if lane == "hihat" and is_open else DECAY_SECONDS[lane]


def kit_state(starts: np.ndarray, velocities: np.ndarray, lanes: np.ndarray, tom_numbers: np.ndarray,
              is_open: np.ndarray, now: float, lane_names: tuple[str, ...]) -> KitState:
    """Los encendidos en `now`: cada golpe ya sonado aporta su brillo (de la velocidad) por lo que le queda de caída
    lineal; de varios golpes de una pieza gana el más encendido. Los golpes del futuro no cuentan."""
    first = int(np.searchsorted(starts, now - MAX_DECAY_SECONDS, side="left"))
    last = int(np.searchsorted(starts, now, side="right"))
    levels: dict[str, float] = {}
    is_hihat_open = False
    shares = velocity_share(velocities[first:last])
    for position in range(first, last):
        lane = lane_names[int(lanes[position])]
        is_open_hit = bool(is_open[position])
        remaining = 1.0 - (now - float(starts[position])) / decay_seconds(lane, is_open_hit)
        if remaining <= 0.0:
            continue
        level = (MIN_BRIGHTNESS + (1.0 - MIN_BRIGHTNESS) * float(shares[position - first])) * remaining
        piece = tom_piece(int(tom_numbers[position])) if lane == "toms" else lane
        if level > levels.get(piece, 0.0):
            levels[piece] = level
        if lane == "hihat":
            is_hihat_open = is_open_hit
    return KitState(levels, is_hihat_open)


@dataclass(frozen=True)
class KitShape:
    """Una pieza del dibujo en el lienzo virtual: su id, su carril, su tipo (`drum`, `kick` o `cymbal`), el centro,
    los semiejes de su cabeza, el giro en grados y el alto de su casco."""

    piece: str
    lane: str
    kind: str
    x: float
    y: float
    rx: float
    ry: float
    rotation: float = 0.0
    shell: float = 0.0


def kit_shapes(tom_count: int) -> list[KitShape]:
    """Las piezas de atrás hacia adelante (el orden en que se pintan). Con 3 toms o más el último es el de piso, a
    la derecha; los demás forman una fila sobre el bombo y se achican cuantos más son."""
    shapes = [
        KitShape("crash", "crash", "cymbal", 28.0, 12.0, 14.0, 3.4, -9.0),
        KitShape("ride", "ride", "cymbal", 80.0, 20.0, 15.0, 3.6, 8.0),
        KitShape("hihat", "hihat", "cymbal", 12.0, 38.0, 10.5, 2.6),
    ]
    floor_count = 1 if tom_count >= 3 else 0
    rack_count = tom_count - floor_count
    if rack_count:
        radius = min(10.0, 34.0 / rack_count)
        spacing = min(2.2 * radius, 36.0 / (rack_count - 1)) if rack_count > 1 else 0.0
        left = 52.0 - spacing * (rack_count - 1) / 2
        shapes.extend(KitShape(tom_piece(index + 1), "toms", "drum", left + index * spacing, 38.0, radius,
                               radius * 0.4, shell=radius * 0.6) for index in range(rack_count))
    shapes.append(KitShape("kick", "kick", "kick", 52.0, 60.0, KICK_RADIUS, KICK_RADIUS))
    shapes.append(KitShape("snare", "snare", "drum", 27.0, 55.0, 11.0, 4.4, shell=6.0))
    if floor_count:
        shapes.append(KitShape(tom_piece(tom_count), "toms", "drum", 77.0, 56.0, 11.5, 4.6, shell=10.0))
    return shapes


def light_levels(state: KitState, tom_count: int) -> tuple[int, ...]:
    """Los encendidos de todas las piezas cuantizados en `LIGHT_STEPS`, en el orden de `kit_shapes`."""
    return tuple(round(min(1.0, state.level(shape.piece)) * LIGHT_STEPS) for shape in kit_shapes(tom_count))


def kit_key(state: KitState, tom_count: int, hidden_lanes: frozenset[str], color: QColor, width: float,
            height: float, ratio: float) -> tuple:
    """Lo que cambia el dibujo: si es igual al del cuadro anterior no hace falta pintarlo de nuevo."""
    return (round(width * ratio), round(height * ratio), ratio, light_levels(state, tom_count),
            state.is_hihat_open, tuple(sorted(hidden_lanes)), tom_count, color.rgba(), theme.revision())


def _blend(base: QColor, lit: QColor, amount: float) -> QColor:
    return QColor(round(base.red() + (lit.red() - base.red()) * amount),
                  round(base.green() + (lit.green() - base.green()) * amount),
                  round(base.blue() + (lit.blue() - base.blue()) * amount))


def _glow(painter: QPainter, shape: KitShape, color: QColor, amount: float) -> None:
    """El halo de una pieza encendida: un degradado radial más grande que la pieza."""
    reach = max(shape.rx, shape.ry * 2.2) * 1.5
    gradient = QRadialGradient(QPointF(shape.x, shape.y), reach)
    glow = QColor(color)
    glow.setAlphaF(0.55 * amount)
    gradient.setColorAt(0.0, glow)
    glow.setAlphaF(0.0)
    gradient.setColorAt(1.0, glow)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(gradient))
    painter.drawEllipse(QPointF(shape.x, shape.y), reach, reach * 0.8)


def _draw_ellipse(painter: QPainter, x: float, y: float, rx: float, ry: float, fill: QColor, outline: QColor,
                  width: float = 0.5) -> None:
    painter.setPen(QPen(outline, width))
    painter.setBrush(fill)
    painter.drawEllipse(QPointF(x, y), rx, ry)


def _paint_drum(painter: QPainter, shape: KitShape, amount: float, color: QColor) -> None:
    """Un tambor visto desde arriba y de frente: el casco debajo y la parche como elipse."""
    painter.setPen(QPen(OUTLINE_COLOR, 0.5))
    painter.setBrush(SHELL_COLOR)
    painter.drawRect(QRectF(shape.x - shape.rx, shape.y, shape.rx * 2, shape.shell))
    _draw_ellipse(painter, shape.x, shape.y + shape.shell, shape.rx, shape.ry, SHELL_COLOR, OUTLINE_COLOR)
    _draw_ellipse(painter, shape.x, shape.y, shape.rx, shape.ry, _blend(HEAD_COLOR, color, amount), OUTLINE_COLOR)


def _paint_kick(painter: QPainter, shape: KitShape, amount: float, color: QColor) -> None:
    """El bombo de frente: el aro y la parche."""
    _draw_ellipse(painter, shape.x, shape.y, shape.rx, shape.ry, SHELL_COLOR, OUTLINE_COLOR, 1.0)
    _draw_ellipse(painter, shape.x, shape.y, shape.rx * 0.82, shape.ry * 0.82, _blend(HEAD_COLOR, color, amount),
                  OUTLINE_COLOR)
    _draw_ellipse(painter, shape.x, shape.y + shape.ry * 0.2, shape.rx * 0.22, shape.ry * 0.22,
                  _blend(SHELL_COLOR, color, amount * 0.6), OUTLINE_COLOR, 0.4)


def _paint_cymbal(painter: QPainter, shape: KitShape, amount: float, color: QColor, hihat_gap: float) -> None:
    """Un platillo plano visto de frente, con su pie. El hi-hat son 2 platillos con un hueco que se abre."""
    painter.save()
    painter.translate(shape.x, shape.y)
    painter.rotate(shape.rotation)
    painter.translate(-shape.x, -shape.y)
    painter.setPen(QPen(STAND_COLOR, 0.8))
    painter.drawLine(QPointF(shape.x, shape.y), QPointF(shape.x, KIT_HEIGHT - 4.0))
    lit = _blend(CYMBAL_COLOR, color, amount)
    if shape.lane == "hihat":
        _draw_ellipse(painter, shape.x, shape.y + 2.0 + shape.ry, shape.rx, shape.ry, CYMBAL_COLOR, OUTLINE_COLOR)
        _draw_ellipse(painter, shape.x, shape.y - hihat_gap + 2.0, shape.rx, shape.ry, lit, OUTLINE_COLOR)
    else:
        _draw_ellipse(painter, shape.x, shape.y, shape.rx, shape.ry, lit, OUTLINE_COLOR)
        _draw_ellipse(painter, shape.x, shape.y, shape.rx * 0.18, shape.ry * 0.3, STAND_COLOR, OUTLINE_COLOR, 0.3)
    painter.restore()


def paint_kit(painter: QPainter, width: float, height: float, state: KitState, tom_count: int,
              hidden_lanes: frozenset[str], color: QColor) -> None:
    """Dibuja el kit centrado en `width` x `height` (la proporción del lienzo virtual no cambia). Una pieza
    oculta se ve apagada y atenuada: nunca se enciende."""
    scale = min(width / KIT_WIDTH, height / KIT_HEIGHT)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate((width - KIT_WIDTH * scale) / 2, (height - KIT_HEIGHT * scale) / 2)
    painter.scale(scale, scale)
    number_font = QFont()
    number_font.setPixelSize(5)
    number_font.setBold(True)
    for shape in kit_shapes(tom_count):
        is_hidden = shape.lane in hidden_lanes
        amount = 0.0 if is_hidden else min(1.0, state.level(shape.piece))
        painter.save()
        painter.setOpacity(HIDDEN_OPACITY if is_hidden else 1.0)
        if amount > 0.0:
            _glow(painter, shape, color, amount)
        if shape.kind == "cymbal":
            gap = HIHAT_GAP_OPEN if state.is_hihat_open and amount > 0.0 else HIHAT_GAP_CLOSED
            _paint_cymbal(painter, shape, amount, color, gap)
        elif shape.kind == "kick":
            _paint_kick(painter, shape, amount, color)
        else:
            _paint_drum(painter, shape, amount, color)
        if shape.lane == "toms":
            painter.setFont(number_font)
            painter.setPen(theme.TEXT)
            painter.drawText(QRectF(shape.x - shape.rx, shape.y - shape.ry, shape.rx * 2, shape.ry * 2),
                             Qt.AlignmentFlag.AlignCenter, shape.piece[3:])
        painter.restore()
    painter.restore()
