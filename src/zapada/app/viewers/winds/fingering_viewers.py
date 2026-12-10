"""Visores de vientos y fuelle (F9b): Llaves (saxos y demás maderas, VIS-14, VIS-24), Pistones (trompeta y demás
metales de pistones, VIS-15, VIS-24), Vara (trombones, VIS-20), Armónica (VIS-22) y Bandoneón (VIS-23).

Cada visor es una escena del motor de F6: arriba el panel con la nota grande y el diagrama del instrumento con lo que
se aprieta encendido (`fingering_diagrams`, `FingeringPanel`), abajo el carril de tiempo que pasa por el cabezal
(`time_lane`: `ChipLane` en los vientos, `TimeLane` en los de botones). El panel cambia solo con la nota, así que se
pinta con QPainter en una imagen que se sube a la GPU una vez por nota; el carril son rectángulos de un `QuadBatch`,
como la tablatura (PERF-06). Una sección partida en líneas (ronda 11) apila un panel por línea a la izquierda y un
renglón del carril por línea a la derecha. La misma escena se dibuja fuera de pantalla, dado un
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
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QWheelEvent
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QSizePolicy, QWidget

from zapada.app.player.clock import PlaybackClock
from zapada.app.ui import theme
from zapada.app.ui.controls import ChipButton, FittedComboBox, SegmentedControl
from zapada.app.ui.data_names import instrument_name, relabel_combo
from zapada.app.ui.gpu import LAYER_FORMAT, QuadBatch, RhiCanvas
from zapada.app.ui.live_text import bind_call, bind_tooltip, on_language_change, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.viewers.roll_lane import FALLING, RollLane, RollNotes, build_roll_lane_notes, line_shades
from zapada.app.viewers.time_lane import ChipLane, LaneNotes, LaneRow, TimeLane
from zapada.app.viewers.viewer_engine import OffscreenSurface, RollLaneScene
from zapada.app.viewers.winds.approach_rings import ApproachRings, RingTargets
from zapada.app.viewers.winds.button_tablature import build_lane_notes, build_ring_targets
from zapada.app.viewers.winds.fingering_diagrams import (
    PanelContext,
    button_places,
    harmonica_text,
    paint_panel,
    valves_text,
)
from zapada.app.viewers.winds.fingering_lines import (
    BANDONEON_VIEWER,
    BUTTON_ACCORDION_VIEWER,
    BUTTON_VIEWERS,
    FINGERING_VIEWERS,
    HARMONICA_VIEWER,
    OPTION_INSTRUMENT,
    OPTION_KEY,
    OPTION_PITCH,
    OPTION_RINGS,
    OPTION_ROWS,
    OPTION_SYSTEM,
    PITCH_CONCERT,
    PITCH_MODES,
    PITCH_WRITTEN,
    RINGS_ON,
    SLIDE_VIEWER,
    VALVES_VIEWER,
    WOODWIND_VIEWER,
    BandoneonStep,
    BrassStep,
    ButtonAccordionStep,
    FingeringLine,
    WoodwindStep,
    build_bandoneon_line,
    build_brass_line,
    build_button_accordion_line,
    build_harmonica_line,
    build_woodwind_line,
    resolve_instrument,
    sounding_melody,
    suggest_key,
    viewer_instruments,
)
from zapada.app.work.view_state import NOTES_OPTION
from zapada.instruments import button_accordion
from zapada.instruments.harmonica import KEY_NAMES
from zapada.instruments.notes import format_note

DEFAULT_WINDOW_SECONDS = 6.0
MIN_WINDOW_SECONDS = 2.0
MAX_WINDOW_SECONDS = 20.0
ZOOM_FACTOR = 0.85
# Sin nota sonando, el panel muestra (tenue) la que viene si empieza dentro de este tiempo: para preparar los dedos.
NEXT_PREVIEW_SECONDS = 1.5
PANEL_CACHE_SIZE = 48
# Con una sección en líneas: la parte del ancho para los paneles y su proporción máxima (ancho sobre alto).
STACKED_PANEL_SHARE = 0.42
STACKED_PANEL_ASPECT = 2.4
# Falling con líneas: lo que se le deja a cada panel apilado y lo mínimo del rollo de arriba.
FALLING_ROW_BAND = 96.0
FALLING_MIN_ROLL = 110.0
FALLING_PANEL_WIDTH = 340.0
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


def panel_state(viewer: str, line: FingeringLine, seconds: float) -> tuple[object, bool]:
    """(paso que muestra el panel, si es el que viene): el que suena; si no suena nada, el próximo si está cerca."""
    if viewer in BUTTON_VIEWERS:
        sounding = line.sounding_notes(seconds)
        if sounding:
            latest = max(step for step, _ in sounding)
            notes = tuple(line.steps[step].notes[position] for step, position in sorted(sounding))
            if viewer == BANDONEON_VIEWER:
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


@dataclass(frozen=True)
class FingeringRow:
    """Una línea mostrada en el visor (Trompeta 2) o la parte entera (sin nombre): su nombre, su línea y su contexto."""

    name: str
    line: FingeringLine
    context: PanelContext


def build_chip_lane_notes(viewer: str, rows: tuple[FingeringRow, ...]) -> LaneNotes:
    """Las fichas del carril de los vientos: un renglón por fila, y por paso su rótulo y su color."""
    indexes, starts, ends, labels, colors = [], [], [], [], []
    for row_index, row in enumerate(rows):
        for position, step in enumerate(row.line.steps):
            indexes.append(row_index)
            starts.append(float(row.line.starts[position]))
            ends.append(float(row.line.ends[position]))
            labels.append(lane_label(viewer, row.context, step))
            colors.append(QColor(lane_color(row.context, step)).rgba())
    return LaneNotes(tuple(LaneRow(row.name, 0, position) for position, row in enumerate(rows)),
                     np.array(indexes, dtype=np.int32), np.array(starts, dtype=np.float64),
                     np.array(ends, dtype=np.float64), tuple(labels), tuple(colors))


def build_fingering_roll_notes(viewer: str, rows: tuple[FingeringRow, ...]) -> RollNotes:
    """Las notas de la parte para el rollo: una línea por fila (un tono del color de la parte cada una), con la altura
    que suena de cada nota; los acordes de los visores de botones aportan una nota por botón."""
    starts, ends, pitches, lines = [], [], [], []
    for row_index, row in enumerate(rows):
        line = row.line
        if viewer in BUTTON_VIEWERS:
            notes = [note for step in line.steps for note in step.notes]
            starts.extend(line.note_starts)
            ends.extend(line.note_ends)
            pitches.extend(note.sounding for note in notes)
            lines.extend([row_index] * len(notes))
        else:
            starts.extend(line.starts)
            ends.extend(line.ends)
            pitches.extend(step.sounding for step in line.steps)
            lines.extend([row_index] * len(line.steps))
    tones = line_shades(rows[0].context.note_color, len(rows)) if rows else ()
    return build_roll_lane_notes(starts, ends, pitches, lines, tones)


class FingeringPanel:
    """El panel del instrumento de una línea (la nota grande y el diagrama con lo que se aprieta): cambia solo con la
    nota, así que se pinta con QPainter en una imagen por paso y tamaño, guardada en caché."""

    def __init__(self, key: str) -> None:
        self.key = key
        self.version = 0
        self._cache: OrderedDict[tuple, QImage] = OrderedDict()
        self._shown: tuple | None = None
        self._image = QImage()

    def clear(self) -> None:
        self._cache.clear()

    def image(self, viewer: str, line: FingeringLine, context: PanelContext, width: int, height: int, ratio: float,
              seconds: float) -> QImage:
        """El panel del instante `seconds`: de la caché si ya se pintó ese paso en ese tamaño."""
        step, is_next = panel_state(viewer, line, seconds)
        key = (step, is_next, width, height, ratio, context, QLocale().name(), theme.revision())
        if key == self._shown:
            return self._image
        image = self._cache.get(key)
        if image is None:
            image = QImage(max(1, round(width * ratio)), max(1, round(height * ratio)), LAYER_FORMAT)
            image.setDevicePixelRatio(ratio)
            image.fill(theme.BACKGROUND)
            painter = QPainter(image)
            paint_panel(painter, QRectF(0, 0, width, height), context, step, is_next)
            painter.end()
            self._cache[key] = image
            if len(self._cache) > PANEL_CACHE_SIZE:
                self._cache.popitem(last=False)
        else:
            self._cache.move_to_end(key)
        self._shown = key
        self._image = image
        self.version += 1
        return image

    def paint(self, batch: QuadBatch, renderer, rect: QRectF, viewer: str, line: FingeringLine,
              context: PanelContext, ratio: float, seconds: float) -> None:
        if rect.width() < 1 or rect.height() < 1:
            return
        image = self.image(viewer, line, context, round(rect.width()), round(rect.height()), ratio, seconds)
        renderer.set_image(self.key, image, self.version)
        batch.add_image(self.key, rect.left(), rect.top(), round(rect.width()), round(rect.height()))


class FingeringScene(RollLaneScene):
    """Un visor de digitación: el panel del instrumento (`FingeringPanel`) y su carril de tiempo (`time_lane`, con la
    interfaz de `TimeLane`), que van aparte para poder cambiar el carril sin tocar el panel. Con una sección partida
    en líneas, un panel por línea a la izquierda (la más aguda arriba) y un renglón del carril por línea a la
    derecha. No es un widget: usa width(), height(), devicePixelRatioF() y update() de su superficie (el widget QRhi
    o la superficie fuera de pantalla)."""

    def _init_fingering(self, viewer: str, clock: PlaybackClock) -> None:
        self.viewer = viewer
        self.clock = clock
        self.line = FingeringLine()
        self.context: PanelContext | None = None
        self.rows: tuple[FingeringRow, ...] = ()
        self.window_seconds = DEFAULT_WINDOW_SECONDS
        self.has_buttons = viewer in BUTTON_VIEWERS
        self.time_lane = TimeLane(viewer) if self.has_buttons else ChipLane(viewer)
        self.roll_lane = RollLane(viewer)
        self.notes_mode = ""
        self._panels = [FingeringPanel(f"{viewer}.panel")]
        self.rings = ApproachRings(viewer) if self.has_buttons else None
        self.ring_targets = RingTargets()
        self.show_rings = False
        self._places: dict[tuple, tuple] = {}
        self._places_key: tuple | None = None

    def set_line(self, line: FingeringLine, context: PanelContext, show_rings: bool = False) -> None:
        self.line = line
        if context != self.context:
            for panel in self._panels:
                panel.clear()
        self.context = context
        self.show_rings = show_rings and self.has_buttons
        if self.has_buttons:
            self.ring_targets = build_ring_targets(self.viewer, line, context)
        self._refresh_lane()
        self.update()

    def set_rows(self, rows: tuple[FingeringRow, ...]) -> None:
        """Las líneas de la sección, apiladas en lugar de la línea de la sección (vacío: la línea de la sección).
        Los visores de botones no apilan: ninguna de sus fichas es de una sección."""
        self.rows = () if self.has_buttons else tuple(rows)
        while len(self._panels) < len(self.rows):
            self._panels.append(FingeringPanel(f"{self.viewer}.panel.{len(self._panels)}"))
        self._refresh_lane()
        self.update()

    def shown_rows(self) -> tuple[FingeringRow, ...]:
        """Lo que se dibuja: las líneas apiladas o, si no hay, la parte entera."""
        if self.rows:
            return self.rows
        return (FingeringRow("", self.line, self.context),) if self.context is not None else ()

    @property
    def lane(self) -> TimeLane | ChipLane | RollLane:
        """El carril que se ve: el propio del visor o, con Scroll o Falling elegido, el rollo."""
        return self.roll_lane if self.notes_mode else self.time_lane

    def _refresh_lane(self) -> None:
        if self.has_buttons:
            self.time_lane.set_notes(build_lane_notes(self.viewer, self.line, self.context))
        else:
            self.time_lane.set_notes(build_chip_lane_notes(self.viewer, self.shown_rows()))
        self.roll_lane.set_notes(build_fingering_roll_notes(self.viewer, self.shown_rows()))

    def set_window_seconds(self, seconds: float) -> None:
        self.window_seconds = max(MIN_WINDOW_SECONDS, min(MAX_WINDOW_SECONDS, seconds))
        self.update()

    def zoom(self, steps: float) -> None:
        """Más pasos, menos segundos en el carril (más cerca)."""
        self.set_window_seconds(self.window_seconds * (ZOOM_FACTOR ** steps))

    def clear_color(self) -> QColor:
        return QColor(theme.BACKGROUND)

    def lane_height(self) -> float:
        return self.lane.preferred_height(self.height())

    def is_falling(self) -> bool:
        return self.notes_mode == FALLING

    def _stacked_panel_width(self, band: float | None = None) -> float:
        band = float(self.height()) / len(self.rows) if band is None else band
        return min(float(self.width()) * STACKED_PANEL_SHARE, band * STACKED_PANEL_ASPECT)

    def layout(self) -> list[tuple[QRectF, QRectF]]:
        """(panel, renglón del carril) de cada fila: 1 fila con el panel arriba y el carril abajo; con líneas, una
        franja por línea con el panel a la izquierda y su renglón del carril a la derecha."""
        width, height = float(self.width()), float(self.height())
        if self.is_falling():
            # El rollo cae hacia los paneles: arriba el rollo y abajo el panel (o los paneles apilados).
            roll = min(self.lane_height(), height)
            if self.rows:
                roll = max(FALLING_MIN_ROLL, min(roll, height - len(self.rows) * FALLING_ROW_BAND))
            roll_rect = QRectF(0.0, 0.0, width, roll)
            if not self.rows:
                return [(QRectF(0.0, roll, width, height - roll), roll_rect)]
            band = (height - roll) / len(self.rows)
            panel_width = min(float(self.width()) * STACKED_PANEL_SHARE, FALLING_PANEL_WIDTH)
            return [(QRectF(0.0, roll + row * band, panel_width, band), roll_rect) for row in range(len(self.rows))]
        if not self.rows:
            lane = min(self.lane_height(), height)
            return [(QRectF(0.0, 0.0, width, height - lane), QRectF(0.0, height - lane, width, lane))]
        band = height / len(self.rows)
        panel_width = self._stacked_panel_width()
        return [(QRectF(0.0, row * band, panel_width, band),
                 QRectF(panel_width, row * band, width - panel_width, band)) for row in range(len(self.rows))]

    def lane_rect(self) -> QRectF:
        """Todo el carril: abajo con 1 fila; a la derecha de los paneles con líneas apiladas."""
        if not self.rows or self.is_falling():
            return self.layout()[0][1]
        panel_width = self._stacked_panel_width()
        return QRectF(panel_width, 0.0, float(self.width()) - panel_width, float(self.height()))

    def panel_state(self, seconds: float) -> tuple[object, bool]:
        return panel_state(self.viewer, self.line, seconds)

    def time_at_point(self, x: float, y: float) -> float:
        """El tiempo de un punto del carril: por x, o por y con la cascada."""
        if self.notes_mode:
            return self.roll_lane.time_at_point(x, y, self.lane_rect(), self.clock.now(), self.window_seconds)
        return self.time_lane.time_at_x(x, self.lane_rect(), self.clock.now(), self.window_seconds)

    def is_on_lane(self, x: float, y: float) -> bool:
        return self.lane_rect().contains(x, y)

    def paint_scene(self, batch: QuadBatch, renderer) -> None:
        ratio = self.devicePixelRatioF()
        now = self.clock.now()
        layout = self.layout()
        for position, (row, (panel_rect, _lane)) in enumerate(zip(self.shown_rows(), layout, strict=False)):
            self._panels[position].paint(batch, renderer, panel_rect, self.viewer, row.line, row.context, ratio, now)
        panel_rect = layout[0][0]
        if self.show_rings and self.context is not None and panel_rect.height() >= 1:
            self.rings.paint(batch, renderer, self.ring_targets,
                             self._button_places(panel_rect.width(), panel_rect.height()), now)
        self.lane.paint(batch, renderer, self.lane_rect(), now, self.window_seconds, ratio)

    def _button_places(self, width: float, panel_height: float) -> dict[tuple, tuple]:
        key = (self.context, round(width), round(panel_height))
        if key != self._places_key:
            self._places = button_places(self.context, QRectF(0.0, 0.0, round(width), round(panel_height)))
            self._places_key = key
        return self._places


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
        if self.is_on_lane(event.position().x(), event.position().y()):
            self.seek_requested.emit(max(0.0, self.time_at_point(event.position().x(), event.position().y())))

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
        self._options = {viewer: {name: value for name, value in values.items() if value and name != NOTES_OPTION}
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

    def apply(self, viewer: str, index, part_instrument: str, transpose: int, color: QColor,
              lines: tuple[tuple[str, object], ...] = ()) -> None:
        """Arma la línea del visor con las notas de la parte (`index`, un HandNoteIndex o None) y, si la parte es una
        sección partida, una fila por línea (`lines`: nombre y notas de cada una, la más aguda primero), leídas con
        la ficha y la tonalidad de la sección; solo si cambiaron las notas, la ficha, las opciones, la transposición
        o el color."""
        options = self._options.get(viewer, {})
        key = (id(index), None if index is None else len(index.starts), part_instrument, transpose,
               tuple(sorted(options.items())), color.rgba(),
               tuple((name, id(notes), None if notes is None else len(notes.starts)) for name, notes in lines))
        if self._applied.get(viewer) == key:
            return
        self._applied[viewer] = key
        built = build_fingering(viewer, index, part_instrument, options, transpose, color)
        context, line = built.context, built.line
        self.canvases[viewer].set_line(line, context, built.show_rings)
        rows = []
        for name, notes in lines:
            line_options = {**options, OPTION_INSTRUMENT: context.instrument.id, OPTION_KEY: context.key_name}
            line_built = build_fingering(viewer, notes, part_instrument, line_options, transpose, color)
            rows.append(FingeringRow(name, line_built.line, line_built.context))
        self.canvases[viewer].set_rows(tuple(rows))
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
