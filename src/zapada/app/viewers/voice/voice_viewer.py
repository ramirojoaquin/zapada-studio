"""Visor de voz (VIS-17): las notas de la voz como barras objetivo sobre una grilla de altura (un renglón por
semitono), la curva de la voz original (`pitch_curve` de `track-<pista>.notes.json`), la letra de la obra con la
sílaba actual marcada sobre su barra y el rango de la ficha.

- **Rango y octava** (VIS-06): la ficha de la parte da el rango (los renglones de afuera van más oscuros). Si la
  parte no entra, se corre entera las octavas que más notas dejan adentro (`fit_voice_octave`; una melodía no se
  corta nota por nota) y la barra lo avisa. La curva se corre igual.
- **Transposición** (TRK-13): notas y curva se corren igual que el audio.
- **Letra**: cada sílaba va en su tiempo, arriba de la barra que suena cuando empieza o, si no cae en ninguna, en la
  franja de abajo. La que se canta ahora va en el color de acento y su barra se enciende.
- **Teclado** (filosofía de visores de instrumento): a la izquierda, un teclado vertical alineado con los renglones
  de la grilla; las teclas de las notas que suenan ahora se encienden con el color de la parte. El do va rotulado en
  su tecla (y todas las naturales si el renglón es alto) y la franja celeste del rango queda a su derecha.
- **Modo** (Rollo, Karaoke o Ambos): lo elige y lo guarda `song_viewers`; la escena solo dibuja el rollo. El karaoke
  es el de `karaoke.py`, al costado (`voice_panel.py` en pantalla y `viewer_engine.SideBySideFrame` en el video).
- **Mi voz** (COMP-05): la altura del micrófono en vivo, como una línea gruesa sobre las barras en la grilla. Se
  ubica en el tiempo en que se cantó (latencia calibrada ya descontada por `MicrophoneService`) y en la octava de la
  barra que suena (la melodía vale igual una octava arriba o abajo); verde a menos de 50 cents de la nota, rojo si no,
  blanca donde no hay barra. En el pianoroll (Scroll y Falling) no se dibuja.
- **Opciones**: Letra, Curva original y Mi voz se prenden y apagan.

Es una escena de la GPU como la tablatura (PERF-06), en su widget QRhi y fuera de pantalla (F10).
"""
from __future__ import annotations

import json
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QFont, QMouseEvent
from PySide6.QtWidgets import QWidget

from zapada.app.ui import theme
from zapada.app.ui.gpu import QuadBatch, TextAtlas, premultiplied
from zapada.app.viewers.note_index import pitch_name
from zapada.app.viewers.roll_lane import FALLING, RollLane, build_roll_lane_notes, line_shades
from zapada.app.viewers.scrolling_scene import ScrollingCanvas, ScrollingScene
from zapada.app.viewers.viewer_engine import OffscreenSurface, RollLaneScene
from zapada.audio.playback_clock import PlaybackClock
from zapada.audio.voice_pitch import TOLERANCE_CENTS
from zapada.errors import CodedError
from zapada.instruments.model import Instrument
from zapada.lyrics.timeline import LyricLine, TimedSyllable

OCTAVE = 12
MAX_OCTAVE_SHIFT = 3
GRID_MARGIN_SEMITONES = 2
EMPTY_GRID = (48, 72)  # sin notas ni rango, de C3 a C5
DEFAULT_VOICE_WINDOW_SECONDS = 8.0
LABEL_COLUMN_WIDTH = 52
BLACK_KEY_SHARE = 0.62
RANGE_STRIP_WIDTH = 3.0
LYRICS_STRIP_HEIGHT = 24
BAR_FILL = 0.7
MIN_BAR_HEIGHT = 4.0
CURVE_THICKNESS = 2.0
# Una sílaba se pone sobre la barra que suena cuando empieza (con este margen antes del inicio de la nota).
SYLLABLE_ONSET_TOLERANCE = 0.15
SYLLABLE_GAP = 3.0
BLACK_KEYS = frozenset({1, 3, 6, 8, 10})
OUT_OF_RANGE_SHADE = theme.OUT_OF_RANGE_SHADE
KEY_SEPARATOR = theme.KEY_SEPARATOR
# Anchos del rollo y del karaoke cuando se ven juntos (el karaoke al costado, a la derecha).
VOICE_BOTH_WEIGHTS = (62, 38)
CURVE_COLOR = theme.PITCH_CURVE
MY_VOICE_THICKNESS = 3.5
# Cuántas lecturas se guardan (60 s a 20 por segundo), cuánto puede haber entre 2 para unirlas con una línea y cuánto
# hacia atrás puede saltar el tiempo (un loop, un clic en la línea de tiempo) sin que se dé por una toma nueva.
MY_VOICE_MAX_READINGS = 1200
MY_VOICE_GAP_SECONDS = 0.15
MY_VOICE_JUMP_BACK_SECONDS = 0.5


