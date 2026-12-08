"""Cómo se ve el karaoke (LYR-07): líneas antes y después de la actual, tamaños y colores, con sus valores de fábrica y
sus límites. Se guarda en los ajustes de la app (`AppSettings.karaoke_style`, claves `karaoke/...`)."""
from __future__ import annotations

from dataclasses import dataclass, fields, replace

from PySide6.QtGui import QColor

# Valores de fábrica y límites del prototipo (lyrics/karaoke.html).
DEFAULT_LINES_BEFORE = 1
DEFAULT_LINES_AFTER = 2
DEFAULT_CURRENT_SIZE = 28
DEFAULT_OTHER_SIZE = 18
LIMITS = {
    "lines_before": (0, 3),
    "lines_after": (0, 4),
    "current_size": (12, 72),
    "other_size": (10, 48),
}
COLOR_FIELDS = ("fill_color", "unsung_color", "past_color", "upcoming_color", "background_color")


@dataclass(frozen=True)
class KaraokeStyle:
    lines_before: int = DEFAULT_LINES_BEFORE
    lines_after: int = DEFAULT_LINES_AFTER
    current_size: int = DEFAULT_CURRENT_SIZE
    other_size: int = DEFAULT_OTHER_SIZE
    fill_color: str = "#ffd166"
    unsung_color: str = "#ffffff"
    past_color: str = "#5a6173"
    upcoming_color: str = "#aab2c5"
    background_color: str = "#12141a"

    def color(self, name: str) -> QColor:
        return QColor(getattr(self, name))


def is_color_text(value: str) -> bool:
    return isinstance(value, str) and value.startswith("#") and len(value) == 7 and QColor.isValidColorName(value)


def clamp_style_value(name: str, value: int) -> int:
    low, high = LIMITS[name]
    return max(low, min(high, int(value)))


def style_with(style: KaraokeStyle, name: str, value) -> KaraokeStyle:
    """El estilo con un valor cambiado: los números se llevan a su rango y un color inválido no cambia nada."""
    if name in LIMITS:
        return replace(style, **{name: clamp_style_value(name, value)})
    if name in COLOR_FIELDS:
        return replace(style, **{name: value.lower()}) if is_color_text(value) else style
    raise KeyError(name)


def style_field_names() -> tuple[str, ...]:
    return tuple(field.name for field in fields(KaraokeStyle))
