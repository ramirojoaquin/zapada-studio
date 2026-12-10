"""Visor de karaoke (LYR-06, LYR-07): la letra de la obra en varias líneas, con la actual en el centro.

- La línea actual es la última que ya empezó (`lyrics_timeline.current_line_index`); antes van `lines_before` líneas
  ya cantadas, más tenues, y después `lines_after` próximas.
- La sílaba se pinta de izquierda a derecha mientras se canta, hasta su fin en `lyrics.json` (la sílaba siguiente,
  como mucho 1,5 s).
- El desplazamiento es suave y sale solo del tiempo: al empezar una línea, el texto sube una línea en
  `SCROLL_SECONDS` con una curva que frena al final, y el tamaño pasa del de las otras al de la actual en ese
  mismo lapso. Dos cuadros con el mismo tiempo son iguales (el motor de visores lo exporta igual que se ve).
- Una línea que no entra a lo ancho se achica hasta entrar.

El texto se rasteriza una vez por sílaba y color en un atlas del tamaño mayor (`TextAtlas`) y se dibuja escalado; el
relleno de la sílaba que se canta es la misma imagen del color de relleno recortada. Es una escena de la GPU (PERF-06).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PySide6.QtGui import QColor, QFont, QFontMetricsF
from PySide6.QtWidgets import QSizePolicy, QWidget

from zapada.app.ui.gpu import ATLAS_PADDING, QuadBatch, RhiCanvas, TextAtlas
from zapada.app.viewers.viewer_engine import OffscreenSurface
from zapada.app.viewers.voice.karaoke_style import KaraokeStyle
from zapada.app.viewers.voice.lyrics_timeline import LyricLine, current_line_index, syllable_fill
from zapada.audio.playback_clock import PlaybackClock

SCROLL_SECONDS = 0.5
LINE_SPACING = 1.7
SIDE_MARGIN = 32


@dataclass(frozen=True)
class TextPiece:
    """Una sílaba por dibujar: texto, color, x y línea base del texto sin escalar, escala, opacidad y la parte que
    se pinta (`share`, 1 es entera)."""

    text: str
    color: QColor
    x: float
    baseline: float
    scale: float
    opacity: float
    share: float


def ease_out(progress: float) -> float:
    """Curva que arranca rápido y frena al final (cúbica)."""
    progress = min(max(progress, 0.0), 1.0)
    return 1.0 - (1.0 - progress) ** 3


def scroll_position(lines: list[LyricLine], seconds: float) -> tuple[int, float]:
    """La línea actual y la posición del desplazamiento en líneas: la línea `position` queda en el centro. Al empezar
    una línea, la posición va de la anterior a la nueva en SCROLL_SECONDS."""
    current = current_line_index(lines, seconds)
    if current < 0:
        return current, -1.0
    progress = ease_out((seconds - lines[current].start) / SCROLL_SECONDS)
    return current, current - 1 + progress


def line_opacity(offset: float, lines_before: int, lines_after: int) -> float:
    """Opacidad de una línea a `offset` líneas del centro: llena dentro de lo que se muestra y se desvanece en la
    línea que entra o sale."""
    if offset < 0:
        return min(max(lines_before + 1 + offset, 0.0), 1.0)
    return min(max(lines_after + 1 - offset, 0.0), 1.0)


class KaraokeScene:
    """La letra que pasa por el centro. No es un widget: usa width(), height(), devicePixelRatioF() y update()."""

    def _init_karaoke(self, clock: PlaybackClock) -> None:
        self.clock = clock
        self.lines: list[LyricLine] = []
        self.style = KaraokeStyle()
        self._atlas: TextAtlas | None = None
        self._metrics: QFontMetricsF | None = None
        self._build_atlas()

    def _build_atlas(self) -> None:
        font = QFont()
        font.setPixelSize(max(self.style.current_size, self.style.other_size))
        font.setBold(True)
        self._atlas = TextAtlas(font, f"karaoke.text.{font.pixelSize()}")
        self._metrics = QFontMetricsF(font)

    @property
    def atlas_size(self) -> int:
        return self._atlas.font.pixelSize()

    def set_lines(self, lines: list[LyricLine]) -> None:
        self.lines = list(lines)
        self.update()

    def set_style(self, style: KaraokeStyle) -> None:
        is_new_size = max(style.current_size, style.other_size) != self.atlas_size
        self.style = style
        if is_new_size:
            self._build_atlas()
        self.update()

    def clear_color(self) -> QColor:
        return self.style.color("background_color")

    def line_pitch(self) -> float:
        return (self.style.current_size + self.style.other_size) / 2 * LINE_SPACING

    def layout_line(self, line: LyricLine, ratio: float) -> tuple[list[float], float]:
        """Dónde empieza cada sílaba (al tamaño del atlas) y el ancho de la línea."""
        space = self._metrics.horizontalAdvance(" ")
        lefts = []
        cursor = 0.0
        for index, syllable in enumerate(line.syllables):
            if syllable.is_word_start and index:
                cursor += space
            lefts.append(cursor)
            cursor += self._atlas.entry(syllable.text, self.style.color("unsung_color"), ratio).logical_width
        return lefts, cursor

    def paint_scene(self, batch: QuadBatch, renderer) -> None:
        """Arma primero las piezas de todas las líneas y después las dibuja: el atlas puede crecer mientras se piden
        las sílabas nuevas, y las coordenadas de la imagen se toman con su tamaño final."""
        ratio = self.devicePixelRatioF()
        pieces = self.visible_pieces(ratio)
        for piece in pieces:
            self._atlas.entry(piece.text, piece.color, ratio)
        for piece in pieces:
            self._add_piece(batch, piece, ratio)
        self._atlas.register(renderer)

    def visible_pieces(self, ratio: float) -> list[TextPiece]:
        """Las sílabas que se ven en este instante, con su lugar, tamaño, opacidad y cuánto de cada una se pinta."""
        if not self.lines:
            return []
        width, height = float(self.width()), float(self.height())
        now = self.clock.now()
        current, position = scroll_position(self.lines, now)
        style = self.style
        first = max(0, int(np.floor(position)) - style.lines_before - 1)
        last = min(len(self.lines) - 1, int(np.ceil(position)) + style.lines_after + 1)
        pitch = self.line_pitch()
        pieces: list[TextPiece] = []
        for index in range(first, last + 1):
            offset = index - position
            opacity = line_opacity(offset, style.lines_before, style.lines_after)
            if opacity <= 0.0:
                continue
            emphasis = max(0.0, 1.0 - abs(offset))
            size = style.other_size + (style.current_size - style.other_size) * emphasis
            center_y = height / 2 + offset * pitch
            pieces += self._line_pieces(self.lines[index], index, current, now, size, center_y, width, opacity, ratio)
        return pieces

    def _line_colors(self, index: int, current: int) -> tuple[QColor, QColor | None]:
        """Color base de la línea y, si es la actual, el de relleno."""
        style = self.style
        if index < current:
            return style.color("past_color"), None
        if index == current:
            return style.color("unsung_color"), style.color("fill_color")
        return style.color("upcoming_color"), None

    def _line_pieces(self, line: LyricLine, index: int, current: int, now: float, size: float, center_y: float,
                     width: float, opacity: float, ratio: float) -> list[TextPiece]:
        lefts, line_width = self.layout_line(line, ratio)
        scale = size / self.atlas_size
        available = max(1.0, width - 2 * SIDE_MARGIN)
        if line_width * scale > available:
            scale = available / line_width
        left = (width - line_width * scale) / 2
        base, fill = self._line_colors(index, current)
        baseline = center_y + (self._metrics.ascent() - self._metrics.descent()) * scale / 2
        pieces = []
        for syllable, syllable_left in zip(line.syllables, lefts, strict=False):
            x = left + syllable_left * scale
            progress = syllable_fill(syllable, now) if fill is not None else 0.0
            if progress < 1.0:
                pieces.append(TextPiece(syllable.text, base, x, baseline, scale, opacity, 1.0))
            if progress > 0.0:
                pieces.append(TextPiece(syllable.text, fill, x, baseline, scale, opacity, progress))
        return pieces

    def _add_piece(self, batch: QuadBatch, piece: TextPiece, ratio: float) -> None:
        """Una sílaba del atlas escalada; `share` recorta su parte izquierda (el relleno de lo ya cantado)."""
        atlas = self._atlas
        entry = atlas.entry(piece.text, piece.color, ratio)
        image = atlas.image()
        padding = ATLAS_PADDING / ratio
        full_width = entry.width / ratio
        shown_width = full_width if piece.share >= 1.0 else padding + entry.logical_width * piece.share
        scale = piece.scale
        top = piece.baseline - (entry.ascent + padding) * scale
        u0 = entry.x / image.width()
        v0 = entry.y / image.height()
        u1 = (entry.x + shown_width * ratio) / image.width()
        v1 = (entry.y + entry.height) / image.height()
        rect = np.array([[piece.x - padding * scale, top, shown_width * scale, entry.height / ratio * scale]])
        batch.add_images(atlas.key, rect, np.array([[u0, v0, u1, v1]]), piece.opacity)


class KaraokeWidget(KaraokeScene, RhiCanvas):
    """El karaoke en su widget QRhi."""

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        RhiCanvas.__init__(self, parent)
        self._init_karaoke(clock)
        self.setMinimumHeight(120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)


class OffscreenKaraoke(KaraokeScene, OffscreenSurface):
    """El karaoke fuera de pantalla (motor de visores)."""

    def __init__(self) -> None:
        self._init_offscreen()
        self._init_karaoke(self.offscreen_clock)
