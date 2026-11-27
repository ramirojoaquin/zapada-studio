"""Geometría de las 88 teclas para el teclado dibujado y la cascada de notas (lógica pura, sin Qt).

Todas las disposiciones son una transformación afín de una disposición unitaria (tecla blanca de ancho 1,
borde izquierdo de La0 en 0): `x = origen + x_unitario * escala`. Los tres modos solo cambian origen y escala:

- full: las 88 teclas llenan el ancho del widget.
- aligned: sale de la calibración del video (`keyboard` en video.notes.json) y del rectángulo donde se muestra
  el video dentro del widget (mpv deja bandas para conservar la proporción).
- manual: dos referencias en coordenadas normalizadas del video (0 a 1 del ancho), por ejemplo el borde izquierdo
  de La0 y el derecho de Do8, o los de dos teclas elegidas.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from piano_lab.app.note_index import HIGHEST_PITCH, LOWEST_PITCH, is_black_key

BLACK_KEY_WIDTH_RATIO = 0.6
WHITE_KEY_COUNT = 52
# Posición del centro de la tecla negra respecto al límite entre sus dos blancas, en anchos de blanca
# (las mismas proporciones que usa video_notes para ubicar las barras).
BLACK_OFFSET_FRACTIONS = {1: -0.083, 3: 0.096, 6: -0.141, 8: -0.006, 10: 0.134}

KeyboardMode = Literal["full", "aligned", "manual"]
KEYBOARD_MODES: tuple[str, ...] = ("full", "aligned", "manual")


class GeometryError(ValueError):
    """Calibración o alineación inválida."""


@dataclass(frozen=True)
class KeyRect:
    """Tecla en píxeles del widget; `width` 0 si la tecla queda fuera del área visible."""

    x: float
    width: float
    is_black: bool

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def center(self) -> float:
        return self.x + self.width / 2


def _build_unit_layout() -> tuple[tuple[float, float], ...]:
    """(x, ancho) de cada tecla con la blanca de ancho 1 y el borde izquierdo de La0 en 0."""
    layout: list[tuple[float, float]] = []
    white_index = 0
    for pitch in range(LOWEST_PITCH, HIGHEST_PITCH + 1):
        if is_black_key(pitch):
            center = white_index + BLACK_OFFSET_FRACTIONS[pitch % 12]
            layout.append((center - BLACK_KEY_WIDTH_RATIO / 2, BLACK_KEY_WIDTH_RATIO))
        else:
            layout.append((float(white_index), 1.0))
            white_index += 1
    return tuple(layout)


UNIT_LAYOUT = _build_unit_layout()


def _check_pitch(pitch: int) -> None:
    if not LOWEST_PITCH <= pitch <= HIGHEST_PITCH:
        raise GeometryError(f"Altura fuera de rango (21 a 108): {pitch}")


def white_key_index(pitch: int) -> int:
    """Cuántas teclas blancas hay antes de la tecla blanca `pitch` (La0 es 0)."""
    _check_pitch(pitch)
    if is_black_key(pitch):
        raise GeometryError(f"La altura {pitch} es una tecla negra")
    return sum(1 for candidate in range(LOWEST_PITCH, pitch) if not is_black_key(candidate))


def unit_left_edge(pitch: int) -> float:
    _check_pitch(pitch)
    return UNIT_LAYOUT[pitch - LOWEST_PITCH][0]


def unit_right_edge(pitch: int) -> float:
    _check_pitch(pitch)
    x, width = UNIT_LAYOUT[pitch - LOWEST_PITCH]
    return x + width


@dataclass(frozen=True)
class KeyboardCalibration:
    """Teclado del video medido por video_notes, en píxeles del video fuente."""

    frame_width: int
    frame_height: int
    line_y: float
    first_white_pitch: int
    first_white_center_x: float
    white_key_step: float

    def __post_init__(self) -> None:
        if self.frame_width <= 0 or self.frame_height <= 0 or self.white_key_step <= 0:
            raise GeometryError("La calibración necesita tamaño de cuadro y paso de tecla positivos")
        white_key_index(self.first_white_pitch)

    @classmethod
    def from_dict(cls, document: dict) -> "KeyboardCalibration":
        try:
            return cls(
                frame_width=int(document["frame_width"]), frame_height=int(document["frame_height"]),
                line_y=float(document["line_y"]), first_white_pitch=int(document["first_white_pitch"]),
                first_white_center_x=float(document["first_white_center_x"]),
                white_key_step=float(document["white_key_step"]),
            )
        except (KeyError, TypeError, ValueError) as error:
            if isinstance(error, GeometryError):
                raise
            raise GeometryError(f"Calibración de teclado inválida: {error}") from error

    def unit_origin(self) -> tuple[float, float]:
        """(origen x, escala) en píxeles del video: borde izquierdo de La0 y ancho de una blanca."""
        index = white_key_index(self.first_white_pitch)
        origin = self.first_white_center_x - (index + 0.5) * self.white_key_step
        return origin, self.white_key_step


@dataclass(frozen=True)
class VideoRect:
    """Rectángulo del widget donde se ve el video."""

    x: float
    y: float
    width: float
    height: float


def fit_video_rect(widget_width: float, widget_height: float, frame_width: float, frame_height: float) -> VideoRect:
    """Dónde queda el video dentro del widget conservando la proporción (bandas arriba y abajo o a los lados)."""
    if min(widget_width, widget_height, frame_width, frame_height) <= 0:
        return VideoRect(0.0, 0.0, max(widget_width, 0.0), max(widget_height, 0.0))
    scale = min(widget_width / frame_width, widget_height / frame_height)
    width, height = frame_width * scale, frame_height * scale
    return VideoRect((widget_width - width) / 2, (widget_height - height) / 2, width, height)


@dataclass(frozen=True)
class ManualAlignment:
    """Dos referencias en coordenadas normalizadas del video (0 a 1 del ancho).

    `left_x` es el borde izquierdo de la tecla `left_pitch` y `right_x` el borde derecho de `right_pitch`;
    por omisión La0 y Do8, o sea el teclado entero.
    """

    left_x: float
    right_x: float
    left_pitch: int = LOWEST_PITCH
    right_pitch: int = HIGHEST_PITCH

    def __post_init__(self) -> None:
        _check_pitch(self.left_pitch)
        _check_pitch(self.right_pitch)
        if unit_right_edge(self.right_pitch) <= unit_left_edge(self.left_pitch):
            raise GeometryError("La referencia derecha debe quedar a la derecha de la izquierda")
        if self.right_x <= self.left_x:
            raise GeometryError("right_x debe ser mayor que left_x")

    @classmethod
    def from_calibration(cls, calibration: KeyboardCalibration) -> "ManualAlignment":
        origin, step = calibration.unit_origin()
        left = origin
        right = origin + WHITE_KEY_COUNT * step
        return cls(left / calibration.frame_width, right / calibration.frame_width)

    @classmethod
    def from_dict(cls, document: dict) -> "ManualAlignment":
        try:
            return cls(
                left_x=float(document["left_x"]), right_x=float(document["right_x"]),
                left_pitch=int(document.get("left_pitch", LOWEST_PITCH)),
                right_pitch=int(document.get("right_pitch", HIGHEST_PITCH)),
            )
        except (KeyError, TypeError, ValueError) as error:
            if isinstance(error, GeometryError):
                raise
            raise GeometryError(f"Alineación manual inválida: {error}") from error

    def to_dict(self) -> dict:
        return {
            "left_x": round(self.left_x, 5), "right_x": round(self.right_x, 5),
            "left_pitch": self.left_pitch, "right_pitch": self.right_pitch,
        }

    def unit_origin(self) -> tuple[float, float]:
        """(origen, escala) en unidades normalizadas del video."""
        unit_left = unit_left_edge(self.left_pitch)
        scale = (self.right_x - self.left_x) / (unit_right_edge(self.right_pitch) - unit_left)
        return self.left_x - unit_left * scale, scale

    def with_left(self, left_x: float) -> "ManualAlignment":
        return ManualAlignment(left_x, self.right_x, self.left_pitch, self.right_pitch)

    def with_right(self, right_x: float) -> "ManualAlignment":
        return ManualAlignment(self.left_x, right_x, self.left_pitch, self.right_pitch)


class KeyGeometry:
    """x, ancho y color de las teclas 21 a 108 para un widget de `width` píxeles, recortadas a [0, width]."""

    def __init__(self, width: float, origin: float, scale: float, mode: str = "full") -> None:
        if width <= 0 or scale <= 0:
            raise GeometryError("El ancho y la escala deben ser positivos")
        self.width = float(width)
        self.origin = origin
        self.scale = scale
        self.mode = mode
        self.white_key_width = scale
        self._rects = tuple(self._clip(origin + x * scale, w * scale, is_black_key(LOWEST_PITCH + offset))
                            for offset, (x, w) in enumerate(UNIT_LAYOUT))

    def layout(self) -> tuple:
        """Lo que define dónde queda cada tecla: dos geometrías con el mismo layout dibujan igual."""
        return (self.width, self.origin, self.scale)

    def _clip(self, x: float, width: float, is_black: bool) -> KeyRect:
        left, right = max(x, 0.0), min(x + width, self.width)
        if right <= left:
            return KeyRect(min(max(x, 0.0), self.width), 0.0, is_black)
        return KeyRect(left, right - left, is_black)

    @classmethod
    def full(cls, width: float) -> "KeyGeometry":
        return cls(width, 0.0, width / WHITE_KEY_COUNT, "full")

    @classmethod
    def aligned(cls, width: float, calibration: KeyboardCalibration, video_rect: VideoRect) -> "KeyGeometry":
        zoom = video_rect.width / calibration.frame_width
        origin, step = calibration.unit_origin()
        return cls(width, video_rect.x + origin * zoom, step * zoom, "aligned")

    @classmethod
    def manual(cls, width: float, alignment: ManualAlignment, video_rect: VideoRect) -> "KeyGeometry":
        origin, scale = alignment.unit_origin()
        return cls(width, video_rect.x + origin * video_rect.width, scale * video_rect.width, "manual")

    def key(self, pitch: int) -> KeyRect:
        _check_pitch(pitch)
        return self._rects[pitch - LOWEST_PITCH]

    def is_visible(self, pitch: int) -> bool:
        return self.key(pitch).width > 0

    def keys(self) -> tuple[KeyRect, ...]:
        """Las 88 teclas ordenadas por altura (índice 0 es La0)."""
        return self._rects

    def edge_position(self, pitch: int, side: Literal["left", "right"]) -> float:
        """Posición sin recortar del borde de una tecla; sirve para ubicar los tiradores de alineación."""
        _check_pitch(pitch)
        unit = unit_left_edge(pitch) if side == "left" else unit_right_edge(pitch)
        return self.origin + unit * self.scale

    def pitch_at(self, x: float, in_black_zone: bool = True) -> int | None:
        """Altura de la tecla bajo `x`; las negras tienen prioridad solo en su zona (parte alta de la tecla)."""
        if in_black_zone:
            for pitch in range(LOWEST_PITCH, HIGHEST_PITCH + 1):
                rect = self._rects[pitch - LOWEST_PITCH]
                if rect.is_black and rect.x <= x < rect.right:
                    return pitch
        for pitch in range(LOWEST_PITCH, HIGHEST_PITCH + 1):
            rect = self._rects[pitch - LOWEST_PITCH]
            if not rect.is_black and rect.x <= x < rect.right:
                return pitch
        return None


def build_geometry(mode: str, width: float, calibration: KeyboardCalibration | None,
                   manual: ManualAlignment | None, video_rect: VideoRect | None = None) -> KeyGeometry:
    """Geometría según el modo pedido; si faltan datos (sin calibración, sin referencias) cae al modo anterior.

    Solo importan el x y el ancho de `video_rect`; sin él se supone que el video ocupa todo el ancho.
    """
    if mode not in KEYBOARD_MODES:
        raise GeometryError(f"Modo de teclado desconocido: {mode}")
    rect = video_rect or VideoRect(0.0, 0.0, width, 0.0)
    if mode == "manual":
        if manual is None and calibration is not None:
            manual = ManualAlignment.from_calibration(calibration)
        if manual is not None:
            return KeyGeometry.manual(width, manual, rect)
        mode = "full"
    if mode == "aligned" and calibration is not None:
        return KeyGeometry.aligned(width, calibration, rect)
    return KeyGeometry.full(width)