@dataclass(frozen=True, eq=False)
class PitchCurve:
    """The continuous pitch of the voice: a MIDI value with decimals every `step` seconds from `start` (NaN without
    voice). Compared by identity, like the note indexes: caches keep the curve they were built from."""

    start: float
    step: float
    midi: np.ndarray

    def __len__(self) -> int:
        return len(self.midi)

    def window(self, begin: float, end: float) -> tuple[np.ndarray, np.ndarray]:
        """Los puntos entre `begin` y `end` (uno más a cada lado para que la línea llegue al borde)."""
        if not len(self.midi) or self.step <= 0:
            return np.zeros(0), np.zeros(0)
        first = max(0, int(np.floor((begin - self.start) / self.step)) - 1)
        last = min(len(self.midi), int(np.ceil((end - self.start) / self.step)) + 2)
        if first >= last:
            return np.zeros(0), np.zeros(0)
        indexes = np.arange(first, last)
        return self.start + indexes * self.step, self.midi[first:last]


def parse_pitch_curve(raw) -> PitchCurve | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("midi"), list):
        raise ValueError("pitch_curve no tiene la lista midi")
    values = np.array([np.nan if value is None else float(value) for value in raw["midi"]], dtype=np.float64)
    return PitchCurve(float(raw.get("start", 0.0)), float(raw["step"]), values)


def read_pitch_curve(path: Path) -> PitchCurve | None:
    """La curva de un archivo de notas de pista (None si no la tiene, como en las pistas que no son voces)."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        return parse_pitch_curve(document.get("pitch_curve") if isinstance(document, dict) else None)
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise CodedError("notes-curve-unreadable", str(error), path=str(path)) from error


def fit_voice_octave(pitches: np.ndarray, low: int | None, high: int | None) -> int:
    """Las octavas que se corre la parte entera para que entre en el rango: la que deja más notas adentro y, si
    empatan, la más cercana a 0."""
    if low is None or high is None or not len(pitches):
        return 0
    values = np.asarray(pitches, dtype=np.int32)
    best, best_count = 0, int(np.count_nonzero((values >= low) & (values <= high)))
    for shift in sorted(range(-MAX_OCTAVE_SHIFT, MAX_OCTAVE_SHIFT + 1), key=abs):
        shifted = values + shift * OCTAVE
        count = int(np.count_nonzero((shifted >= low) & (shifted <= high)))
        if count > best_count:
            best, best_count = shift, count
    return best


@dataclass(frozen=True)
class VoiceNotes:
    """Las notas como se ven (transpuestas y corridas de octava), el corrimiento total de la curva en semitonos y
    los renglones de la grilla (de `grid_low` a `grid_high`)."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    ends: np.ndarray = field(default_factory=lambda: np.zeros(0))
    pitches: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    octave_shift: int = 0
    curve_shift: int = 0
    range_low: int | None = None
    range_high: int | None = None
    grid_low: int = EMPTY_GRID[0]
    grid_high: int = EMPTY_GRID[1]
    # La línea de cada nota si la parte es una sección partida (1 la más aguda; 0 sin líneas).
    lines: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))

    def __len__(self) -> int:
        return len(self.starts)


