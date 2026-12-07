"""Visores de vientos y fuelle (F9b): Llaves (saxos y demás maderas, VIS-14, VIS-24), Pistones (trompeta y demás
metales de pistones, VIS-15, VIS-24), Vara (trombones, VIS-20), Armónica (VIS-22) y Bandoneón (VIS-23).

Cada visor es una escena del motor de F6: arriba el panel con la nota grande y el diagrama del instrumento con lo que
se aprieta encendido (`fingering_diagrams`), abajo el carril de notas que pasa por el cabezal. El panel cambia solo
con la nota, así que se pinta con QPainter en una imagen que se sube a la GPU una vez por nota; el carril son
rectángulos de un `QuadBatch`, como la tablatura (PERF-06). La misma escena se dibuja fuera de pantalla, dado un
tiempo (`OffscreenFingering`), para la exportación de video.

`FingeringViewers` reúne los 5: sus widgets y opciones (la ficha con la que se lee la parte, Escrita o Altura real y la
tonalidad de la armónica, guardadas por obra en view.json), arma la línea de digitación de cada uno
(`fingering_lines`) y el aviso de su barra.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QLocale, QObject, QRectF, QSize, Signal
from PySide6.QtGui import QColor, QFont, QImage, QMouseEvent, QPainter, QWheelEvent
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QSizePolicy, QWidget

from zapada.app import theme
from zapada.app.clock import PlaybackClock
from zapada.app.data_names import instrument_name, relabel_combo
from zapada.app.controls import ChipButton, FittedComboBox, SegmentedControl
from zapada.app.approach_rings import ApproachRings, RingTargets
from zapada.app.button_tablature import build_lane_notes, build_ring_targets
from zapada.app.fingering_diagrams import (
    PanelContext, button_places, direction_color, harmonica_text, paint_panel, valves_text,
)
from zapada.app.fingering_lines import (
    BANDONEON_VIEWER, BUTTON_ACCORDION_VIEWER, BUTTON_VIEWERS, FINGERING_VIEWERS, HARMONICA_VIEWER, OPTION_INSTRUMENT,
    OPTION_KEY, OPTION_PITCH, OPTION_RINGS, OPTION_ROWS, OPTION_SYSTEM, PITCH_CONCERT, PITCH_MODES, PITCH_WRITTEN,
    RINGS_ON, SLIDE_VIEWER, VALVES_VIEWER, WOODWIND_VIEWER, BandoneonStep, BrassStep, ButtonAccordionStep,
    FingeringLine, HarmonicaStep, WoodwindStep, build_bandoneon_line, build_brass_line, build_button_accordion_line,
    build_harmonica_line, build_woodwind_line, resolve_instrument, sounding_melody, suggest_key, viewer_instruments,
)
from zapada.app.gpu import LAYER_FORMAT, QuadBatch, RhiCanvas, TextAtlas, premultiplied
from zapada.app.time_lane import TimeLane
from zapada.app.live_text import bind_call, bind_tooltip, on_language_change, translate
from zapada.app.piano_roll import window_bounds
from zapada.app.reset_default import enable_reset_on_right_click
from zapada.app.viewer_engine import OffscreenSurface
from zapada.instruments import button_accordion
from zapada.instruments.harmonica import KEY_NAMES
from zapada.instruments.notes import format_note

DEFAULT_WINDOW_SECONDS = 6.0
MIN_WINDOW_SECONDS = 2.0
MAX_WINDOW_SECONDS = 20.0
ZOOM_FACTOR = 0.85
# Sin nota sonando, el panel muestra (tenue) la que viene si empieza dentro de este tiempo: para preparar los dedos.
NEXT_PREVIEW_SECONDS = 1.5
LANE_MIN_HEIGHT = 44.0
LANE_MAX_HEIGHT = 72.0
LANE_FRACTION = 0.22
CHIP_HEIGHT = 22.0
CHIP_PADDING = 6.0
TRAIL_THICKNESS = 4.0
PANEL_CACHE_SIZE = 48
# Visores que transponen y tienen la opción Escrita o Altura real.
PITCH_MODE_VIEWERS = (WOODWIND_VIEWER, VALVES_VIEWER)


def lane_label(viewer: str, context: PanelContext, step) -> str:
    """El texto del carril: la nota en las maderas, los pistones, la posición, el agujero o las notas del acorde."""
    if isinstance(step, WoodwindStep):
        midi = step.shown if context.pitch_mode == PITCH_CONCERT else step.written
        doubt = "?" if step.fingering is not None and step.fingering.is_doubtful else ""
        return format_note(midi) + doubt
    if isinstance(step, BrassStep):
        if step.fingering is None:
            return "?"
        return str(step.fingering.slide_position) if viewer == SLIDE_VIEWER else valves_text(step.fingering)
    return harmonica_text(step.option) if step.option is not None else "?"


def lane_color(context: PanelContext, step) -> QColor:
    if not step.is_covered:
        return theme.TEXT_FAINT
    return context.note_color


class FingeringScene:
    """Panel y carril de un visor de digitación. No es un widget: usa width(), height(), devicePixelRatioF() y
    update() de su superficie (el widget QRhi o la superficie fuera de pantalla)."""

    def _init_fingering(self, viewer: str, clock: PlaybackClock) -> None:
        self.viewer = viewer
        self.clock = clock
        self.line = FingeringLine()
        self.context: PanelContext | None = None
        self.window_seconds = DEFAULT_WINDOW_SECONDS
        font = QFont()
        font.setPixelSize(12)
        font.setBold(True)
        self._labels = TextAtlas(font, f"{viewer}.lane")
        self._panel_key = f"{viewer}.panel"
        self._panels: OrderedDict[tuple, QImage] = OrderedDict()
        self._shown_panel: tuple | None = None
        self._panel_image = QImage()
        self._panel_version = 0
        self.has_buttons = viewer in BUTTON_VIEWERS
        self.time_lane = TimeLane(viewer) if self.has_buttons else None
        self.rings = ApproachRings(viewer) if self.has_buttons else None
        self.ring_targets = RingTargets()
        self.show_rings = False
        self._places: dict[tuple, tuple] = {}
        self._places_key: tuple | None = None

    def set_line(self, line: FingeringLine, context: PanelContext, show_rings: bool = False) -> None:
        self.line = line
        if context != self.context:
            self._panels.clear()
        self.context = context
        self.show_rings = show_rings and self.has_buttons
        if self.has_buttons:
            self.time_lane.set_notes(build_lane_notes(self.viewer, line, context))
            self.ring_targets = build_ring_targets(self.viewer, line, context)
        self.update()

    def set_window_seconds(self, seconds: float) -> None:
        self.window_seconds = max(MIN_WINDOW_SECONDS, min(MAX_WINDOW_SECONDS, seconds))
        self.update()

    def zoom(self, steps: float) -> None:
        """Más pasos, menos segundos en el carril (más cerca)."""
        self.set_window_seconds(self.window_seconds * (ZOOM_FACTOR ** steps))

    def clear_color(self) -> QColor:
        return QColor(theme.BACKGROUND)

    def lane_height(self) -> float:
        if self.has_buttons:
            return self.time_lane.preferred_height(self.height())
        return min(LANE_MAX_HEIGHT, max(LANE_MIN_HEIGHT, self.height() * LANE_FRACTION))

    def lane_rect(self) -> QRectF:
        lane = min(self.lane_height(), float(self.height()))
        return QRectF(0.0, float(self.height()) - lane, float(self.width()), lane)

    def panel_state(self, seconds: float) -> tuple[object, bool]:
        """(paso que muestra el panel, si es el que viene): el que suena; si no suena nada, el próximo si está cerca."""
        line = self.line
        if self.has_buttons:
            sounding = line.sounding_notes(seconds)
            if sounding:
                latest = max(step for step, _ in sounding)
                notes = tuple(line.steps[step].notes[position] for step, position in sorted(sounding))
                if self.viewer == BANDONEON_VIEWER:
                    return BandoneonStep(notes, line.steps[latest].direction), False
                return ButtonAccordionStep(notes), False
        else:
            position = line.sounding_index(seconds)
            if position >= 0:
                return line.steps[position], False
        upcoming = line.next_index(seconds)
        if upcoming >= 0 and line.starts[upcoming] - seconds <= NEXT_PREVIEW_SECONDS:
            return line.steps[upcoming], True
        return None, False

    def panel_image(self, width: int, height: int, ratio: float, seconds: float) -> QImage:
        """El panel del instante `seconds`: de la caché si ya se pintó ese paso en ese tamaño."""
        step, is_next = self.panel_state(seconds)
        key = (step, is_next, width, height, ratio, self.context, QLocale().name())
        if key == self._shown_panel:
            return self._panel_image
        image = self._panels.get(key)
        if image is None:
            image = QImage(max(1, round(width * ratio)), max(1, round(height * ratio)), LAYER_FORMAT)
            image.setDevicePixelRatio(ratio)
            image.fill(theme.BACKGROUND)
            painter = QPainter(image)
            paint_panel(painter, QRectF(0, 0, width, height), self.context, step, is_next)
            painter.end()
            self._panels[key] = image
            if len(self._panels) > PANEL_CACHE_SIZE:
                self._panels.popitem(last=False)
        else:
            self._panels.move_to_end(key)
        self._shown_panel = key
        self._panel_image = image
        self._panel_version += 1
        return image

    def time_at_x(self, x: float) -> float:
        if self.has_buttons:
            return self.time_lane.time_at_x(x, self.lane_rect(), self.clock.now(), self.window_seconds)
        start, end = window_bounds(self.clock.now(), self.window_seconds)
        return start + x / max(1.0, self.width()) * (end - start)

    def paint_scene(self, batch: QuadBatch, renderer) -> None:
        ratio = self.devicePixelRatioF()
        width, height = float(self.width()), float(self.height())
        now = self.clock.now()
        lane = self.lane_height()
        panel_height = height - lane
        if self.context is not None and panel_height >= 1:
            image = self.panel_image(round(width), round(panel_height), ratio, now)
            renderer.set_image(self._panel_key, image, self._panel_version)
            batch.add_image(self._panel_key, 0.0, 0.0, round(width), round(panel_height))
            if self.show_rings:
                self.rings.paint(batch, renderer, self.ring_targets, self._button_places(width, panel_height), now)
        if self.has_buttons:
            self.time_lane.paint(batch, renderer, self.lane_rect(), now, self.window_seconds, ratio)
            return
        self._paint_lane(batch, QRectF(0.0, max(0.0, panel_height), width, min(lane, height)), now, ratio)
        self._labels.register(renderer)

    def _button_places(self, width: float, panel_height: float) -> dict[tuple, tuple]:
        key = (self.context, round(width), round(panel_height))
        if key != self._places_key:
            self._places = button_places(self.context, QRectF(0.0, 0.0, round(width), round(panel_height)))
            self._places_key = key
        return self._places

    def _paint_lane(self, batch: QuadBatch, rect: QRectF, now: float, ratio: float) -> None:
        batch.add_rect(rect.left(), rect.top(), rect.width(), rect.height(), theme.SURFACE)
        batch.add_rect(rect.left(), rect.top(), rect.width(), 1.0, theme.BORDER)
        start, end = window_bounds(now, self.window_seconds)
        seconds_to_x = rect.width() / (end - start)
        line = self.line
        center_y = rect.center().y()
        if len(line) and self.context is not None:
            visible = np.flatnonzero((line.ends >= start) & (line.starts <= end))
            for position in visible:
                step = line.steps[position]
                note_start, note_end = float(line.starts[position]), float(line.ends[position])
                x0 = rect.left() + (note_start - start) * seconds_to_x
                x1 = rect.left() + (note_end - start) * seconds_to_x
                color = QColor(lane_color(self.context, step))
                color.setAlpha(255 if note_start <= now < note_end else (170 if note_start > now else 90))
                label = lane_label(self.viewer, self.context, step)
                box_width = self._labels.entry(label, theme.ON_ACCENT, ratio).logical_width + 2 * CHIP_PADDING
                if x1 > x0 + box_width / 2:
                    trail = QColor(color)
                    trail.setAlpha(min(70, color.alpha()))
                    batch.add_rect(x0, center_y - TRAIL_THICKNESS / 2, x1 - x0, TRAIL_THICKNESS, trail,
                                   TRAIL_THICKNESS / 2)
                left = x0 - box_width / 2
                if left + box_width < rect.left() or left > rect.right():
                    continue
                batch.add_shapes(np.array([[left, center_y - CHIP_HEIGHT / 2, box_width, CHIP_HEIGHT]]),
                                 premultiplied(color), radius=5.0)
                self._labels.add_text(batch, label, left + CHIP_PADDING, center_y + 4.5, theme.ON_ACCENT, ratio)
        playhead_x = rect.left() + (now - start) * seconds_to_x
        batch.add_rect(playhead_x - 1.0, rect.top(), 2.0, rect.height(), theme.DANGER)


class FingeringCanvas(FingeringScene, RhiCanvas):
    """Un visor de digitación en su widget QRhi: clic en el carril para buscar, rueda para el zoom del carril."""

    seek_requested = Signal(float)

    def __init__(self, viewer: str, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        RhiCanvas.__init__(self, parent)
        self._init_fingering(viewer, clock)
        self.setMinimumHeight(220 if viewer in BUTTON_VIEWERS else 140)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        on_language_change(self, self.update)

    def sizeHint(self) -> QSize:
        return QSize(880, 260)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.position().y() >= self.height() - self.lane_height():
            self.seek_requested.emit(max(0.0, self.time_at_x(event.position().x())))

    def wheelEvent(self, event: QWheelEvent) -> None:
        steps = event.angleDelta().y() / 120
        if steps:
            self.zoom(steps)


class OffscreenFingering(FingeringScene, OffscreenSurface):
    """Un visor de digitación fuera de pantalla (motor de visores, exportación de video)."""

    def __init__(self, viewer: str) -> None:
        self._init_offscreen()
        self._init_fingering(viewer, self.offscreen_clock)


class FingeringOptions(QWidget):
    """Opciones de un visor de digitación en su barra: la ficha con la que se lee (si hay más de una), Escrita o
    Altura real (maderas y pistones) y la tonalidad de la armónica. Clic derecho vuelve cada una a su valor por
    omisión: la ficha de la parte (o la sugerida), Escrita y la tonalidad sugerida."""

    option_chosen = Signal(str, str)

    def __init__(self, viewer: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.viewer = viewer
        self._suggested_key = KEY_NAMES[0]
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        self.instrument_combo = FittedComboBox()
        bind_tooltip(self.instrument_combo, lambda: translate("FingeringViewers", "Instrument the part is read on"))
        for instrument in viewer_instruments(viewer):
            self.instrument_combo.addItem(instrument.name, instrument.id)
        relabel_combo(self, self.instrument_combo, instrument_name)
        self.instrument_combo.activated.connect(
            lambda index: self.option_chosen.emit(OPTION_INSTRUMENT, self.instrument_combo.itemData(index)))
        enable_reset_on_right_click(self.instrument_combo, lambda: self.option_chosen.emit(OPTION_INSTRUMENT, ""),
                                    lambda: translate("FingeringViewers", "the instrument of the part"))
        layout.addWidget(self.instrument_combo)
        self.instrument_combo.setVisible(self.instrument_combo.count() > 1)
        self.pitch_mode: SegmentedControl | None = None
        if viewer in PITCH_MODE_VIEWERS:
            self.pitch_mode = SegmentedControl()
            self.pitch_mode.add_option(PITCH_WRITTEN, lambda: translate("FingeringViewers", "Written"),
                                       lambda: translate("FingeringViewers", "Show the note as written for this "
                                                                             "instrument"))
            self.pitch_mode.add_option(PITCH_CONCERT, lambda: translate("FingeringViewers", "Concert"),
                                       lambda: translate("FingeringViewers", "Show the note as it sounds"))
            self.pitch_mode.selected.connect(lambda mode: self.option_chosen.emit(OPTION_PITCH, mode))
            enable_reset_on_right_click(self.pitch_mode, lambda: self.option_chosen.emit(OPTION_PITCH, ""),
                                        lambda: translate("FingeringViewers", "Written"))
            layout.addWidget(self.pitch_mode)
        self.system_control: SegmentedControl | None = None
        self.rows_control: SegmentedControl | None = None
        if viewer == BUTTON_ACCORDION_VIEWER:
            self.system_control = SegmentedControl()
            for system in button_accordion.SYSTEMS:
                self.system_control.add_option(
                    system, lambda system=system: translate("FingeringViewers", "System {system}").format(
                        system=system),
                    lambda system=system: translate("FingeringViewers", "Layout of the buttons: system {system}"
                                                    ).format(system=system))
            self.system_control.selected.connect(lambda system: self.option_chosen.emit(OPTION_SYSTEM, system))
            enable_reset_on_right_click(self.system_control, lambda: self.option_chosen.emit(OPTION_SYSTEM, ""),
                                        lambda: translate("FingeringViewers", "the button system"))
            layout.addWidget(self.system_control)
            self.rows_control = SegmentedControl()
            for rows in button_accordion.ROW_COUNTS:
                self.rows_control.add_option(
                    str(rows), lambda rows=rows: translate("FingeringViewers", "{rows} rows").format(rows=rows),
                    lambda rows=rows: translate("FingeringViewers", "Keyboard with {rows} rows of buttons").format(
                        rows=rows))
            self.rows_control.selected.connect(lambda rows: self.option_chosen.emit(OPTION_ROWS, rows))
            enable_reset_on_right_click(self.rows_control, lambda: self.option_chosen.emit(OPTION_ROWS, ""),
                                        lambda: translate("FingeringViewers", "the number of rows"))
            layout.addWidget(self.rows_control)
        self.rings_chip: ChipButton | None = None
        if viewer in BUTTON_VIEWERS:
            self.rings_chip = ChipButton(lambda: translate("FingeringViewers", "Rings"), "ph.target",
                                         lambda: translate("FingeringViewers", "Rings that shrink onto the button "
                                                                               "about to be pressed"), True)
            self.rings_chip.clicked.connect(
                lambda is_checked: self.option_chosen.emit(OPTION_RINGS, RINGS_ON if is_checked else ""))
            enable_reset_on_right_click(self.rings_chip, lambda: self.option_chosen.emit(OPTION_RINGS, ""),
                                        lambda: translate("FingeringViewers", "rings off"))
            layout.addWidget(self.rings_chip)
        self.key_combo: QComboBox | None = None
        if viewer == HARMONICA_VIEWER:
            self.key_combo = FittedComboBox()
            bind_tooltip(self.key_combo, lambda: translate("FingeringViewers", "Key of the harmonica"))
            self.key_combo.addItem("", "")
            for key_name in KEY_NAMES:
                self.key_combo.addItem(key_name, key_name)
            self.key_combo.activated.connect(
                lambda index: self.option_chosen.emit(OPTION_KEY, self.key_combo.itemData(index)))
            enable_reset_on_right_click(self.key_combo, lambda: self.option_chosen.emit(OPTION_KEY, ""),
                                        lambda: translate("FingeringViewers", "the suggested key"))
            layout.addWidget(self.key_combo)
            bind_call(self, self._apply_auto_key_text)

    def show_state(self, instrument_id: str, pitch_mode: str, key_choice: str, suggested_key: str,
                   system: str = "", row_count: int = 0, show_rings: bool = False) -> None:
        """Muestra lo que se está usando, sin emitir: la ficha, el modo de altura, la tonalidad, el sistema y las
        filas del acordeón de botones y los anillos."""
        if self.system_control is not None:
            self.system_control.set_current(system)
            self.rows_control.set_current(str(row_count))
        if self.rings_chip is not None:
            self.rings_chip.setChecked(show_rings)
        index = self.instrument_combo.findData(instrument_id)
        if index >= 0:
            self.instrument_combo.setCurrentIndex(index)
        if self.pitch_mode is not None:
            self.pitch_mode.set_current(pitch_mode)
        if self.key_combo is not None:
            self._suggested_key = suggested_key
            self._apply_auto_key_text()
            self.key_combo.setCurrentIndex(max(0, self.key_combo.findData(key_choice)))

    def _apply_auto_key_text(self) -> None:
        self.key_combo.setItemText(0, translate("FingeringViewers", "Auto ({key})").format(key=self._suggested_key))


@dataclass(frozen=True)
class FingeringBuild:
    """Lo que sale de leer una parte en un visor de digitación: la línea, el contexto del panel, la ficha resuelta y
    la tonalidad sugerida de la armónica (vacía en los demás)."""

    line: FingeringLine
    context: PanelContext
    is_suggested_instrument: bool
    suggested_key: str
    is_auto_key: bool
    show_rings: bool = False


def build_fingering(viewer: str, index, part_instrument: str, options: dict[str, str], transpose: int,
                    color: QColor) -> FingeringBuild:
    """La línea y el contexto de un visor de digitación con las notas de la parte (`index`, un HandNoteIndex o
    None), su ficha y sus opciones. Lo usan el visor en pantalla y la exportación de video (`video_frames`)."""
    if index is None:
        starts = ends = np.zeros(0)
        pitches = np.zeros(0, dtype=np.int32)
    else:
        starts, ends, pitches = index.starts, index.ends, index.pitches
    sounding = sounding_melody(starts, ends, pitches, transpose)
    resolved = resolve_instrument(viewer, part_instrument, options.get(OPTION_INSTRUMENT, ""), sounding)
    instrument = resolved.instrument
    suggested_key = suggest_key(instrument, sounding) if viewer == HARMONICA_VIEWER else ""
    system = options.get(OPTION_SYSTEM, "")
    system = system if system in button_accordion.SYSTEMS else button_accordion.DEFAULT_SYSTEM
    row_count = int(options.get(OPTION_ROWS, "0") or 0)
    row_count = row_count if row_count in button_accordion.ROW_COUNTS else button_accordion.DEFAULT_ROW_COUNT
    key_name = options.get(OPTION_KEY, "") or suggested_key
    if key_name not in KEY_NAMES:
        key_name = suggested_key or KEY_NAMES[0]
    if viewer == WOODWIND_VIEWER:
        line = build_woodwind_line(starts, ends, pitches, instrument, transpose)
    elif viewer in (VALVES_VIEWER, SLIDE_VIEWER):
        line = build_brass_line(starts, ends, pitches, instrument, transpose)
    elif viewer == HARMONICA_VIEWER:
        line = build_harmonica_line(starts, ends, pitches, instrument, key_name, transpose)
    elif viewer == BUTTON_ACCORDION_VIEWER:
        line = build_button_accordion_line(starts, ends, pitches, instrument, system, row_count, transpose)
    else:
        line = build_bandoneon_line(starts, ends, pitches, instrument, transpose)
    pitch_mode = options.get(OPTION_PITCH, "")
    pitch_mode = pitch_mode if pitch_mode in PITCH_MODES else PITCH_WRITTEN
    is_buttons = viewer == BUTTON_ACCORDION_VIEWER
    context = PanelContext(viewer, instrument, pitch_mode, key_name, color.rgba(), system if is_buttons else "",
                           row_count if is_buttons else 0)
    is_auto_key = viewer == HARMONICA_VIEWER and not options.get(OPTION_KEY) and len(sounding) > 0
    return FingeringBuild(line, context, resolved.is_suggested, suggested_key, is_auto_key,
                          options.get(OPTION_RINGS) == RINGS_ON and viewer in BUTTON_VIEWERS)


@dataclass(frozen=True)
class NoticeFacts:
    """Lo que dice la barra de un visor, guardado como datos para armar el texto en el idioma vigente."""

    suggested_instrument: str = ""
    suggested_key: str = ""
    octave_shift: int = 0
    uncovered: int = 0


class FingeringViewers(QObject):
    """Los 5 visores de digitación del escenario: widgets, opciones por obra y la línea de cada uno."""

    options_changed = Signal()

    def __init__(self, clock: PlaybackClock, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.canvases = {viewer: FingeringCanvas(viewer, clock) for viewer in FINGERING_VIEWERS}
        self.option_widgets = {viewer: FingeringOptions(viewer) for viewer in FINGERING_VIEWERS}
        self._options: dict[str, dict[str, str]] = {}
        self._applied: dict[str, tuple] = {}
        self._notices: dict[str, NoticeFacts] = {}
        for viewer, widget in self.option_widgets.items():
            widget.option_chosen.connect(lambda name, value, viewer=viewer: self.set_option(viewer, name, value))

    def options(self) -> dict[str, dict[str, str]]:
        """Las opciones elegidas (sin las de omisión) para view.json `stage.viewer_options`."""
        return {viewer: dict(values) for viewer, values in self._options.items() if values}

    def set_options(self, options: dict[str, dict[str, str]]) -> None:
        """Las opciones guardadas de la obra; las de un visor que no es de digitación se ignoran."""
        self._options = {viewer: {name: value for name, value in values.items() if value}
                         for viewer, values in options.items() if viewer in FINGERING_VIEWERS}
        self._applied.clear()

    def option(self, viewer: str, name: str) -> str:
        return self._options.get(viewer, {}).get(name, "")

    def set_option(self, viewer: str, name: str, value: str) -> None:
        values = self._options.setdefault(viewer, {})
        if value:
            values[name] = value
        else:
            values.pop(name, None)
        self._applied.pop(viewer, None)
        self.options_changed.emit()

    def apply(self, viewer: str, index, part_instrument: str, transpose: int, color: QColor) -> None:
        """Arma la línea del visor con las notas de la parte (`index`, un HandNoteIndex o None); solo si cambiaron
        las notas, la ficha, las opciones, la transposición o el color."""
        options = self._options.get(viewer, {})
        key = (id(index), None if index is None else len(index.starts), part_instrument, transpose,
               tuple(sorted(options.items())), color.rgba())
        if self._applied.get(viewer) == key:
            return
        self._applied[viewer] = key
        built = build_fingering(viewer, index, part_instrument, options, transpose, color)
        context, line = built.context, built.line
        self.canvases[viewer].set_line(line, context, built.show_rings)
        self.option_widgets[viewer].show_state(context.instrument.id, context.pitch_mode, options.get(OPTION_KEY, ""),
                                               built.suggested_key or KEY_NAMES[0], context.system,
                                               context.row_count, built.show_rings)
        self._notices[viewer] = NoticeFacts(instrument_name(context.instrument.id, context.instrument.name) if built.is_suggested_instrument else "",
                                            context.key_name if built.is_auto_key else "", line.octave_shift,
                                            line.uncovered)

    def toggle_rings(self, shown_viewers: tuple[str, ...]) -> None:
        """Enciende o apaga los anillos de los visores de botones que están en el escenario (paleta de comandos)."""
        targets = [viewer for viewer in shown_viewers if viewer in BUTTON_VIEWERS]
        is_on = not self.is_rings_on(shown_viewers)
        for viewer in targets:
            self.set_option(viewer, OPTION_RINGS, RINGS_ON if is_on else "")

    def is_rings_on(self, shown_viewers: tuple[str, ...]) -> bool:
        return any(self.option(viewer, OPTION_RINGS) == RINGS_ON for viewer in shown_viewers
                   if viewer in BUTTON_VIEWERS)

    def choose_accordion(self, name: str, value: str) -> None:
        """Elige el sistema o las filas del acordeón de botones (paleta de comandos)."""
        self.set_option(BUTTON_ACCORDION_VIEWER, OPTION_SYSTEM if name == "system" else OPTION_ROWS, value)

    def accordion_choice(self, name: str) -> str:
        """El sistema o las filas vigentes del acordeón de botones (las de omisión si no se eligió)."""
        if name == "system":
            return self.option(BUTTON_ACCORDION_VIEWER, OPTION_SYSTEM) or button_accordion.DEFAULT_SYSTEM
        return self.option(BUTTON_ACCORDION_VIEWER, OPTION_ROWS) or str(button_accordion.DEFAULT_ROW_COUNT)

    def line(self, viewer: str) -> FingeringLine:
        return self.canvases[viewer].line

    def context(self, viewer: str) -> PanelContext | None:
        return self.canvases[viewer].context

    def notice(self, viewer: str) -> str:
        """El aviso de la barra: la sugerencia (con "calculado, puede tener errores"), la octava corrida y las notas
        sin digitación."""
        facts = self._notices.get(viewer)
        if facts is None:
            return ""
        texts = []
        if facts.suggested_instrument:
            texts.append(translate("FingeringViewers", "{instrument} suggested by register (calculated, may have "
                                                       "errors)").format(instrument=facts.suggested_instrument))
        if facts.suggested_key:
            texts.append(translate("FingeringViewers", "Harmonica in {key} suggested (calculated, may have "
                                                       "errors)").format(key=facts.suggested_key))
        if facts.octave_shift:
            texts.append(translate("FingeringViewers", "Octave shift {octaves:+d}: some notes do not fit this "
                                                       "instrument").format(octaves=facts.octave_shift))
        if facts.uncovered:
            texts.append(translate("FingeringViewers", "{count} notes without a fingering").format(
                count=facts.uncovered))
        return "  ·  ".join(texts)

    def repaint(self, is_shown) -> None:
        """Repinta los visores que están en el escenario (`is_shown(viewer)`)."""
        for viewer, canvas in self.canvases.items():
            if is_shown(viewer):
                canvas.update()
