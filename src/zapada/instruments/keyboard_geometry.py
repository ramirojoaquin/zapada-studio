"""Geometry of the 88 keys for the drawn keyboard and the note waterfall (pure logic, no Qt).

All layouts are an affine transformation of a unit layout (white key of width 1, left edge of A0 at 0):
`x = origin + unit_x * scale`. The two modes only change origin and scale:

- full: the 88 keys fill the widget's width.
- manual: two references in normalized video coordinates (0 to 1 of the width), for example the left edge of A0 and
  the right edge of C8, or those of two chosen keys.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

LOWEST_PITCH = 21
HIGHEST_PITCH = 108
KEY_COUNT = HIGHEST_PITCH - LOWEST_PITCH + 1
BLACK_KEY_REMAINDERS = frozenset({1, 3, 6, 8, 10})
BLACK_KEY_WIDTH_RATIO = 0.6
WHITE_KEY_COUNT = 52
# Position of the black key's center relative to the boundary between its two white keys, in white key widths.
BLACK_OFFSET_FRACTIONS = {1: -0.083, 3: 0.096, 6: -0.141, 8: -0.006, 10: 0.134}

KEYBOARD_MODES: tuple[str, ...] = ("full", "manual")


def is_black_key(pitch: int) -> bool:
    return pitch % 12 in BLACK_KEY_REMAINDERS


class GeometryError(ValueError):
    """Invalid alignment."""


@dataclass(frozen=True)
class KeyRect:
    """Key in widget pixels; `width` 0 if the key falls outside the visible area."""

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
    """(x, width) of each key with the white key of width 1 and the left edge of A0 at 0."""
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


def unit_left_edge(pitch: int) -> float:
    _check_pitch(pitch)
    return UNIT_LAYOUT[pitch - LOWEST_PITCH][0]


def unit_right_edge(pitch: int) -> float:
    _check_pitch(pitch)
    x, width = UNIT_LAYOUT[pitch - LOWEST_PITCH]
    return x + width


@dataclass(frozen=True)
class VideoRect:
    """Widget rectangle where the video is shown."""

    x: float
    y: float
    width: float
    height: float


def fit_video_rect(widget_width: float, widget_height: float, frame_width: float, frame_height: float) -> VideoRect:
    """Where the video sits inside the widget keeping its aspect ratio (bands above and below or at the sides)."""
    if min(widget_width, widget_height, frame_width, frame_height) <= 0:
        return VideoRect(0.0, 0.0, max(widget_width, 0.0), max(widget_height, 0.0))
    scale = min(widget_width / frame_width, widget_height / frame_height)
    width, height = frame_width * scale, frame_height * scale
    return VideoRect((widget_width - width) / 2, (widget_height - height) / 2, width, height)


@dataclass(frozen=True)
class ManualAlignment:
    """Two references in normalized video coordinates (0 to 1 of the width).

    `left_x` is the left edge of key `left_pitch` and `right_x` the right edge of `right_pitch`; by default A0 and C8,
    that is, the whole keyboard.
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
    def from_dict(cls, document: dict) -> ManualAlignment:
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
        """(origin, scale) in normalized video units."""
        unit_left = unit_left_edge(self.left_pitch)
        scale = (self.right_x - self.left_x) / (unit_right_edge(self.right_pitch) - unit_left)
        return self.left_x - unit_left * scale, scale

    def with_left(self, left_x: float) -> ManualAlignment:
        return ManualAlignment(left_x, self.right_x, self.left_pitch, self.right_pitch)

    def with_right(self, right_x: float) -> ManualAlignment:
        return ManualAlignment(self.left_x, right_x, self.left_pitch, self.right_pitch)


class KeyGeometry:
    """x, width and color of keys 21 to 108 for a widget of `width` pixels, clipped to [0, width]."""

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
        """What defines where each key sits: two geometries with the same layout draw the same."""
        return (self.width, self.origin, self.scale)

    def _clip(self, x: float, width: float, is_black: bool) -> KeyRect:
        left, right = max(x, 0.0), min(x + width, self.width)
        if right <= left:
            return KeyRect(min(max(x, 0.0), self.width), 0.0, is_black)
        return KeyRect(left, right - left, is_black)

    @classmethod
    def full(cls, width: float) -> KeyGeometry:
        return cls(width, 0.0, width / WHITE_KEY_COUNT, "full")

    @classmethod
    def manual(cls, width: float, alignment: ManualAlignment, video_rect: VideoRect) -> KeyGeometry:
        origin, scale = alignment.unit_origin()
        return cls(width, video_rect.x + origin * video_rect.width, scale * video_rect.width, "manual")

    def key(self, pitch: int) -> KeyRect:
        _check_pitch(pitch)
        return self._rects[pitch - LOWEST_PITCH]

    def is_visible(self, pitch: int) -> bool:
        return self.key(pitch).width > 0

    def keys(self) -> tuple[KeyRect, ...]:
        """The 88 keys sorted by pitch (index 0 is A0)."""
        return self._rects

    def edge_position(self, pitch: int, side: Literal["left", "right"]) -> float:
        """Unclipped position of a key's edge; useful for placing the alignment handles."""
        _check_pitch(pitch)
        unit = unit_left_edge(pitch) if side == "left" else unit_right_edge(pitch)
        return self.origin + unit * self.scale

    def pitch_at(self, x: float, in_black_zone: bool = True) -> int | None:
        """Pitch of the key under `x`; black keys take priority only in their zone (upper part of the key)."""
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


def build_geometry(mode: str, width: float, manual: ManualAlignment | None,
                   video_rect: VideoRect | None = None) -> KeyGeometry:
    """Geometry for the requested mode; without manual references it falls back to the full keyboard.

    Only the x and width of `video_rect` matter; without it the video is assumed to fill the whole width.
    """
    if mode not in KEYBOARD_MODES:
        raise GeometryError(f"Modo de teclado desconocido: {mode}")
    rect = video_rect or VideoRect(0.0, 0.0, width, 0.0)
    if mode == "manual" and manual is not None:
        return KeyGeometry.manual(width, manual, rect)
    return KeyGeometry.full(width)