def build_voice_notes(starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray, instrument: Instrument | None,
                      transpose: int = 0, lines: np.ndarray | None = None) -> VoiceNotes:
    low = instrument.range_low if instrument is not None else None
    high = instrument.range_high if instrument is not None else None
    shown = np.asarray(pitches, dtype=np.int32) + transpose
    octave = fit_voice_octave(shown, low, high)
    shown = shown + octave * OCTAVE
    order = np.argsort(np.asarray(starts, dtype=np.float64), kind="stable")
    bounds = [value for value in (low, high) if value is not None]
    if len(shown):
        bounds += [int(shown.min()), int(shown.max())]
    grid_low, grid_high = (min(bounds) - GRID_MARGIN_SEMITONES, max(bounds) + GRID_MARGIN_SEMITONES) if bounds \
        else EMPTY_GRID
    line_numbers = np.zeros(len(shown), dtype=np.int32) if lines is None else np.asarray(lines, dtype=np.int32)
    return VoiceNotes(np.asarray(starts, dtype=np.float64)[order], np.asarray(ends, dtype=np.float64)[order],
                      shown[order], octave, transpose + octave * OCTAVE, low, high, grid_low, grid_high,
                      line_numbers[order])


def flatten_syllables(lines: list[LyricLine]) -> list[TimedSyllable]:
    return sorted((syllable for line in lines for syllable in line.syllables), key=lambda syllable: syllable.start)


