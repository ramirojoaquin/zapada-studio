"""Lienzo de la vista multipista en la GPU (VIS-30 a VIS-33): la regla con los compases, el loop A-B y la fila de
acordes, y debajo un carril por instrumento con su onda tenue y sus notas dibujadas según la familia.

- **Voz**: rollo chico, la curva de altura en puntos y la letra en sílabas al pie (solo la voz principal).
- **Teclados**: las 2 manos en 2 tonos (derecha en acento, izquierda en celeste).
- **Guitarra**: rollo, su propia fila de acordes arriba y los rasgueos (3 notas o más juntas) como bloques.
- **Bajo, vientos y cuerdas**: rollo en el rango del instrumento.
- **Batería**: una fila por pieza con un punto por golpe (tamaño según la intensidad).
- **Carril sin notas**: la onda más marcada y su estado (en cola, transcribiendo con el avance, falló con
  "Reintentar", sin notas con "Transcribir"). Los botones se dibujan acá (los widgets encima de un QRhi no salen en
  las capturas fuera de pantalla) y se prueban por posición al hacer clic.
- **Carril de Yo toco**: tinte cálido y la etiqueta "Silenciada: la tocás vos" arriba a la derecha.

Con una parte abierta el lienzo pasa a **franja**: regla fina y una fila de 15 px por carril, con la abierta
resaltada; un clic en una fila cambia de parte.

Un solo batch por cuadro (PERF-06). Los textos se juntan aparte y se pasan al atlas antes de dibujarlos: si el atlas
crece a mitad de cuadro, los textos ya puestos quedarían con coordenadas viejas.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QIcon, QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QWidget

from zapada.app import theme
from zapada.app.clock import PlaybackClock
from zapada.app.drum_viewer import DRUM_LANES, DrumHits, lane_label
from zapada.app.gpu import QuadBatch, RhiCanvas, TextAtlas, premultiplied
from zapada.app.keyboard import HAND_LEFT
from zapada.app.lane_transcription import LaneNotes, LaneTranscription
from zapada.app.live_text import translate
from zapada.app.note_index import NoteIndex
from zapada.app.voice_viewer import PitchCurve
from zapada.multitrack import (DRAWING_DRUMS, DRAWING_GUITAR, DRAWING_KEYS, DRAWING_VOICE, ChordSpan, Strums,
                               TimeView, snap_to_measure)
from zapada.track_peaks import TrackPeaks

# Regla: compases arriba y acordes debajo; con una parte abierta, solo los compases en una regla fina.
RULER_BARS_HEIGHT = 22
RULER_CHORDS_HEIGHT = 24
STRIP_RULER_HEIGHT = 20
STRIP_LANE_HEIGHT = 15
# Alto de los carriles (el control "Alto de carriles"): al abrir se reparten el alto disponible dentro de este rango.
MIN_LANE_HEIGHT = 40
MAX_LANE_HEIGHT = 140
FITTED_MIN_LANE_HEIGHT = 56
DEFAULT_LANE_HEIGHT = 56
# Un carril de más de este alto dibuja en grande (márgenes, sílabas y puntos más grandes).
BIG_LANE_HEIGHT = 120
# Sílabas y acordes de la guitarra entran desde este alto de carril.
MIN_TEXT_LANE_HEIGHT = 46
WAVE_COLUMN = 2.0
WAVE_ALPHA = 0.11
WAVE_ALPHA_BIG = 0.07
WAVE_ALPHA_WITHOUT_NOTES = 0.32
WAVE_ALPHA_STRIP = 0.22
MUTED_LANE_OPACITY = 0.38
STRIP_OTHER_OPACITY = 0.6
HANDLE_SIZE = 14.0
HANDLE_GRAB = 7.0
DRAG_THRESHOLD = 3.0
MIN_LOOP_SECONDS = 0.2
# Rueda: un paso (120 de angleDelta) son tantos píxeles de desplazamiento; Ctrl+rueda acerca con este factor.
WHEEL_STEP_PIXELS = 60.0
WHEEL_ZOOM_RATE = 0.0015
ZOOM_BUTTON_FACTOR = 1.4
# Los botones de zoom acercan dejando quieto el tiempo en este punto del ancho.
ZOOM_ANCHOR = 0.3
STRIKE_SECONDS = 0.12
DRUM_FULL_VELOCITY = 110
MIN_LABEL_SPACING = 22.0
TIME_LABEL_SPACING = 60.0
TIME_LABEL_STEPS = (1, 2, 5, 10, 15, 30, 60, 120)
STATE_TEXT_LEFT = 14.0
BUTTON_HEIGHT = 22.0
BUTTON_PADDING = 10.0

LANE_BACKGROUND = QColor("#111317")
LANE_BACKGROUND_ODD = QColor("#121519")
LANE_SELECTED = QColor("#171b21")
MINE_BACKGROUND = QColor("#16150f")
OPEN_FILL = QColor(245, 165, 36, 26)
MEASURE_LINE = QColor(167, 139, 250, 46)
RULER_MEASURE_LINE = QColor(167, 139, 250, 190)
RULER_LOOP_FILL = QColor(245, 165, 36, 46)
LANE_LOOP_FILL = QColor(245, 165, 36, 14)
LOOP_EDGE = QColor(245, 165, 36, 140)
HANDLE_TEXT = QColor("#1c1405")
CHORD_CELL = QColor(255, 255, 255, 11)
CHORD_CELL_ODD = QColor(255, 255, 255, 6)
CHORD_CELL_CURRENT = QColor(245, 165, 36, 31)
DRUM_ROW_LINE = QColor(255, 255, 255, 8)
DRUM_LABEL_BACKGROUND = QColor(20, 23, 28, 217)
BADGE_FILL = QColor(245, 165, 36, 41)
PITCH_CURVE_ALPHA = 0.75
RIGHT_HAND_SOUNDING = QColor("#ffc766")
LEFT_HAND_SOUNDING = QColor("#7dd3fc")
WHITE = QColor("#ffffff")
STRUM_FILL_ALPHA = 0.16
STRUM_EDGE_ALPHA = 0.85
DRUM_ROW_TRACKS = {"crash": "crash", "ride": "ride", "hihat": "hi_hat", "toms": "toms", "snare": "snare",
                   "kick": "kick"}


@dataclass(frozen=True)
class LyricSyllable:
    """Una sílaba de la letra para el pie del carril de la voz, con el guion si la palabra sigue."""

    start: float
    end: float
    label: str


@dataclass
class LaneContent:
    """Lo que dibuja un carril: la pista, sus nombres para la cabecera (funciones que los arman en el idioma vigente,
    para que cambien al cambiar el idioma), color, dibujo y rango, y los datos que vayan llegando (onda, notas, golpes,
    curva, letra, acordes y rasgueos de la guitarra, estado de la transcripción)."""

    track: str
    title: Callable[[], str]
    subtitle: Callable[[], str]
    color: QColor
    icon: QIcon
    drawing: str
    range_low: int
    range_high: int
    can_transcribe: bool = True
    peaks: TrackPeaks | None = None
    notes: NoteIndex | None = None
    drum_hits: DrumHits | None = None
    pitch_curve: PitchCurve | None = None
    syllables: list[LyricSyllable] = field(default_factory=list)
    chords: list[ChordSpan] = field(default_factory=list)
    strums: Strums | None = None
    transcription: LaneTranscription = field(default_factory=lambda: LaneTranscription(LaneNotes.MISSING))

    def has_drawing(self) -> bool:
        """Tiene algo que dibujar encima de la onda."""
        if self.drawing == DRAWING_DRUMS:
            return self.drum_hits is not None and len(self.drum_hits) > 0
        return self.notes is not None and len(self.notes) > 0


def build_lyric_syllables(syllables: Sequence) -> list[LyricSyllable]:
    """Las sílabas de la letra (TimedSyllable) con su guion cuando la palabra sigue en la próxima."""
    found: list[LyricSyllable] = []
    for position, syllable in enumerate(syllables):
        is_word_end = position + 1 >= len(syllables) or syllables[position + 1].is_word_start
        found.append(LyricSyllable(syllable.start, syllable.end, syllable.text if is_word_end else f"{syllable.text}-"))
    return found


def with_opacity(color: QColor, opacity: float) -> tuple[float, float, float, float]:
    red, green, blue, alpha = premultiplied(color)
    return (red * opacity, green * opacity, blue * opacity, alpha * opacity)


def tinted(color: QColor, alpha: float) -> QColor:
    found = QColor(color)
    found.setAlphaF(max(0.0, min(1.0, alpha)))
    return found


def lane_state_text(transcription: LaneTranscription) -> str:
    if transcription.state == LaneNotes.QUEUED:
        return translate("Multitrack", "Queued for transcription")
    if transcription.state == LaneNotes.RUNNING:
        return translate("Multitrack", "Transcribing... {percent} %").format(
            percent=round(transcription.fraction * 100))
    if transcription.state == LaneNotes.FAILED:
        return translate("Multitrack", "Could not transcribe")
    return translate("Multitrack", "No notes yet")


def lane_action_text(transcription: LaneTranscription) -> str:
    """El botón del carril sin notas: Reintentar si falló, Transcribir si nunca se pidió, ninguno en curso."""
    if transcription.state == LaneNotes.FAILED:
        return translate("Multitrack", "Retry")
    if transcription.state == LaneNotes.MISSING:
        return translate("Multitrack", "Transcribe")
    return ""


def mine_badge_text(guide_percent: int | None) -> str:
    """"Silenciada" solo con la parte en MUTED; en GUIDE, la guía con su porcentaje."""
    if guide_percent is None:
        return translate("Multitrack", "Muted: you play it")
    return translate("Multitrack", "Guide, {percent} %").format(percent=guide_percent)


@dataclass
class _LoopDrag:
    kind: str
    origin_x: float
    origin_time: float
    loop_start: float
    loop_end: float
    is_moved: bool = False


@dataclass
class _PanDrag:
    origin_x: float
    origin_y: float
    view_start: float
    is_moved: bool = False


@dataclass(frozen=True)
class _PendingText:
    atlas: TextAtlas
    text: str
    x: float
    baseline: float
    color: QColor


class MultitrackCanvas(RhiCanvas):
    """La regla y los carriles. Emite lo que pide la persona; el estado (loop, mezcla, parte abierta) lo pone la
    vista multipista."""

    seek_requested = Signal(float)
    loop_requested = Signal(float, float)
    open_requested = Signal(str)
    transcribe_requested = Signal(str)
    selection_changed = Signal(str)
    view_changed = Signal()

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.clock = clock
        self.setMouseTracking(True)
        self.setMinimumHeight(STRIP_RULER_HEIGHT + STRIP_LANE_HEIGHT)
        self.time_view = TimeView()
        self.lanes: list[LaneContent] = []
        self.measure_times = np.zeros(0)
        self.measure_numbers = np.zeros(0, dtype=np.int32)
        self.chords: list[ChordSpan] = []
        self.loop: tuple[float, float] | None = None
        self.audible_tracks: set[str] = set()
        self.mine_track = ""
        self.mine_guide_percent: int | None = None
        self.selected_track = ""
        self.open_track = ""
        self.is_strip = False
        self.lane_height = DEFAULT_LANE_HEIGHT
        self.scroll_y = 0.0
        # Seguir cabezal: mientras suena, la ventana de tiempo corre para que el cabezal no salga de la vista.
        self.is_following = True
        self._loop_drag: _LoopDrag | None = None
        self._pan_drag: _PanDrag | None = None
        self._buttons: list[tuple[QRectF, str]] = []
        self._texts: list[_PendingText] = []
        self._small = TextAtlas(theme.ui_font(10), "multitrack.small")
        self._small_bold = TextAtlas(theme.ui_font(10, QFont.Weight.DemiBold), "multitrack.small-bold")
        self._state = TextAtlas(theme.ui_font(12), "multitrack.state")
        self._button = TextAtlas(theme.ui_font(12, QFont.Weight.Medium), "multitrack.button")
        self._bars = TextAtlas(theme.tabular_font(11), "multitrack.bars")
        self._chord = TextAtlas(theme.display_font(12, QFont.Weight.DemiBold), "multitrack.chords")
        self._atlases = (self._small, self._small_bold, self._state, self._button, self._bars, self._chord)
        self._metrics = {atlas.key: QFontMetricsF(atlas.font) for atlas in self._atlases}
        self._text_widths: dict[tuple[str, str], float] = {}

    # Geometría -------------------------------------------------------------------------------------------------

    def ruler_height(self) -> int:
        if self.is_strip:
            return STRIP_RULER_HEIGHT
        return RULER_BARS_HEIGHT + (RULER_CHORDS_HEIGHT if self.chords else 0)

    def row_height(self) -> int:
        return STRIP_LANE_HEIGHT if self.is_strip else self.lane_height

    def lanes_height(self) -> int:
        return len(self.lanes) * self.row_height()

    def max_scroll(self) -> float:
        return float(max(0, self.lanes_height() - (self.height() - self.ruler_height())))

    def set_scroll(self, offset: float) -> None:
        offset = min(max(0.0, offset), self.max_scroll())
        if offset != self.scroll_y:
            self.scroll_y = offset
            self.view_changed.emit()
            self.update()

    def lane_top(self, position: int) -> float:
        return self.ruler_height() + position * self.row_height() - self.scroll_y

    def lane_at(self, y: float) -> int:
        """Posición del carril bajo `y`, o -1 en la regla o debajo del último."""
        if y < self.ruler_height():
            return -1
        position = int((y - self.ruler_height() + self.scroll_y) // self.row_height())
        return position if 0 <= position < len(self.lanes) else -1

    def x_of(self, time: float) -> float:
        return self.time_view.x_of(time, self.width())

    def time_at(self, x: float) -> float:
        return self.time_view.time_at(x, self.width())

    def zoom(self, factor: float, x: float | None = None) -> None:
        anchor = self.width() * ZOOM_ANCHOR if x is None else x
        self.time_view.zoom_at(factor, anchor, self.width())
        self.view_changed.emit()
        self.update()

    def pan(self, seconds: float) -> None:
        self.time_view.scroll(seconds)
        self.view_changed.emit()
        self.update()

    # Dibujo ----------------------------------------------------------------------------------------------------

    def describe_state(self) -> str:
        return (f"carriles={len(self.lanes)} ventana={self.time_view.start:.2f}+{self.time_view.shown_seconds():.2f}"
                f" franja={self.is_strip} alto={self.lane_height}")

    def clear_color(self) -> QColor:
        return theme.SURFACE

    def paint_scene(self, batch: QuadBatch, renderer) -> None:
        ratio = self.devicePixelRatioF()
        width, height = float(self.width()), float(self.height())
        now = self.clock.now()
        is_dragging = self._pan_drag is not None and self._pan_drag.is_moved
        if self.is_following and self.clock.is_playing and not is_dragging and self.time_view.follow(now):
            self.view_changed.emit()
        self._texts = []
        self._buttons = []
        lanes_batch = QuadBatch()
        for position, lane in enumerate(self.lanes):
            top = self.lane_top(position)
            if top + self.row_height() <= self.ruler_height() or top >= height:
                continue
            self._add_lane(lanes_batch, lane, position, QRectF(0.0, top, width, self.row_height() - 1), now)
        lane_texts = self._texts
        self._texts = []
        overlay = QuadBatch()
        lanes_area = QRectF(0.0, self.ruler_height(), width,
                            min(height - self.ruler_height(), self.lanes_height() - self.scroll_y))
        self._add_loop(overlay, lanes_area, LANE_LOOP_FILL)
        self._add_playhead(overlay, lanes_area, now)
        ruler = QuadBatch()
        self._add_ruler(ruler, width, now)
        ruler_texts = self._texts
        self._prepare_texts([*lane_texts, *ruler_texts], ratio)
        batch.extend(lanes_batch)
        self._add_texts(batch, lane_texts, ratio)
        batch.extend(overlay)
        batch.extend(ruler)
        self._add_texts(batch, ruler_texts, ratio)
        self._add_ruler_playhead(batch, now)
        for atlas in self._atlases:
            atlas.register(renderer)

    def _prepare_texts(self, texts: list[_PendingText], ratio: float) -> None:
        """Pasa al atlas los textos del cuadro; si el atlas se vació a mitad de camino, los vuelve a pasar."""
        for _attempt in range(2):
            versions = [atlas.version for atlas in self._atlases]
            for pending in texts:
                pending.atlas.entry(pending.text, pending.color, ratio)
            if versions == [atlas.version for atlas in self._atlases]:
                return

    def _add_texts(self, batch: QuadBatch, texts: list[_PendingText], ratio: float) -> None:
        for pending in texts:
            pending.atlas.add_text(batch, pending.text, pending.x, pending.baseline, pending.color, ratio)

    def _text(self, atlas: TextAtlas, text: str, x: float, baseline: float, color: QColor) -> None:
        self._texts.append(_PendingText(atlas, text, x, baseline, color))

    def _centered_baseline(self, atlas: TextAtlas, middle: float) -> float:
        metrics = self._metrics[atlas.key]
        return middle + (metrics.ascent() - metrics.descent()) / 2

    def _text_width(self, atlas: TextAtlas, text: str) -> float:
        """Ancho del texto, medido una vez por fuente y texto (sílabas, acordes y compases se repiten cada cuadro)."""
        key = (atlas.key, text)
        width = self._text_widths.get(key)
        if width is None:
            width = self._text_widths[key] = self._metrics[atlas.key].horizontalAdvance(text)
        return width

    def _visible_window(self, margin: float = 0.0) -> tuple[float, float]:
        start = self.time_view.start
        return start - margin, start + self.time_view.shown_seconds()

    def _add_lane(self, batch: QuadBatch, lane: LaneContent, position: int, rect: QRectF, now: float) -> None:
        is_mine = lane.track == self.mine_track and not self.is_strip
        is_open = self.is_strip and lane.track == self.open_track
        if is_open:
            background = OPEN_FILL
        elif is_mine:
            background = MINE_BACKGROUND
        elif lane.track == self.selected_track and not self.is_strip:
            background = LANE_SELECTED
        else:
            background = LANE_BACKGROUND_ODD if position % 2 else LANE_BACKGROUND
        batch.add_rect(rect.x(), rect.y(), rect.width(), rect.height(), background)
        self._add_measure_lines(batch, rect)
        if lane.track not in self.audible_tracks:
            opacity = MUTED_LANE_OPACITY
        elif self.is_strip and not is_open:
            opacity = STRIP_OTHER_OPACITY
        else:
            opacity = 1.0
        if self.is_strip:
            self._add_strip_lane(batch, lane, rect, opacity)
        else:
            self._add_lane_content(batch, lane, rect, now, opacity)
        batch.add_rect(rect.x(), rect.bottom(), rect.width(), 1.0, theme.BORDER)
        if is_open:
            for x, y, edge_width, edge_height in ((0.0, rect.y(), rect.width(), 1.0),
                                                  (0.0, rect.bottom() - 1.0, rect.width(), 1.0),
                                                  (0.0, rect.y(), 1.0, rect.height()),
                                                  (rect.right() - 1.0, rect.y(), 1.0, rect.height())):
                batch.add_rect(x, y, edge_width, edge_height, theme.ACCENT)
        if is_mine:
            self._add_mine_badge(batch, rect)

    def _add_measure_lines(self, batch: QuadBatch, rect: QRectF) -> None:
        start, end = self._visible_window()
        visible = self.measure_times[(self.measure_times >= start) & (self.measure_times <= end)]
        if not len(visible):
            return
        xs = np.round((visible - self.time_view.start) / self.time_view.shown_seconds() * rect.width())
        rects = np.column_stack([xs, np.full(len(xs), rect.y()), np.ones(len(xs)), np.full(len(xs), rect.height())])
        batch.add_shapes(rects, premultiplied(MEASURE_LINE))

    def _add_waveform(self, batch: QuadBatch, lane: LaneContent, rect: QRectF, alpha: float, opacity: float) -> None:
        if lane.peaks is None or not len(lane.peaks.peaks):
            return
        peaks = lane.peaks.peaks
        rate = lane.peaks.peaks_per_second
        width = rect.width()
        seconds_per_pixel = self.time_view.shown_seconds() / max(1.0, width)
        columns = np.arange(0.0, width, WAVE_COLUMN)
        firsts = np.floor((self.time_view.start + columns * seconds_per_pixel) * rate).astype(np.int64)
        valid = (firsts >= 0) & (firsts < len(peaks))
        if not valid.any():
            return
        columns, firsts = columns[valid], firsts[valid]
        last = min(len(peaks), int(np.floor((self.time_view.start + (columns[-1] + WAVE_COLUMN) * seconds_per_pixel)
                                            * rate)) + 1)
        first = int(firsts[0])
        end = min(len(peaks), max(last, int(firsts[-1]) + 1))
        visible = np.append(peaks[first:end], np.float32(0.0))
        values = np.maximum.reduceat(visible, np.append(firsts - first, end - first))[:-1]
        amplitude = np.maximum(0.5, values * (rect.height() / 2 - 3))
        middle = rect.y() + rect.height() / 2
        rects = np.column_stack([columns, middle - amplitude, np.full(len(columns), WAVE_COLUMN - 0.5),
                                 amplitude * 2])
        batch.add_shapes(rects, with_opacity(tinted(lane.color, alpha), opacity))

    def _add_lane_content(self, batch: QuadBatch, lane: LaneContent, rect: QRectF, now: float, opacity: float) -> None:
        is_big = rect.height() > BIG_LANE_HEIGHT
        has_drawing = lane.has_drawing()
        if has_drawing:
            wave_alpha = WAVE_ALPHA_BIG if is_big else WAVE_ALPHA
        else:
            wave_alpha = WAVE_ALPHA_WITHOUT_NOTES
        self._add_waveform(batch, lane, rect, wave_alpha, opacity)
        if not has_drawing:
            if lane.transcription.state != LaneNotes.HAS_NOTES:
                self._add_lane_state(batch, lane, rect)
            return
        pad = 14.0 if is_big else 4.0
        if lane.drawing == DRAWING_VOICE:
            syllable_height = (30.0 if is_big else 13.0) if rect.height() >= MIN_TEXT_LANE_HEIGHT and lane.syllables \
                else 0.0
            roll = QRectF(rect.x(), rect.y() + pad, rect.width(), rect.height() - pad * 2 - syllable_height)
            self._add_voice_notes(batch, lane, roll, now, opacity)
            if lane.pitch_curve is not None:
                self._add_pitch_curve(batch, lane, roll, is_big, opacity)
            if syllable_height:
                self._add_syllables(lane, rect.bottom() - syllable_height / 2 - (4.0 if is_big else 1.0), now)
        elif lane.drawing == DRAWING_KEYS:
            roll = rect.adjusted(0.0, pad, 0.0, -pad)
            self._add_hand_notes(batch, lane, roll, now, opacity)
        elif lane.drawing == DRAWING_GUITAR:
            chord_height = (26.0 if is_big else 13.0) if rect.height() >= MIN_TEXT_LANE_HEIGHT and lane.chords else 0.0
            roll = QRectF(rect.x(), rect.y() + chord_height + pad, rect.width(),
                          rect.height() - chord_height - pad * 2)
            if chord_height:
                self._add_lane_chords(lane, QRectF(rect.x(), rect.y() + 1.0, rect.width(), chord_height), now)
            self._add_strums(batch, lane, roll, now, opacity)
            self._add_melodic_notes(batch, lane, roll, now, opacity)
        elif lane.drawing == DRAWING_DRUMS:
            self._add_drum_rows(batch, lane, rect, now, is_big, opacity)
        else:
            roll = rect.adjusted(0.0, pad, 0.0, -pad)
            self._add_melodic_notes(batch, lane, roll, now, opacity)

    def _visible_notes(self, lane: LaneContent):
        start, end = self._visible_window()
        positions = lane.notes.visible_positions(start, end)
        return positions, lane.notes.take(positions)

    def _note_rects(self, lane: LaneContent, roll: QRectF, starts, ends, pitches) -> np.ndarray:
        span = lane.range_high - lane.range_low + 1
        row = roll.height() / span
        bar_height = min(max(row, 2.0), 9.0)
        clipped = np.clip(pitches, lane.range_low, lane.range_high)
        seconds = self.time_view.shown_seconds()
        x0 = np.maximum(roll.x(), (starts - self.time_view.start) / seconds * roll.width())
        x1 = np.minimum(roll.right(), (ends - self.time_view.start) / seconds * roll.width())
        ys = roll.y() + (lane.range_high - clipped) * row + (row - bar_height) / 2
        return np.column_stack([x0, ys, np.maximum(1.5, x1 - x0 - 0.5), np.full(len(starts), bar_height)])

    def _add_notes(self, batch: QuadBatch, rects: np.ndarray, colors: np.ndarray) -> None:
        if len(rects):
            batch.add_shapes(rects, colors, radius=float(min(2.0, rects[0, 3] / 2)))

    def _pick_colors(self, choices: list[tuple[np.ndarray, QColor]], default: QColor, count: int,
                     opacity: float) -> np.ndarray:
        """Un color por nota: el primero de `choices` cuya máscara la elige, si no `default`."""
        colors = np.tile(np.array(with_opacity(default, opacity), dtype=np.float32), (count, 1))
        for mask, color in reversed(choices):
            colors[mask] = with_opacity(color, opacity)
        return colors

    def _add_voice_notes(self, batch: QuadBatch, lane: LaneContent, roll: QRectF, now: float, opacity: float) -> None:
        _positions, visible = self._visible_notes(lane)
        sounding = (visible.starts <= now) & (visible.ends > now)
        played = visible.ends <= now
        colors = self._pick_colors([(sounding, theme.mix_colors(WHITE, lane.color, 0.7)),
                                    (played, tinted(lane.color, 0.55))], lane.color, len(visible.starts), opacity)
        self._add_notes(batch, self._note_rects(lane, roll, visible.starts, visible.ends, visible.pitches), colors)

    def _add_pitch_curve(self, batch: QuadBatch, lane: LaneContent, roll: QRectF, is_big: bool,
                         opacity: float) -> None:
        start, end = self._visible_window()
        times, midi = lane.pitch_curve.window(start, end)
        keep = ~np.isnan(midi) & (midi >= lane.range_low - 1) & (midi <= lane.range_high + 1)
        times, midi = times[keep], midi[keep]
        stride = max(1, int(len(times) // max(1.0, roll.width())))
        times, midi = times[::stride], midi[::stride]
        if not len(times):
            return
        size = 2.2 if is_big else 1.4
        span = lane.range_high - lane.range_low + 1
        xs = (times - self.time_view.start) / self.time_view.shown_seconds() * roll.width()
        ys = roll.y() + (lane.range_high - midi) / span * roll.height() + roll.height() / span / 2
        rects = np.column_stack([xs - size / 2, ys - size / 2, np.full(len(xs), size), np.full(len(xs), size)])
        batch.add_shapes(rects, with_opacity(tinted(lane.color, PITCH_CURVE_ALPHA), opacity))

    def _add_syllables(self, lane: LaneContent, middle: float, now: float) -> None:
        start, end = self._visible_window(margin=1.0)
        baseline = self._centered_baseline(self._small, middle)
        last_end = -np.inf
        for syllable in lane.syllables:
            if syllable.start < start:
                continue
            if syllable.start > end:
                break
            x = self.x_of(syllable.start)
            if x < last_end + 3 or x < 0:
                continue
            if syllable.start <= now < syllable.end:
                color = theme.ACCENT
            else:
                color = theme.TEXT_FAINT if syllable.end <= now else theme.TEXT_MUTED
            self._text(self._small, syllable.label, x, baseline, color)
            last_end = x + self._text_width(self._small, syllable.label)

    def _add_hand_notes(self, batch: QuadBatch, lane: LaneContent, roll: QRectF, now: float, opacity: float) -> None:
        _positions, visible = self._visible_notes(lane)
        sounding = (visible.starts <= now) & (visible.ends > now)
        hands = getattr(visible, "hands", None)
        is_left = np.zeros(len(visible.starts), dtype=bool) if hands is None else hands == HAND_LEFT
        colors = self._pick_colors([(sounding & is_left, LEFT_HAND_SOUNDING), (sounding, RIGHT_HAND_SOUNDING),
                                    (is_left, theme.LEFT_HAND)], theme.RIGHT_HAND, len(visible.starts), opacity)
        self._add_notes(batch, self._note_rects(lane, roll, visible.starts, visible.ends, visible.pitches), colors)

    def _add_melodic_notes(self, batch: QuadBatch, lane: LaneContent, roll: QRectF, now: float,
                           opacity: float) -> None:
        _positions, visible = self._visible_notes(lane)
        sounding = (visible.starts <= now) & (visible.ends > now)
        colors = self._pick_colors([(sounding, theme.mix_colors(WHITE, lane.color, 0.7))], lane.color,
                                   len(visible.starts), opacity)
        self._add_notes(batch, self._note_rects(lane, roll, visible.starts, visible.ends, visible.pitches), colors)

    def _add_strums(self, batch: QuadBatch, lane: LaneContent, roll: QRectF, now: float, opacity: float) -> None:
        strums = lane.strums
        if strums is None or not len(strums):
            return
        start, end = self._visible_window()
        visible = (strums.ends > start) & (strums.starts < end)
        if not visible.any():
            return
        starts, ends = strums.starts[visible], strums.ends[visible]
        span = lane.range_high - lane.range_low + 1
        row = roll.height() / span
        seconds = self.time_view.shown_seconds()
        x0 = (starts - self.time_view.start) / seconds * roll.width()
        x1 = (ends - self.time_view.start) / seconds * roll.width()
        y0 = roll.y() + (lane.range_high - np.clip(strums.highs[visible], lane.range_low, lane.range_high)) * row
        y1 = roll.y() + (lane.range_high - np.clip(strums.lows[visible], lane.range_low, lane.range_high) + 1) * row
        blocks = np.column_stack([x0, y0, np.maximum(2.0, x1 - x0 - 1.0), y1 - y0])
        batch.add_shapes(blocks, with_opacity(tinted(lane.color, STRUM_FILL_ALPHA), opacity), radius=2.0)
        sounding = (starts <= now) & (ends > now)
        edges = np.column_stack([x0, y0, np.full(len(x0), 2.0), y1 - y0])
        colors = self._pick_colors([(sounding, theme.mix_colors(WHITE, lane.color, 0.7))],
                                   tinted(lane.color, STRUM_EDGE_ALPHA), len(x0), opacity)
        batch.add_shapes(edges, colors)

    def _add_lane_chords(self, lane: LaneContent, rect: QRectF, now: float) -> None:
        self._add_chord_names(lane.chords, rect, now, self._small_bold, has_cells=False, batch=None)

    def _add_chord_names(self, chords: list[ChordSpan], rect: QRectF, now: float, atlas: TextAtlas,
                         has_cells: bool, batch: QuadBatch | None) -> None:
        start, end = self._visible_window(margin=8.0)
        baseline = self._centered_baseline(atlas, rect.y() + rect.height() / 2 + 0.5)
        last_end = -np.inf
        view_start, scale = self.time_view.start, self.width() / self.time_view.shown_seconds()
        cells: list[tuple[float, float, float, float]] = []
        cell_colors: list[tuple[float, float, float, float]] = []
        for position, chord in enumerate(chords):
            if chord.end < start:
                continue
            if chord.start > end:
                break
            x0, x1 = (chord.start - view_start) * scale, (chord.end - view_start) * scale
            is_current = chord.start <= now < chord.end
            if has_cells:
                left, right = max(rect.x(), x0), min(rect.right(), x1)
                fill = CHORD_CELL_CURRENT if is_current else (CHORD_CELL_ODD if position % 2 else CHORD_CELL)
                if right - left > 2:
                    cells.append((left + 1.0, rect.y() + 2.0, right - left - 2.0, rect.height() - 4.0))
                    cell_colors.append(premultiplied(fill))
            label = chord.symbol.replace("(no5)", "")
            width = self._text_width(atlas, label)
            x = max(rect.x() + 4.0, x0 + 5.0)
            if x < last_end + 6 or (x + width > x1 + 30 and x1 - x0 < width * 0.6):
                continue
            color = theme.ACCENT if is_current else (theme.TEXT if has_cells else theme.TEXT_MUTED)
            self._text(atlas, label, x, baseline, color)
            last_end = x + width
        if cells and batch is not None:
            batch.add_shapes(np.array(cells), np.array(cell_colors, dtype=np.float32))

    def _add_drum_rows(self, batch: QuadBatch, lane: LaneContent, rect: QRectF, now: float, is_big: bool,
                       opacity: float) -> None:
        rows = len(DRUM_LANES)
        pad = 10.0 if is_big else 3.0
        row_height = (rect.height() - pad * 2) / rows
        separators = np.array([[rect.x(), rect.y() + pad + row * row_height, rect.width(), 1.0]
                               for row in range(1, rows)])
        batch.add_shapes(separators, premultiplied(DRUM_ROW_LINE))
        hits = lane.drum_hits
        start, end = self._visible_window(margin=0.1)
        first = int(np.searchsorted(hits.starts, start, side="left"))
        last = int(np.searchsorted(hits.starts, end, side="right"))
        times = hits.starts[first:last]
        rows_of_hits = hits.lanes[first:last].astype(np.int64)
        velocities = hits.velocities[first:last].astype(np.float64)
        largest = min(row_height * 0.48, 9.0 if is_big else 4.0)
        radii = np.maximum(1.0, largest * (0.35 + 0.65 * np.minimum(1.0, velocities / DRUM_FULL_VELOCITY)))
        xs = (times - self.time_view.start) / self.time_view.shown_seconds() * rect.width()
        ys = rect.y() + pad + rows_of_hits * row_height + row_height / 2
        dots = np.column_stack([xs - radii, ys - radii, radii * 2, radii * 2])
        row_colors = np.array([with_opacity(theme.TRACK_COLORS[DRUM_ROW_TRACKS[name]], opacity) for name in DRUM_LANES],
                              dtype=np.float32)
        colors = row_colors[rows_of_hits] if len(rows_of_hits) else np.zeros((0, 4), dtype=np.float32)
        is_lit = (now - times >= 0) & (now - times < STRIKE_SECONDS)
        colors[is_lit] = with_opacity(WHITE, opacity)
        if len(dots):
            batch.add_shapes(dots, colors, radius=radii)
        if row_height < 7:
            return
        label_height = min(row_height, 14.0)
        for row, name in enumerate(DRUM_LANES):
            middle = rect.y() + pad + row * row_height + row_height / 2
            label = lane_label(name)
            batch.add_rect(rect.x(), middle - label_height / 2, self._text_width(self._small, label) + 12.0,
                           label_height, DRUM_LABEL_BACKGROUND)
            self._text(self._small, label, rect.x() + 5.0, self._centered_baseline(self._small, middle + 0.5),
                       theme.TEXT_FAINT)

    def _add_lane_state(self, batch: QuadBatch, lane: LaneContent, rect: QRectF) -> None:
        middle = rect.y() + rect.height() / 2
        message = lane_state_text(lane.transcription)
        self._text(self._state, message, STATE_TEXT_LEFT, self._centered_baseline(self._state, middle),
                   theme.TEXT_MUTED)
        action = lane_action_text(lane.transcription) if lane.can_transcribe else ""
        if not action:
            return
        left = STATE_TEXT_LEFT + self._text_width(self._state, message) + 16.0
        label = f"+ {action}" if lane.transcription.state == LaneNotes.MISSING else action
        width = self._text_width(self._button, label) + BUTTON_PADDING * 2
        button = QRectF(left, middle - BUTTON_HEIGHT / 2, width, BUTTON_HEIGHT)
        batch.add_rect(button.x(), button.y(), button.width(), button.height(), theme.BORDER_STRONG, radius=6.0)
        batch.add_rect(button.x() + 1, button.y() + 1, button.width() - 2, button.height() - 2,
                       theme.SURFACE_RAISED, radius=5.0)
        self._text(self._button, label, left + BUTTON_PADDING, self._centered_baseline(self._button, middle),
                   theme.TEXT)
        self._buttons.append((button, lane.track))

    def _add_mine_badge(self, batch: QuadBatch, rect: QRectF) -> None:
        label = mine_badge_text(self.mine_guide_percent)
        width = self._text_width(self._small_bold, label) + 12.0
        left = rect.right() - width - 8.0
        batch.add_rect(left, rect.y() + 5.0, width, 16.0, BADGE_FILL, radius=8.0)
        self._text(self._small_bold, label, left + 6.0, self._centered_baseline(self._small_bold, rect.y() + 13.5),
                   theme.ACCENT)

    def _add_strip_lane(self, batch: QuadBatch, lane: LaneContent, rect: QRectF, opacity: float) -> None:
        self._add_waveform(batch, lane, rect, WAVE_ALPHA_STRIP, opacity)
        seconds = self.time_view.shown_seconds()
        color = theme.ACCENT if lane.drawing == DRAWING_KEYS else lane.color
        if lane.drawing == DRAWING_DRUMS and lane.drum_hits is not None and len(lane.drum_hits):
            start, end = self._visible_window(margin=0.1)
            hits = lane.drum_hits
            first = int(np.searchsorted(hits.starts, start, side="left"))
            last = int(np.searchsorted(hits.starts, end, side="right"))
            xs = (hits.starts[first:last] - self.time_view.start) / seconds * rect.width()
            ys = rect.y() + 2 + (len(DRUM_LANES) - 1 - hits.lanes[first:last]) / len(DRUM_LANES) * (rect.height() - 4)
            batch.add_shapes(np.column_stack([xs, ys, np.full(len(xs), 1.5), np.full(len(xs), 1.5)]),
                             with_opacity(color, opacity))
        elif lane.notes is not None and len(lane.notes):
            _positions, visible = self._visible_notes(lane)
            span = lane.range_high - lane.range_low + 1
            xs = (visible.starts - self.time_view.start) / seconds * rect.width()
            ys = rect.y() + 2 + (lane.range_high - np.clip(visible.pitches, lane.range_low, lane.range_high)) / span \
                * (rect.height() - 4)
            widths = np.maximum(1.0, (visible.ends - visible.starts) / seconds * rect.width())
            batch.add_shapes(np.column_stack([xs, ys, widths, np.full(len(xs), 1.5)]), with_opacity(color, opacity))

    def _add_loop(self, batch: QuadBatch, rect: QRectF, fill: QColor) -> None:
        loop = self._shown_loop()
        if loop is None:
            return
        x0, x1 = self.x_of(loop[0]), self.x_of(loop[1])
        if x1 < rect.x() or x0 > rect.right():
            return
        left, right = max(rect.x(), x0), min(rect.right(), x1)
        batch.add_rect(left, rect.y(), right - left, rect.height(), fill)
        if x0 >= rect.x():
            batch.add_rect(x0, rect.y(), 1.0, rect.height(), LOOP_EDGE)
        if x1 <= rect.right():
            batch.add_rect(x1 - 1.0, rect.y(), 1.0, rect.height(), LOOP_EDGE)

    def _add_playhead(self, batch: QuadBatch, rect: QRectF, now: float) -> None:
        x = self.x_of(now)
        if rect.x() - 2 <= x <= rect.right() + 2:
            batch.add_rect(round(x) - 0.75, rect.y(), 1.5, rect.height(), theme.PLAYHEAD)

    def _add_ruler_playhead(self, batch: QuadBatch, now: float) -> None:
        x = self.x_of(now)
        if not -2 <= x <= self.width() + 2:
            return
        batch.add_rect(round(x) - 0.75, 0.0, 1.5, float(self.ruler_height()), theme.PLAYHEAD)
        if not self.is_strip:
            batch.add_rect(round(x) - 4.0, RULER_BARS_HEIGHT - 6.0, 8.0, 6.0, theme.PLAYHEAD, radius=2.0)

    def _add_ruler(self, batch: QuadBatch, width: float, now: float) -> None:
        bars_height = float(STRIP_RULER_HEIGHT if self.is_strip else RULER_BARS_HEIGHT)
        batch.add_rect(0.0, 0.0, width, float(self.ruler_height()), theme.SURFACE)
        bars = QRectF(0.0, 0.0, width, bars_height)
        if len(self.measure_times):
            self._add_bars(batch, bars)
        else:
            self._add_time_marks(batch, bars)
        batch.add_rect(0.0, bars_height - 1.0, width, 1.0, theme.BORDER)
        self._add_loop(batch, bars, RULER_LOOP_FILL)
        if not self.is_strip:
            self._add_loop_handles(batch, bars)
        if self.chords and not self.is_strip:
            chords = QRectF(0.0, bars_height, width, float(RULER_CHORDS_HEIGHT))
            batch.add_rect(0.0, chords.y(), width, chords.height(), theme.BACKGROUND)
            self._add_chord_names(self.chords, chords, now, self._chord, has_cells=True, batch=batch)
            batch.add_rect(0.0, chords.y(), width, 1.0, theme.BORDER)
        batch.add_rect(0.0, self.ruler_height() - 1.0, width, 1.0, theme.BORDER)

    def _add_bars(self, batch: QuadBatch, rect: QRectF) -> None:
        start, end = self._visible_window(margin=2.0)
        inset = 4.0 if self.is_strip else 2.0
        baseline = self._centered_baseline(self._bars, rect.height() / 2 - (0.0 if self.is_strip else 1.0))
        last_label = -np.inf
        visible = np.flatnonzero((self.measure_times >= start) & (self.measure_times <= end))
        xs = np.round((self.measure_times[visible] - self.time_view.start) / self.time_view.shown_seconds()
                      * self.width()) + 0.5
        lines = np.column_stack([xs, np.full(len(xs), rect.y() + inset), np.ones(len(xs)),
                                 np.full(len(xs), rect.height() - inset)])
        batch.add_shapes(lines, premultiplied(RULER_MEASURE_LINE))
        for position, x in zip(visible.tolist(), xs.tolist(), strict=False):
            if x - last_label > MIN_LABEL_SPACING:
                number = int(self.measure_numbers[position]) if position < len(self.measure_numbers) else position + 1
                self._text(self._bars, str(number), x + 4.0, baseline, theme.TEXT_MUTED)
                last_label = x

    def _add_time_marks(self, batch: QuadBatch, rect: QRectF) -> None:
        """Sin compases, la regla marca el tiempo cada tantos segundos como entren con su rótulo."""
        seconds_per_pixel = self.time_view.shown_seconds() / max(1.0, rect.width())
        step = next((step for step in TIME_LABEL_STEPS if step / seconds_per_pixel >= TIME_LABEL_SPACING),
                    TIME_LABEL_STEPS[-1])
        start, end = self._visible_window()
        baseline = self._centered_baseline(self._bars, rect.height() / 2)
        for mark in np.arange(np.ceil(start / step) * step, end + step, step):
            x = round(self.x_of(float(mark))) + 0.5
            batch.add_rect(x, rect.height() - 6.0, 1.0, 6.0, theme.BORDER_STRONG)
            total = int(mark)
            self._text(self._bars, f"{total // 60}:{total % 60:02d}", x + 4.0, baseline, theme.TEXT_FAINT)

    def _add_loop_handles(self, batch: QuadBatch, rect: QRectF) -> None:
        loop = self._shown_loop()
        if loop is None:
            return
        baseline = self._centered_baseline(self._small_bold, rect.y() + 3.0 + HANDLE_SIZE / 2)
        for label, time, is_start in (("A", loop[0], True), ("B", loop[1], False)):
            x = self.x_of(time)
            if x < -10 or x > rect.width() + 10:
                continue
            left = x if is_start else x - HANDLE_SIZE
            batch.add_rect(left, rect.y() + 3.0, HANDLE_SIZE, HANDLE_SIZE, theme.ACCENT, radius=3.0)
            self._text(self._small_bold, label, left + 4.0, baseline, HANDLE_TEXT)

    def _shown_loop(self) -> tuple[float, float] | None:
        drag = self._loop_drag
        if drag is not None and drag.is_moved:
            return drag.loop_start, drag.loop_end
        return self.loop

    # Interacción -----------------------------------------------------------------------------------------------

    def button_at(self, point: QPointF) -> str:
        """La pista del botón Transcribir o Reintentar bajo el punto, vacío si no hay."""
        for rect, track in self._buttons:
            if rect.contains(point):
                return track
        return ""

    def button_rects(self) -> list[tuple[QRectF, str]]:
        """Los botones dibujados en el último cuadro (para las pruebas y la accesibilidad)."""
        return list(self._buttons)

    def _is_in_chord_row(self, y: float) -> bool:
        return not self.is_strip and bool(self.chords) and RULER_BARS_HEIGHT <= y < self.ruler_height()

    def _loop_part_at(self, x: float) -> str:
        if self.loop is None:
            return ""
        start_x, end_x = self.x_of(self.loop[0]), self.x_of(self.loop[1])
        if abs(x - start_x) < HANDLE_GRAB:
            return "start"
        if abs(x - end_x) < HANDLE_GRAB:
            return "end"
        if start_x < x < end_x:
            return "move"
        return ""

    def _snapped(self, time: float, modifiers: Qt.KeyboardModifier) -> float:
        duration = self.time_view.duration
        time = min(max(0.0, time), duration)
        if modifiers & Qt.KeyboardModifier.AltModifier:
            return time
        return snap_to_measure(time, self.measure_times)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        point = event.position()
        track = self.button_at(point)
        if track:
            self.transcribe_requested.emit(track)
            return
        if point.y() < self.ruler_height():
            time = self.time_at(point.x())
            if self._is_in_chord_row(point.y()):
                chord = next((chord for chord in self.chords if chord.start <= time < chord.end), None)
                self.seek_requested.emit(chord.start if chord is not None else time)
                return
            kind = self._loop_part_at(point.x()) or "new"
            start, end = self.loop if self.loop is not None else (time, time)
            self._loop_drag = _LoopDrag(kind, point.x(), time, start, end)
            return
        self._pan_drag = _PanDrag(point.x(), point.y(), self.time_view.start)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        point = event.position()
        if self._loop_drag is not None:
            self._drag_loop(self._loop_drag, point.x(), event.modifiers())
            return
        if self._pan_drag is not None:
            drag = self._pan_drag
            if abs(point.x() - drag.origin_x) > DRAG_THRESHOLD:
                drag.is_moved = True
            if drag.is_moved:
                seconds_per_pixel = self.time_view.shown_seconds() / max(1, self.width())
                self.time_view.start = self.time_view.clamp_start(
                    drag.view_start - (point.x() - drag.origin_x) * seconds_per_pixel)
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                self.view_changed.emit()
                self.update()
            return
        self.setCursor(self._cursor_at(point))

    def _cursor_at(self, point: QPointF) -> Qt.CursorShape:
        if self.button_at(point):
            return Qt.CursorShape.PointingHandCursor
        if point.y() >= self.ruler_height():
            return Qt.CursorShape.PointingHandCursor if self.is_strip else Qt.CursorShape.ArrowCursor
        if self._is_in_chord_row(point.y()):
            return Qt.CursorShape.PointingHandCursor
        part = self._loop_part_at(point.x())
        if part in ("start", "end"):
            return Qt.CursorShape.SizeHorCursor
        return Qt.CursorShape.OpenHandCursor if part == "move" else Qt.CursorShape.CrossCursor

    def _drag_loop(self, drag: _LoopDrag, x: float, modifiers: Qt.KeyboardModifier) -> None:
        if not drag.is_moved and abs(x - drag.origin_x) < DRAG_THRESHOLD:
            return
        drag.is_moved = True
        time = self._snapped(self.time_at(x), modifiers)
        loop = self.loop
        if drag.kind == "start" and loop is not None:
            drag.loop_start, drag.loop_end = min(time, loop[1] - MIN_LOOP_SECONDS), loop[1]
        elif drag.kind == "end" and loop is not None:
            drag.loop_start, drag.loop_end = loop[0], max(time, loop[0] + MIN_LOOP_SECONDS)
        elif drag.kind == "move" and loop is not None:
            length = loop[1] - loop[0]
            start = self._snapped(loop[0] + self.time_at(x) - drag.origin_time, modifiers)
            start = min(max(0.0, start), max(0.0, self.time_view.duration - length))
            drag.loop_start, drag.loop_end = start, start + length
        else:
            origin = self._snapped(drag.origin_time, modifiers)
            drag.loop_start, drag.loop_end = min(origin, time), max(origin, time)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        point = event.position()
        loop_drag, self._loop_drag = self._loop_drag, None
        if loop_drag is not None:
            self._drag_loop(loop_drag, point.x(), event.modifiers())
            if loop_drag.is_moved and loop_drag.loop_end - loop_drag.loop_start >= MIN_LOOP_SECONDS:
                self.loop_requested.emit(loop_drag.loop_start, loop_drag.loop_end)
            elif not loop_drag.is_moved and loop_drag.kind in ("new", "move"):
                self.seek_requested.emit(self.time_at(point.x()))
            self.update()
            return
        pan_drag, self._pan_drag = self._pan_drag, None
        if pan_drag is None:
            return
        self.setCursor(self._cursor_at(point))
        if pan_drag.is_moved:
            return
        position = self.lane_at(pan_drag.origin_y)
        track = self.lanes[position].track if position >= 0 else ""
        if self.is_strip:
            if track:
                self.open_requested.emit(track)
            return
        if track and track != self.selected_track:
            self.selected_track = track
            self.selection_changed.emit(track)
        self.seek_requested.emit(self.time_at(pan_drag.origin_x))

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self.is_strip:
            return
        point = event.position()
        if self.button_at(point):
            return
        position = self.lane_at(point.y())
        if position >= 0:
            self.open_requested.emit(self.lanes[position].track)

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.pixelDelta()
        angle = event.angleDelta()
        vertical = delta.y() if not delta.isNull() else angle.y() / 120 * WHEEL_STEP_PIXELS
        horizontal = delta.x() if not delta.isNull() else angle.x() / 120 * WHEEL_STEP_PIXELS
        modifiers = event.modifiers()
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            self.zoom(float(np.exp(angle.y() * WHEEL_ZOOM_RATE)), event.position().x())
        elif modifiers & Qt.KeyboardModifier.ShiftModifier or abs(horizontal) > abs(vertical):
            pixels = vertical if modifiers & Qt.KeyboardModifier.ShiftModifier else horizontal
            self.pan(-pixels * self.time_view.shown_seconds() / max(1, self.width()))
        else:
            self.set_scroll(self.scroll_y - vertical)
        event.accept()