class VoiceScene(ScrollingScene, RollLaneScene):
    """Grilla de altura con las barras, la curva y la letra que pasan por el cabezal. No es un widget."""

    label_column_width = LABEL_COLUMN_WIDTH
    min_window_seconds = 2.0
    max_window_seconds = 30.0

    def _init_voice(self, clock: PlaybackClock) -> None:
        self._init_scrolling(clock, DEFAULT_VOICE_WINDOW_SECONDS)
        self.voice_notes = VoiceNotes()
        self.curve: PitchCurve | None = None
        self.syllables: list[TimedSyllable] = []
        self._syllable_starts = np.zeros(0)
        self.is_lyrics_visible = True
        self.is_curve_visible = True
        self.is_my_voice_visible = False
        self._my_voice_times: list[float] = []
        self._my_voice_midis: list[float] = []
        self.note_color = QColor(theme.ACCENT)
        self.roll_lane = RollLane("voice")
        self.notes_mode = ""
        label_font = QFont()
        label_font.setPixelSize(11)
        self._labels = TextAtlas(label_font, "voice.labels")
        lyric_font = QFont()
        lyric_font.setPixelSize(14)
        lyric_font.setBold(True)
        self._lyrics = TextAtlas(lyric_font, "voice.lyrics")

    def set_voice(self, voice_notes: VoiceNotes, curve: PitchCurve | None) -> None:
        self.voice_notes = voice_notes
        self.curve = curve
        self.clear_my_voice()
        self._refresh_roll()
        self.data_changed()

    def _refresh_roll(self) -> None:
        notes = self.voice_notes
        has_lines = len(notes.lines) == len(notes) and len(notes) and int(notes.lines.max()) > 0
        lines = np.maximum(notes.lines - 1, 0) if has_lines else np.zeros(len(notes), dtype=np.int32)
        tones = line_shades(self.note_color, int(notes.lines.max())) if has_lines else (self.note_color,)
        self.roll_lane.set_notes(build_roll_lane_notes(notes.starts, notes.ends, notes.pitches, lines, tones))

    def roll_rect(self) -> QRectF:
        """Dónde está el pianoroll: todo el visor, menos la franja de la letra de abajo en Scroll."""
        strip = 0.0 if self.notes_mode == FALLING or not self.is_lyrics_visible or not self.syllables \
            else LYRICS_STRIP_HEIGHT
        return QRectF(0.0, 0.0, float(self.width()), max(1.0, self.height() - strip))

    def seek_time_at(self, x: float, y: float) -> float | None:
        """El tiempo al que lleva un clic: el del pianoroll en Scroll o Falling; en la grilla, por x."""
        if not self.notes_mode:
            return self.time_at_x(x) if x >= self.label_column_width else None
        rect = self.roll_rect()
        if not rect.contains(x, y):
            return None
        return self.roll_lane.time_at_point(x, y, rect, self.clock.now(), self.window_seconds)

    def set_lyrics(self, lines: list[LyricLine]) -> None:
        self.syllables = flatten_syllables(lines)
        self._syllable_starts = np.array([syllable.start for syllable in self.syllables], dtype=np.float64)
        self.data_changed()

    def set_lyrics_visible(self, is_visible: bool) -> None:
        self.is_lyrics_visible = is_visible
        self.update()

    def set_curve_visible(self, is_visible: bool) -> None:
        self.is_curve_visible = is_visible
        self.update()

    def set_my_voice_visible(self, is_visible: bool) -> None:
        self.is_my_voice_visible = is_visible
        if not is_visible:
            self.clear_my_voice()
        self.update()

    def clear_my_voice(self) -> None:
        self._my_voice_times.clear()
        self._my_voice_midis.clear()

    def my_voice_points(self) -> tuple[np.ndarray, np.ndarray]:
        """Las lecturas de Mi voz que se guardan: sus tiempos y sus alturas MIDI (NaN: silencio)."""
        return np.array(self._my_voice_times), np.array(self._my_voice_midis)

    def add_my_voice_point(self, time: float, midi: float) -> None:
        """Una lectura del micrófono en la posición de la obra (`midi` NaN: silencio). Un salto atrás grande empieza
        una toma nueva."""
        if self._my_voice_times and time < self._my_voice_times[-1] - MY_VOICE_JUMP_BACK_SECONDS:
            self.clear_my_voice()
        self._my_voice_times.append(time)
        self._my_voice_midis.append(midi)
        excess = len(self._my_voice_times) - MY_VOICE_MAX_READINGS
        if excess > 0:
            del self._my_voice_times[:excess]
            del self._my_voice_midis[:excess]
        self.update()

    def set_note_color(self, color: QColor) -> None:
        self.note_color = QColor(color)
        self._refresh_roll()
        self.update()

    def clear_color(self) -> QColor:
        return QColor(theme.BACKGROUND)

    def grid_rect(self) -> QRectF:
        """Lo que ocupa la grilla: el plano sin la franja de la letra de abajo (si se ve)."""
        plot = self.plot_rect()
        strip = LYRICS_STRIP_HEIGHT if self.is_lyrics_visible and self.syllables else 0.0
        return QRectF(plot.left(), plot.top() + 4.0, plot.width(), max(1.0, plot.height() - strip - 4.0))

    def row_height(self) -> float:
        notes = self.voice_notes
        return self.grid_rect().height() / (notes.grid_high - notes.grid_low + 1)

    def pitch_y(self, pitch: float) -> float:
        """El centro del renglón de una altura (con decimales para la curva)."""
        grid = self.grid_rect()
        return grid.bottom() - (pitch - self.voice_notes.grid_low + 0.5) * self.row_height()

    def _paint_roll(self, batch: QuadBatch, renderer, ratio: float) -> None:
        """El pianoroll en lugar de la grilla; en Scroll la letra sigue abajo, a la hora de cada sílaba."""
        now = self.clock.now()
        rect = self.roll_rect()
        self.roll_lane.paint(batch, renderer, rect, now, self.window_seconds, ratio)
        if self.notes_mode != FALLING and self.is_lyrics_visible and self.syllables:
            plot = self.roll_lane.plot_rect(rect)
            strip = QRectF(plot.left(), 0.0, plot.width(), float(self.height()))
            start, end = self.visible_window()
            self._add_lyrics(batch, strip, now, start, end, plot.width() / (end - start), ratio, is_on_bars=False)
        self._lyrics.register(renderer)

    def paint_scene(self, batch: QuadBatch, renderer) -> None:
        ratio = self.devicePixelRatioF()
        if self.notes_mode:
            self._paint_roll(batch, renderer, ratio)
            return
        width, height = float(self.width()), float(self.height())
        plot = self.plot_rect()
        now = self.clock.now()
        start, end = self.visible_window()
        seconds_to_x = plot.width() / (end - start)
        self._add_grid(batch, plot)
        current_bar = self._current_bar(now)
        self._add_bars(batch, plot, now, start, end, seconds_to_x, current_bar)
        if self.is_curve_visible and self.curve is not None:
            self._add_curve(batch, plot, start, end, seconds_to_x)
        if self.is_my_voice_visible:
            self._add_my_voice(batch, plot, start, end, seconds_to_x)
        if self.is_lyrics_visible and self.syllables:
            self._add_lyrics(batch, plot, now, start, end, seconds_to_x, ratio)
        playhead_x = plot.left() + (now - start) * seconds_to_x
        batch.add_rect(playhead_x - 1.0, 0.0, 2.0, height, theme.DANGER)
        # El teclado va encima: lo que ya pasó se esconde debajo.
        batch.add_rect(0.0, 0.0, LABEL_COLUMN_WIDTH, height, theme.SURFACE)
        self._add_keyboard(batch, ratio, self._sounding_pitches(now))
        batch.add_rect(0.0, height - 1.0, width, 1.0, theme.GRID_LINE)
        self._labels.register(renderer)
        self._lyrics.register(renderer)

    def _add_grid(self, batch: QuadBatch, plot: QRectF) -> None:
        notes = self.voice_notes
        row = self.row_height()
        for pitch in range(notes.grid_low, notes.grid_high + 1):
            y = self.pitch_y(pitch) - row / 2
            is_black = pitch % OCTAVE in BLACK_KEYS
            batch.add_rect(plot.left(), y, plot.width(), row, theme.ROLL_BLACK_ROW if is_black else theme.ROLL_WHITE_ROW)
            if pitch % OCTAVE == 0:
                batch.add_rect(plot.left(), y + row - 0.5, plot.width(), 1.0, theme.ROLL_OCTAVE_LINE)
            is_in_range = notes.range_low is None or notes.range_low <= pitch <= notes.range_high
            if not is_in_range:
                batch.add_rect(plot.left(), y, plot.width(), row, OUT_OF_RANGE_SHADE)

    def _sounding_pitches(self, now: float) -> frozenset[int]:
        """Las alturas de las notas que suenan ahora (un coro puede tener varias a la vez)."""
        notes = self.voice_notes
        is_sounding = (notes.starts <= now) & (now < notes.ends)
        return frozenset(int(pitch) for pitch in notes.pitches[is_sounding])

    def _add_keyboard(self, batch: QuadBatch, ratio: float, sounding: frozenset[int]) -> None:
        """El teclado vertical de la grilla: un renglón por semitono, las blancas a lo ancho y las negras más cortas;
        las que suenan van en el color de la parte. El do lleva su nombre (todas las naturales si el renglón es alto)
        y la franja del rango queda a la derecha."""
        notes = self.voice_notes
        row = self.row_height()
        is_every_natural = row >= 13.0
        key_width = LABEL_COLUMN_WIDTH - RANGE_STRIP_WIDTH - 1.0
        pitches = range(notes.grid_low, notes.grid_high + 1)
        for pitch in pitches:
            for color in (theme.BACKGROUND, theme.KEY_LABEL, theme.ON_ACCENT):
                self._labels.entry(pitch_name(pitch), color, ratio)
        for pitch in pitches:
            top = self.pitch_y(pitch) - row / 2
            is_black = pitch % OCTAVE in BLACK_KEYS
            is_lit = pitch in sounding
            batch.add_rect(0.0, top, key_width, row, self.note_color if is_lit and not is_black else theme.KEY_WHITE)
            if is_black:
                batch.add_rect(0.0, top, key_width * BLACK_KEY_SHARE, row,
                               self.note_color if is_lit else theme.KEY_BLACK)
            batch.add_rect(0.0, top + row - 0.5, key_width, 1.0, KEY_SEPARATOR)
            is_in_range = notes.range_low is None or notes.range_low <= pitch <= notes.range_high
            if not is_in_range:
                batch.add_rect(0.0, top, key_width, row, OUT_OF_RANGE_SHADE)
            is_c = pitch % OCTAVE == 0
            if is_c or (is_every_natural and not is_black):
                color = theme.ON_ACCENT if is_lit else theme.BACKGROUND if is_c else theme.KEY_LABEL
                self._labels.add_text(batch, pitch_name(pitch), 6.0, self.pitch_y(pitch) + 4.0, color, ratio)
        if notes.range_low is not None:
            top = self.pitch_y(notes.range_high) - row / 2
            bottom = self.pitch_y(notes.range_low) + row / 2
            batch.add_rect(LABEL_COLUMN_WIDTH - RANGE_STRIP_WIDTH - 1.0, top, RANGE_STRIP_WIDTH, bottom - top,
                           theme.SKY, 1.5)

    def _current_bar(self, now: float) -> int:
        """La barra que suena ahora (-1 si ninguna)."""
        notes = self.voice_notes
        position = int(np.searchsorted(notes.starts, now, side="right")) - 1
        return position if position >= 0 and now < notes.ends[position] else -1

    def _add_bars(self, batch: QuadBatch, plot: QRectF, now: float, start: float, end: float, seconds_to_x: float,
                  current_bar: int) -> None:
        notes = self.voice_notes
        if not len(notes):
            return
        visible = np.flatnonzero((notes.ends >= start) & (notes.starts <= end))
        if not len(visible):
            return
        bar_height = max(MIN_BAR_HEIGHT, self.row_height() * BAR_FILL)
        lefts = plot.left() + (notes.starts[visible] - start) * seconds_to_x
        rights = plot.left() + (notes.ends[visible] - start) * seconds_to_x
        centers = np.array([self.pitch_y(int(pitch)) for pitch in notes.pitches[visible]])
        rects = np.column_stack([lefts, centers - bar_height / 2, np.maximum(rights - lefts, 2.0),
                                 np.full(len(visible), bar_height)])
        line_numbers = notes.lines[visible] if len(notes.lines) == len(notes) else np.zeros(len(visible))
        count = int(line_numbers.max()) if len(line_numbers) else 0
        shades = line_shades(self.note_color, count)
        for line in np.unique(line_numbers):
            waiting = QColor(shades[int(line) - 1] if line > 0 else self.note_color)
            waiting.setAlpha(140)
            batch.add_shapes(rects[line_numbers == line], premultiplied(waiting), radius=min(4.0, bar_height / 2))
        if count:
            # Con líneas suenan varias a la vez: cada una con su tono lleno mientras suena.
            sounding = (notes.starts[visible] <= now) & (now < notes.ends[visible])
            for row in np.flatnonzero(sounding):
                color = shades[int(line_numbers[row]) - 1] if line_numbers[row] > 0 else self.note_color
                batch.add_shapes(rects[row][None, :], premultiplied(color), radius=min(4.0, bar_height / 2))
            return
        if current_bar in visible:
            row = int(np.flatnonzero(visible == current_bar)[0])
            glow = rects[row].copy()
            glow[0] -= 2.0
            glow[1] -= 2.0
            glow[2] += 4.0
            glow[3] += 4.0
            batch.add_shapes(glow[None, :], premultiplied(theme.PLAYHEAD), radius=min(6.0, glow[3] / 2))
            batch.add_shapes(rects[row][None, :], premultiplied(self.note_color), radius=min(4.0, bar_height / 2))

    @staticmethod
    def _segment_rects(xs: np.ndarray, ys: np.ndarray, is_drawn: np.ndarray, thickness: float) -> np.ndarray:
        """Un rectángulo fino por cada tramo entre 2 puntos (el i y el i + 1) que `is_drawn` marca."""
        x0, x1 = xs[:-1][is_drawn], xs[1:][is_drawn]
        y0, y1 = ys[:-1][is_drawn], ys[1:][is_drawn]
        tops = np.minimum(y0, y1) - thickness / 2
        heights = np.abs(y1 - y0) + thickness
        return np.column_stack([x0, tops, np.maximum(x1 - x0, 1.0), heights])

    def _add_curve(self, batch: QuadBatch, plot: QRectF, start: float, end: float, seconds_to_x: float) -> None:
        """La curva como tramos: entre 2 puntos con voz, un rectángulo fino que va de uno al otro."""
        times, values = self.curve.window(start, end)
        if len(times) < 2:
            return
        shifted = values + self.voice_notes.curve_shift
        xs = plot.left() + (times - start) * seconds_to_x
        ys = np.array([self.pitch_y(value) if np.isfinite(value) else np.nan for value in shifted])
        is_drawn = np.isfinite(ys[:-1]) & np.isfinite(ys[1:])
        if not is_drawn.any():
            return
        batch.add_shapes(self._segment_rects(xs, ys, is_drawn, CURVE_THICKNESS), premultiplied(CURVE_COLOR),
                         radius=CURVE_THICKNESS / 2)

    def my_voice_placement(self, times: np.ndarray, midis: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Dónde se dibuja cada lectura y cuántos cents se desvía de la barra que suena en ese instante (NaN si no
        suena ninguna): la altura va en la octava de la barra o, sin barra, en la más cercana al medio de la grilla."""
        notes = self.voice_notes
        center = (notes.grid_low + notes.grid_high) / 2
        targets = np.full(len(times), np.nan)
        if len(notes):
            position = np.searchsorted(notes.starts, times, side="right") - 1
            is_sounding = (position >= 0) & (times < notes.ends[np.maximum(position, 0)])
            targets[is_sounding] = notes.pitches[position[is_sounding]]
        reference = np.where(np.isnan(targets), center, targets)
        shown = midis + OCTAVE * np.round((reference - midis) / OCTAVE)
        return shown, (shown - targets) * 100.0

    def _add_my_voice(self, batch: QuadBatch, plot: QRectF, start: float, end: float, seconds_to_x: float) -> None:
        """Mi voz: la línea del micrófono, verde donde está a menos de la tolerancia de la barra, roja donde no y
        blanca sin barra; los silencios (NaN) y los huecos largos la cortan."""
        first = bisect_left(self._my_voice_times, start - MY_VOICE_GAP_SECONDS)
        last = bisect_right(self._my_voice_times, end + MY_VOICE_GAP_SECONDS)
        if last - first < 2:
            return
        times = np.array(self._my_voice_times[first:last])
        shown, cents = self.my_voice_placement(times, np.array(self._my_voice_midis[first:last]))
        xs = plot.left() + (times - start) * seconds_to_x
        ys = np.array([self.pitch_y(value) if np.isfinite(value) else np.nan for value in shown])
        is_drawn = np.isfinite(ys[:-1]) & np.isfinite(ys[1:]) & (np.diff(times) <= MY_VOICE_GAP_SECONDS)
        if not is_drawn.any():
            return
        segment_cents = cents[1:]
        is_in_tune = np.abs(segment_cents) <= TOLERANCE_CENTS
        for color, is_color in ((theme.SUCCESS, is_in_tune), (theme.DANGER, ~is_in_tune & ~np.isnan(segment_cents)),
                                (theme.TEXT, np.isnan(segment_cents))):
            mask = is_drawn & is_color
            if mask.any():
                batch.add_shapes(self._segment_rects(xs, ys, mask, MY_VOICE_THICKNESS), premultiplied(color),
                                 radius=MY_VOICE_THICKNESS / 2)

    def _add_lyrics(self, batch: QuadBatch, plot: QRectF, now: float, start: float, end: float, seconds_to_x: float,
                    ratio: float, is_on_bars: bool = True) -> None:
        """Primero se eligen las sílabas que entran (y se pasan al atlas) y después se dibujan: el atlas puede crecer
        con las nuevas y las coordenadas se toman con su tamaño final."""
        notes = self.voice_notes
        first = max(0, int(np.searchsorted(self._syllable_starts, start, side="left")) - 1)
        last = int(np.searchsorted(self._syllable_starts, end, side="right"))
        strip_baseline = plot.bottom() - 7.0
        bar_height = max(MIN_BAR_HEIGHT, self.row_height() * BAR_FILL)
        right_edges: dict[float, float] = {}
        placed: list[tuple[str, float, float, QColor]] = []
        for syllable in self.syllables[first:last]:
            x = plot.left() + (syllable.start - start) * seconds_to_x
            is_current = syllable.start <= now < syllable.end
            color = theme.ACCENT_TEXT if is_current else theme.TEXT_MUTED
            position = int(np.searchsorted(notes.starts, syllable.start + SYLLABLE_ONSET_TOLERANCE, side="right")) - 1
            is_on_bar = is_on_bars and position >= 0 and syllable.start < notes.ends[position]
            baseline = (self.pitch_y(int(notes.pitches[position])) - bar_height / 2 - 4.0) if is_on_bar \
                else strip_baseline
            if not is_current and x < right_edges.get(baseline, -np.inf) + SYLLABLE_GAP:
                continue
            right_edges[baseline] = x + self._lyrics.entry(syllable.text, color, ratio).logical_width
            placed.append((syllable.text, x, baseline, color))
        for syllable_text, x, baseline, color in placed:
            self._lyrics.add_text(batch, syllable_text, x, baseline, color, ratio)


class VoiceWidget(VoiceScene, ScrollingCanvas):
    """La voz en su widget QRhi."""

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        ScrollingCanvas.__init__(self, parent)
        self._init_voice(clock)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        seconds = self.seek_time_at(event.position().x(), event.position().y())
        if seconds is not None:
            self.seek_requested.emit(max(0.0, seconds))


class OffscreenVoice(VoiceScene, OffscreenSurface):
    """La voz fuera de pantalla (motor de visores)."""

    def __init__(self) -> None:
        self._init_offscreen()
        self._init_voice(self.offscreen_clock)
