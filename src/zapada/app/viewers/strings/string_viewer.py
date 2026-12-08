"""Visores de cuerdas de F9a: guitarra (VIS-10), bajo (VIS-13), ukelele y cuerdas pulsadas chicas (VIS-21, VIS-24) y
cuerdas frotadas (VIS-19). Una sola escena con 4 variantes, porque comparten el diapasón:

- Arriba, la leyenda: lo que suena, lo que sigue y qué se escribe dentro de cada punto.
- El diapasón (15 trastes; en las frotadas, sin trastes y con las cintas guía de la 1.ª posición): lo que suena ahora
  con su dedo, su nota o su grado en el acorde, las otras posiciones posibles más tenues (VIS-11) y lo que sigue
  punteado.
- A la derecha, el panel: el acorde actual con su forma y el siguiente (guitarra y ukelele), la nota grande con su
  cuerda, traste y dedo y su función en el acorde (bajo), o la nota con su cuerda, dedo y posición (frotadas).
- Abajo, un carril que corre con el cabezal fijo, como la cascada: la tablatura (guitarra, bajo y, si se elige, el
  ukelele), el rasgueo sugerido (ukelele) o las notas con cuerda y dedo (frotadas). Lo ya tocado queda apagado.

En modo compacto (VIS-07) queda solo el diapasón. Es una escena de la GPU como la tablatura (PERF-06): arma un
`QuadBatch` por cuadro, se dibuja en su widget QRhi y fuera de pantalla con el motor de visores.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QCoreApplication, QRectF, QSize, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QSizePolicy, QWidget

from zapada.app.player.clock import PlaybackClock
from zapada.app.ui import theme
from zapada.app.ui.gpu import QuadBatch, RhiCanvas, TextAtlas, premultiplied
from zapada.app.viewers.piano.keyboard import NOTE_NAMES
from zapada.app.viewers.piano.piano_roll import window_bounds
from zapada.app.viewers.roll_lane import FALLING, RollLane, build_roll_lane_notes
from zapada.app.viewers.score.chord_panel import QUALITY_LABELS
from zapada.app.viewers.strings.string_notes import (
    DOWN,
    UP,
    HarmonyNotes,
    StringNotes,
    StrumStrokes,
    chord_at,
    chord_at_event,
    interval_label,
    next_chord,
    read_chord_of,
)
from zapada.app.viewers.strings.tablature import (
    DEFAULT_TAB_WINDOW_SECONDS,
    MAX_TAB_WINDOW_SECONDS,
    MIN_TAB_WINDOW_SECONDS,
    ONSET_TOLERANCE_SECONDS,
    TAB_ZOOM_FACTOR,
)
from zapada.app.viewers.viewer_engine import OffscreenSurface, RollLaneScene
from zapada.instruments.bowed import FINGER_SEMITONES, POSITION_SHIFT_SEMITONES, POSITIONS
from zapada.score.harmony import ChordReading, Key, chord_label

GUITAR_KIND, BASS_KIND, UKULELE_KIND, BOWED_KIND = "guitar", "bass", "ukulele", "bowed"
FINGERS, NOTES, INTERVALS = "fingers", "notes", "intervals"
TABLATURE_LANE, STRUM_LANE, NOTE_LANE = "tablature", "strum", "notes"
VISIBLE_FRETS = 15
BOWED_SEMITONES = FINGER_SEMITONES[4] + POSITION_SHIFT_SEMITONES * (POSITIONS[-1] - 1) + 1
INLAY_FRETS = (3, 5, 7, 9, 15, 17, 19, 21)
DOUBLE_INLAY_FRETS = (12, 24)
BOWED_POSITION_LABELS = (3, 5)
# Medidas en píxeles lógicos.
MARGIN = 16
LEGEND_HEIGHT = 28
OPEN_COLUMN = 46  # a la izquierda de la cejuela: la ficha de cada cuerda al aire, con su nombre
OPEN_CHIP_RADIUS = 11
FRET_NUMBER_HEIGHT = 22
PANEL_WIDTH = 250
LANE_ROW_SPACING = 28.0  # entre la nota de la línea y su doble cuerda en el carril de notas
PANEL_GAP = 24
MIN_PANEL_WIDTH = 760  # más angosto, el panel no entra y queda solo el diapasón con su carril
MIN_FULL_HEIGHT = 250  # más bajo, el visor pasa solo a compacto
MAX_STRING_GAP = 40
LANE_CAPTION_HEIGHT = 24
MIN_LANE_HEIGHT = 84
# Rollo de arriba en Falling: su parte del alto del visor, con un mínimo y un máximo.
FALLING_SHARE = 0.4
FALLING_MIN_HEIGHT = 130
FALLING_MAX_HEIGHT = 240
TAB_MAX_STRING_GAP = 40.0
# Alto que pide el panel de la derecha debajo del borde de arriba del diapasón: acorde con su forma y el patrón de
# rasgueo (guitarra y ukelele) o nota grande con sus 3 renglones (bajo y frotadas).
CHORD_PANEL_HEIGHT = 270
NOTE_PANEL_HEIGHT = 170
MIN_CHORD_NAME_GAP = 90
DOT_RADIUS = 13
OPEN_DOT_RADIUS = 10
NEXT_DOT_RADIUS = 12
ALTERNATIVE_DOT_RADIUS = 6
NEXT_DOT_BEADS = 14
MAX_ALTERNATIVE_NOTES = 2
UPCOMING_NOTES = 3
TAB_NOTE_HEIGHT = 18
TAB_NOTE_PADDING = 5
CHORD_BOX_FRETS = 4
DOT_INK = QColor("#10130c")
# Tramo que vibra: de dónde se pisa hasta el puente. Intensidad por velocity (0, desconocida, cuenta como media) y
# caída en el último tramo de la nota. La ondulación se probó y se descartó: 6 cuerdas sonando sumaban unos 5 ms
# por cuadro (350 rectángulos más) contra 0,3 ms del tramo liso.
UNKNOWN_VELOCITY = 80
MIN_VIBRATION_STRENGTH = 0.4
VIBRATION_FADE_SECONDS = 0.4
STRING_COLOR = QColor(154, 161, 174, 190)
FRET_COLOR = QColor("#3d4350")
FRETLESS_LINE_COLOR = QColor(61, 67, 80, 90)
BOARD_COLOR = QColor("#171a20")
INLAY_COLOR = theme.SURFACE_PRESSED
PAST_SHADE = QColor(14, 16, 20, 140)
TAB_LINE = QColor("#4a5160")
BEAD_ANGLES = 2 * np.pi * np.arange(NEXT_DOT_BEADS) / NEXT_DOT_BEADS
BEAD_COS, BEAD_SIN = np.cos(BEAD_ANGLES), np.sin(BEAD_ANGLES)
ORDINALS = {1: "1st", 2: "2nd", 3: "3rd"}


# Con el contexto escrito en cada llamada, pyside6-lupdate extrae los textos de la escena.
translate = QCoreApplication.translate


def note_name(midi: int) -> str:
    return f"{NOTE_NAMES[midi % 12]}{midi // 12 - 1}"


def english_ordinal(number: int) -> str:
    return ORDINALS.get(number, f"{number}th")


def position_name(position: int) -> str:
    """La posición de la mano en las frotadas: "1st position", "3rd position"... (0 es al aire)."""
    # El inglés usa el ordinal ("3rd position"); el español, el número ("3.ª posición").
    return translate("StringViewer", "{ordinal} position").format(ordinal=english_ordinal(position), number=position)


def role_name(role: str) -> str:
    """La función de una nota en el acorde, para el panel del bajo: "the root", "the 3rd", "the 11th"... (la
    alteración ya está en el cifrado del acorde)."""
    if role == "R":
        return translate("StringViewer", "the root")
    degree = int("".join(character for character in role if character.isdigit()))  # "b7", "maj7", "#11"...
    return translate("StringViewer", "the {ordinal}").format(ordinal=english_ordinal(degree), number=degree)


def fret_x(fret: float, nut: float, length: float, count: int) -> float:
    """La x de un traste (0 la cejuela) con la regla del temperamento igual: cada traste es más angosto."""
    return nut + length * (1 - 2 ** (-fret / 12)) / (1 - 2 ** (-count / 12))


@dataclass(frozen=True)
class Board:
    """El diapasón en pantalla: dónde está, qué trastes muestra y la altura de cada cuerda."""

    left: float
    top: float
    right: float
    bottom: float
    nut: float
    first_fret: int
    count: int
    string_ys: tuple[float, ...]

    def fret_line_x(self, fret: int) -> float:
        return fret_x(fret - self.first_fret, self.nut, self.right - self.nut, self.count)

    def note_x(self, fret: int, is_bowed: bool) -> float:
        """Dónde se pisa: entre dos trastes; en las frotadas, en el punto exacto de la altura; al aire, antes de la
        cejuela."""
        if fret <= 0 or (fret <= self.first_fret and not is_bowed):
            return self.nut - OPEN_COLUMN / 2 - 4
        if is_bowed:
            return self.fret_line_x(fret)
        return (self.fret_line_x(fret - 1) + self.fret_line_x(fret)) / 2


LOADING_STATUS, FAILED_STATUS, NO_NOTES_STATUS = "loading", "failed", "no-notes"


class StringSceneError(ValueError):
    """Las notas de la escena no coinciden con su afinación."""


@dataclass
class StringScene:
    """Lo que la vista de obra le da a la escena para una parte (ver `StringViewerScene.set_string_scene`)."""

    notes: StringNotes = field(default_factory=StringNotes)
    tuning: tuple[int, ...] = ()
    capo: int = 0
    neck_frets: int = VISIBLE_FRETS
    is_fretless: bool = False
    harmony: HarmonyNotes = field(default_factory=HarmonyNotes)
    strums: StrumStrokes = field(default_factory=StrumStrokes)


class LaneBoxes:
    """Las notas de un carril juntadas para dibujarlas en 2 llamadas (estelas y cajas) con su texto encima: dibujar
    caja por caja costaba unos 5 ms por cuadro en una parte densa."""

    def __init__(self, color: QColor, fill: QColor, radius: float) -> None:
        trail = QColor(color)
        trail.setAlpha(70)
        self._trail = premultiplied(trail)
        self._sounding = premultiplied(color)
        self._fill = premultiplied(fill)
        self._radius = radius
        self._trails: list[tuple[float, float, float, float]] = []
        self._boxes: list[tuple[float, float, float, float]] = []
        self._box_colors: list[tuple[float, float, float, float]] = []
        self._labels: list[tuple[str, float, float, QColor]] = []

    def add_trail(self, x: float, y: float, width: float, height: float) -> None:
        self._trails.append((x, y, width, height))

    def add_box(self, x: float, y: float, width: float, height: float, is_sounding: bool) -> None:
        self._boxes.append((x, y, width, height))
        self._box_colors.append(self._sounding if is_sounding else self._fill)

    def add_label(self, text: str, x: float, baseline: float, ink: QColor) -> None:
        self._labels.append((text, x, baseline, ink))

    def paint(self, batch: QuadBatch, atlas: TextAtlas, ratio: float) -> None:
        if self._trails:
            batch.add_shapes(np.array(self._trails), self._trail, radius=2.0)
        if self._boxes:
            batch.add_shapes(np.array(self._boxes), np.array(self._box_colors), radius=self._radius)
        for text, x, baseline, ink in self._labels:
            atlas.add_text(batch, text, x, baseline, ink, ratio)


class StringViewerScene(RollLaneScene):
    """Escena de un visor de cuerdas. No es un widget: usa width(), height(), devicePixelRatioF() y update() de su
    superficie."""

    def _init_strings(self, clock: PlaybackClock, kind: str) -> None:
        self.clock = clock
        self.kind = kind
        self.scene = StringScene()
        self.status = ""
        self.labels = FINGERS
        self._chord_key: Key | None = None
        self._chord_style = "names"
        self._is_chord_simplified = False
        self.lane = STRUM_LANE if kind == UKULELE_KIND else NOTE_LANE if kind == BOWED_KIND else TABLATURE_LANE
        self.is_compact = False
        self.window_seconds = DEFAULT_TAB_WINDOW_SECONDS
        self.color = QColor(theme.ACCENT)
        self.roll_lane = RollLane(f"strings.{kind}")
        self.notes_mode = ""
        self._caption = self._atlas(12, QFont.Weight.Normal, "caption")
        self._title = self._atlas(11, QFont.Weight.DemiBold, "title")
        self._dot = self._atlas(13, QFont.Weight.Bold, "dot")
        self._medium = self._atlas(15, QFont.Weight.DemiBold, "medium")
        self._big = self._atlas(48, QFont.Weight.DemiBold, "big", theme.DISPLAY_FONT_FAMILY)
        self._arrows = self._atlas(26, QFont.Weight.Bold, "arrows")

    def _atlas(self, size: int, weight: QFont.Weight, name: str, family: str = theme.FONT_FAMILY) -> TextAtlas:
        font = QFont(family)
        font.setPixelSize(size)
        font.setWeight(weight)
        return TextAtlas(font, f"strings.{self.kind}.{name}")

    def _atlases(self) -> tuple[TextAtlas, ...]:
        return (self._caption, self._title, self._dot, self._medium, self._big, self._arrows)

    # Lo que fija la vista de obra.

    def set_chord_style(self, key: Key | None, style: str, is_simplified: bool) -> None:
        """Cómo se escriben los acordes del visor: nombres, grados o ambos, y simplificados a la tríada."""
        self._chord_key, self._chord_style, self._is_chord_simplified = key, style, is_simplified
        self.update()

    def _chord_text(self, symbol: str) -> str:
        return chord_label(symbol, self._chord_key, self._chord_style, self._is_chord_simplified)

    def set_string_scene(self, scene: StringScene) -> None:
        self.scene = scene
        self._refresh_roll()
        self.update()

    def _refresh_roll(self) -> None:
        notes = self.scene.notes
        self.roll_lane.set_notes(build_roll_lane_notes(notes.starts, notes.ends, notes.pitches,
                                                       np.zeros(len(notes), dtype=np.int32), (self.color,),
                                                       notes.velocities if len(notes.velocities) == len(notes)
                                                       else None))

    def set_labels(self, labels: str) -> None:
        self.labels = labels
        self.update()

    def set_lane(self, lane: str) -> None:
        self.lane = lane
        self.update()

    def set_compact(self, is_compact: bool) -> None:
        self.is_compact = is_compact
        self.update()

    def set_note_color(self, color: QColor) -> None:
        self.color = QColor(color)
        self._refresh_roll()
        self.update()

    def set_window_seconds(self, seconds: float) -> None:
        self.window_seconds = max(MIN_TAB_WINDOW_SECONDS, min(MAX_TAB_WINDOW_SECONDS, seconds))
        self.update()

    def zoom(self, steps: int) -> None:
        self.set_window_seconds(self.window_seconds * (TAB_ZOOM_FACTOR ** steps))

    def clear_color(self) -> QColor:
        return QColor(theme.SURFACE)

    @property
    def is_bowed(self) -> bool:
        return self.kind == BOWED_KIND

    # Geometría.

    def is_falling(self) -> bool:
        return self.notes_mode == FALLING

    def roll_height(self) -> float:
        """El alto del rollo de arriba en Falling (las notas caen hacia el diapasón); 0 en los demás modos."""
        if not self.is_falling():
            return 0.0
        return min(float(self.height()), max(FALLING_MIN_HEIGHT, min(FALLING_MAX_HEIGHT, self.height() * FALLING_SHARE)))

    def layout_height(self) -> float:
        """El alto que se reparte el diapasón, el panel y el carril: el del visor menos el rollo de arriba."""
        return float(self.height()) - self.roll_height()

    def shows_compact(self) -> bool:
        return self.is_compact or self.layout_height() < MIN_FULL_HEIGHT

    def panel_width(self) -> float:
        return 0.0 if self.shows_compact() or self.width() < MIN_PANEL_WIDTH else PANEL_WIDTH

    def lane_rect(self) -> QRectF | None:
        """El carril de abajo (sin su título), o None en compacto y en Falling (el rollo va arriba)."""
        if self.shows_compact() or self.is_falling():
            return None
        board_height = max(1, len(self.scene.tuning)) * MAX_STRING_GAP + FRET_NUMBER_HEIGHT
        panel_height = 0
        if self.panel_width():
            panel_height = CHORD_PANEL_HEIGHT if self.kind in (GUITAR_KIND, UKULELE_KIND) else NOTE_PANEL_HEIGHT
        above = LEGEND_HEIGHT + 6 + max(board_height, panel_height) + LANE_CAPTION_HEIGHT
        height = max(MIN_LANE_HEIGHT, self.height() - above)
        return QRectF(0.0, self.height() - height, float(self.width()), height)

    def board(self, first_fret: int, count: int | None = None) -> Board:
        lane = self.lane_rect()
        bottom_limit = (lane.top() - LANE_CAPTION_HEIGHT if lane is not None else self.layout_height()) - FRET_NUMBER_HEIGHT
        top = float(LEGEND_HEIGHT + 6)
        strings = max(1, len(self.scene.tuning))
        height = max(24.0, min(bottom_limit - top, strings * MAX_STRING_GAP))
        left = float(MARGIN)
        right = self.width() - self.panel_width() - (PANEL_GAP if self.panel_width() else MARGIN)
        nut = left + OPEN_COLUMN
        count = count or self.visible_frets()
        padding = height / (strings * 2)
        gap = (height - 2 * padding) / max(1, strings - 1)
        # La cuerda 0 (la más grave en la ficha) va abajo, como se ve el mástil desde quien toca.
        ys = tuple(top + padding + (strings - 1 - string) * gap for string in range(strings))
        return Board(left, top, max(nut + 40.0, right), top + height, nut, first_fret, count, ys)

    def visible_frets(self) -> int:
        if self.is_bowed:
            return BOWED_SEMITONES
        return max(1, min(VISIBLE_FRETS, self.scene.neck_frets))

    def fret_window(self, frets: list[int], has_open: bool) -> tuple[int, int]:
        """Desde qué traste y cuántos trastes muestra el mástil. Desde la cejuela (traste 0), con los trastes de
        siempre, salvo que lo que suena y lo que sigue pida trastes más arriba: con una cuerda al aire entre ellos
        se alarga el mástil hasta el último traste que hace falta (la cejuela y las cuerdas al aire no se pierden);
        sin cuerdas al aire, se corre la ventana hacia arriba."""
        count = self.visible_frets()
        if self.is_bowed or not frets:
            return 0, count
        highest = max(frets)
        if highest <= count:
            return 0, count
        if has_open and highest < self.scene.neck_frets:
            return 0, highest + 1
        return min(max(0, self.scene.neck_frets - count), highest - count + 2), count

    def time_at_x(self, x: float) -> float:
        start, end = window_bounds(self.clock.now(), self.window_seconds)
        return start + x / max(1.0, self.width()) * (end - start)

    def roll_rect(self) -> QRectF | None:
        """Dónde está el rollo (arriba en Falling, en el lugar del carril en Scroll), o None si no hay rollo."""
        if self.is_falling():
            return QRectF(0.0, 0.0, float(self.width()), self.roll_height())
        return self.lane_rect() if self.notes_mode else None

    def seek_time_at(self, x: float, y: float) -> float | None:
        """El tiempo al que lleva un clic en (x, y): el del carril o el del rollo; None si el clic no cae en ninguno."""
        roll = self.roll_rect()
        if roll is not None:
            if not roll.contains(x, y):
                return None
            return self.roll_lane.time_at_point(x, y, roll, self.clock.now(), self.window_seconds)
        lane = self.lane_rect()
        return self.time_at_x(x) if lane is not None and y >= lane.top() else None

    # Dibujo.

    def describe_state(self) -> str:
        notes = self.scene.notes
        top = int(notes.strings.max()) if len(notes) else -1
        return f"visor {self.kind}, afinación {self.scene.tuning}, {len(notes)} notas, cuerda máxima {top}"

    def _check_scene(self) -> None:
        """Las notas tienen que caer en las cuerdas de la afinación de la escena; si no, es un error de datos."""
        notes = self.scene.notes
        if len(notes) and int(notes.strings.max()) >= len(self.scene.tuning):
            raise StringSceneError(f"las notas usan la cuerda {int(notes.strings.max())} y la afinación tiene "
                                   f"{len(self.scene.tuning)} cuerdas")

    def set_status(self, status: str) -> None:
        """Por qué el visor no tiene notas que mostrar: leyéndose (`LOADING_STATUS`), no se pudieron leer
        (`FAILED_STATUS`) o la parte no tiene (`NO_NOTES_STATUS`); vacío dibuja el diapasón."""
        if status != self.status:
            self.status = status
            self.update()

    def _status_lines(self) -> tuple[tuple[str, str], ...]:
        """Los renglones del estado vacío: el primero en el título, el siguiente (qué hacer) más tenue."""
        if self.status == LOADING_STATUS:
            return ((translate("WorkView", "Loading notes..."), "title"),)
        if self.status == FAILED_STATUS:
            return ((translate("WorkView", "Could not load the notes."), "title"),)
        instrument = {GUITAR_KIND: translate("StringViewer", "guitar"), BASS_KIND: translate("StringViewer", "bass"),
                      UKULELE_KIND: translate("StringViewer", "ukulele"),
                      BOWED_KIND: translate("StringViewer", "violin")}[self.kind]
        return ((translate("StringViewer", "This part has no {instrument} notes.").format(instrument=instrument),
                 "title"),
                (translate("StringViewer", "Choose the {instrument} part or transcribe it from the Part menu.").format(
                    instrument=instrument), "caption"))

    def _paint_empty(self, batch: QuadBatch, renderer) -> None:
        """El estado vacío, centrado: dice qué falta y qué hacer, en vez de un lienzo vacío o un error por cuadro."""
        ratio = self.devicePixelRatioF()
        top = self.height() / 2 - 20
        for text, style in self._status_lines():
            atlas, color = (self._title, theme.TEXT_MUTED) if style == "title" else (self._caption, theme.TEXT_FAINT)
            width = atlas.entry(text, color, ratio).logical_width
            atlas.add_text(batch, text, max(8.0, (self.width() - width) / 2), top, color, ratio)
            top += 24
        for atlas in self._atlases():
            atlas.register(renderer)

    def paint_scene(self, batch: QuadBatch, renderer) -> None:
        if self.status or not self.scene.tuning:
            self._paint_empty(batch, renderer)
            return
        if not self.is_falling():
            self._paint_instrument(batch, renderer)
            return
        roll = self.roll_height()
        instrument = QuadBatch()
        self._paint_instrument(instrument, renderer)
        instrument.translate(0.0, roll)
        self.roll_lane.paint(batch, renderer, QRectF(0.0, 0.0, float(self.width()), roll), self.clock.now(),
                             self.window_seconds, self.devicePixelRatioF())
        batch.extend(instrument)

    def _paint_instrument(self, batch: QuadBatch, renderer) -> None:
        self._check_scene()
        ratio = self.devicePixelRatioF()
        now = self.clock.now()
        notes = self.scene.notes
        sounding = notes.sounding(now) if len(notes) else np.zeros(0, dtype=np.int64)
        upcoming = self._upcoming(now, sounding)
        shown = [*sounding, *upcoming]
        board = self.board(*self.fret_window([int(notes.frets[index]) for index in shown],
                                             any(int(notes.fingers[index]) == 0 for index in shown)))
        chord = self._context_chord(now, sounding)
        self._paint_board(batch, board, ratio, now, sounding, chord)
        self._paint_alternatives(batch, board, sounding)
        taken = {(int(notes.strings[index]), int(notes.frets[index])) for index in sounding}
        for index in upcoming:
            if (int(notes.strings[index]), int(notes.frets[index])) not in taken:
                self._paint_next_dot(batch, board, int(index), chord, ratio)
        for index in sounding:
            self._paint_dot(batch, board, int(index), chord, ratio)
        self._paint_legend(batch, board, now, chord, ratio)
        if self.panel_width():
            self._paint_panel(batch, board, now, sounding, upcoming, chord, ratio)
        lane = self.lane_rect()
        if lane is not None and self.notes_mode:
            self._paint_roll_lane(batch, renderer, lane, now, ratio)
        elif lane is not None:
            self._paint_lane(batch, lane, now, ratio)
        for atlas in self._atlases():
            atlas.register(renderer)

    def _upcoming(self, now: float, sounding: np.ndarray) -> list[int]:
        """Lo que sigue: el próximo ataque (guitarra y ukelele) o las 3 próximas notas (bajo y frotadas)."""
        notes = self.scene.notes
        if not len(notes):
            return []
        if self.kind in (GUITAR_KIND, UKULELE_KIND):
            events = notes.upcoming_events(now, 1)
            return [index for event in events for index in notes.event_notes(event)]
        events = notes.upcoming_events(now, UPCOMING_NOTES)
        # Del bajo, la nota más grave de cada ataque; de las frotadas, la de la línea (va primera, antes de su doble
        # cuerda).
        return [notes.event_notes(event)[0] for event in events]

    def _context_chord(self, now: float, sounding: np.ndarray) -> ChordReading | None:
        """El acorde con el que se leen los grados: el de la parte (guitarra, ukelele) o, en el bajo, el de la armonía
        de la obra con la nota del bajo; sin armonía, el de la parte."""
        notes = self.scene.notes
        if not len(notes):
            return None
        if self.kind == BASS_KIND and len(self.scene.harmony):
            pitches = set(self.scene.harmony.sounding_pitches(now))
            if pitches:
                pitches.update(int(notes.pitches[index]) for index in sounding)
                reading = read_chord_of(tuple(sorted(pitches)))
                if reading is not None:
                    return reading
        return chord_at(notes, now)

    def _label(self, index: int, chord: ChordReading | None) -> str:
        notes = self.scene.notes
        midi = int(notes.pitches[index])
        if self.labels == NOTES:
            return NOTE_NAMES[midi % 12]
        if self.labels == INTERVALS:
            return interval_label(midi, chord)
        finger = int(notes.fingers[index])
        return str(finger) if finger else ""

    def _paint_board(self, batch: QuadBatch, board: Board, ratio: float, now: float, sounding: np.ndarray,
                     chord: ChordReading | None) -> None:
        height = board.bottom - board.top
        end = board.fret_line_x(board.first_fret + board.count)
        batch.add_rect(board.nut, board.top, end - board.nut + 6, height, BOARD_COLOR, 4.0)
        if self.is_bowed:
            self._paint_bowed_guides(batch, board, ratio, now, sounding)
        else:
            self._paint_frets(batch, board, ratio, end)
        if board.first_fret == 0:
            batch.add_rect(board.nut - 5, board.top - 2, 7, height + 4, theme.KEY_WHITE_SHADE, 2.0)
        notes = self.scene.notes
        lit = {int(notes.strings[index]): index for index in sounding if int(notes.fingers[index]) == 0}
        strings = len(board.string_ys)
        for string, y in enumerate(board.string_ys):
            # Las cuerdas graves (índice bajo) son más gruesas.
            thickness = 1.0 + (strings - 1 - string) * (0.45 if strings >= 6 else 0.7)
            batch.add_rect(board.nut - OPEN_COLUMN, y - thickness / 2, end + 6 - board.nut + OPEN_COLUMN, thickness,
                           STRING_COLOR)
            self._paint_open_chip(batch, board, string, y, lit.get(string), chord, ratio)
        for index in sounding:
            grave = strings - 1 - int(notes.strings[index])
            self._paint_vibration(batch, board, int(index), now, end + 6, 1.0 + grave * (0.45 if strings >= 6 else 0.7))

    def vibration_start(self, board: Board, index: int) -> float:
        """La x donde empieza el tramo que vibra de una nota: la cejuela si es al aire, el traste pisado (su alambre; el
        dedo en las frotadas) o la cejilla; si el traste queda antes de lo que se ve, la cejuela."""
        notes = self.scene.notes
        fret = int(notes.frets[index])
        capo = self.scene.capo
        if self.is_bowed:
            return board.nut if fret <= 0 else board.fret_line_x(fret)
        if fret <= 0 or (capo and fret == capo and int(notes.fingers[index]) == 0):
            return board.fret_line_x(capo) if capo > board.first_fret else board.nut
        return max(board.nut, board.fret_line_x(fret))

    def vibration_strength(self, index: int, now: float) -> float:
        """0 a 1: la velocity de la nota por la caída del final (suave, durante los últimos segundos que suena)."""
        notes = self.scene.notes
        velocity = int(notes.velocities[index]) if len(notes.velocities) else 0
        loudness = min(velocity if velocity > 0 else UNKNOWN_VELOCITY, 127) / 127
        remaining = min(1.0, max(0.0, float(notes.ends[index]) - now) / VIBRATION_FADE_SECONDS)
        fade = remaining * remaining * (3 - 2 * remaining)
        return (MIN_VIBRATION_STRENGTH + (1 - MIN_VIBRATION_STRENGTH) * loudness) * fade

    def _paint_vibration(self, batch: QuadBatch, board: Board, index: int, now: float, bridge: float,
                         thickness: float) -> None:
        """Pinta del dedo (o la cejuela) al borde visible del mástil la cuerda que suena, con el color de la nota."""
        strength = self.vibration_strength(index, now)
        if strength <= 0.0:
            return
        start = self.vibration_start(board, index)
        y = board.string_ys[int(self.scene.notes.strings[index])]
        color = QColor(self.color)
        color.setAlpha(round(255 * strength))
        glow = QColor(self.color)
        glow.setAlpha(round(60 * strength))
        batch.add_rect(start, y - thickness - 2, bridge - start, 2 * thickness + 4, glow, thickness + 2)
        batch.add_rect(start, y - thickness / 2 - 0.5, bridge - start, thickness + 1.0, color)

    def _paint_open_chip(self, batch: QuadBatch, board: Board, string: int, y: float, sounding_index: int | None,
                         chord: ChordReading | None, ratio: float) -> None:
        """La cuerda al aire a la izquierda de la cejuela: su nombre en una ficha. Al sonar la cuerda al aire, la
        ficha se llena y la cuerda se enciende hasta la cejuela."""
        x = board.note_x(0, self.is_bowed)
        name = NOTE_NAMES[self.scene.tuning[string] % 12]
        if sounding_index is None:
            batch.add_rect(x - OPEN_CHIP_RADIUS, y - OPEN_CHIP_RADIUS, 2 * OPEN_CHIP_RADIUS, 2 * OPEN_CHIP_RADIUS,
                           theme.BORDER_STRONG, OPEN_CHIP_RADIUS)
            batch.add_rect(x - OPEN_CHIP_RADIUS + 1.5, y - OPEN_CHIP_RADIUS + 1.5, 2 * OPEN_CHIP_RADIUS - 3,
                           2 * OPEN_CHIP_RADIUS - 3, theme.SURFACE, OPEN_CHIP_RADIUS - 1.5)
            self._centered(self._title, batch, name, x, y + 4, theme.TEXT_MUTED, ratio)
            return
        glow = QColor(self.color)
        glow.setAlpha(70)
        batch.add_rect(x, y - 1.5, board.nut - x, 3.0, self.color)
        batch.add_rect(x - OPEN_CHIP_RADIUS - 2, y - OPEN_CHIP_RADIUS - 2, 2 * OPEN_CHIP_RADIUS + 4,
                       2 * OPEN_CHIP_RADIUS + 4, glow, OPEN_CHIP_RADIUS + 2)
        batch.add_rect(x - OPEN_CHIP_RADIUS, y - OPEN_CHIP_RADIUS, 2 * OPEN_CHIP_RADIUS, 2 * OPEN_CHIP_RADIUS,
                       self.color, OPEN_CHIP_RADIUS)
        self._centered(self._title, batch, self._label(sounding_index, chord) or name, x, y + 4, DOT_INK, ratio)

    def _paint_frets(self, batch: QuadBatch, board: Board, ratio: float, end: float) -> None:
        middle = (board.top + board.bottom) / 2
        height = board.bottom - board.top
        last = board.first_fret + board.count
        inlays, lines = [], []
        for fret in range(board.first_fret + 1, last + 1):
            x = board.fret_line_x(fret)
            center = (board.fret_line_x(fret - 1) + x) / 2
            if fret in INLAY_FRETS:
                inlays.append((center - 6, middle - 6, 12, 12))
            elif fret in DOUBLE_INLAY_FRETS:
                inlays += [(center - 6, board.top + height * share - 6, 12, 12) for share in (0.27, 0.73)]
            lines.append((x - 1.25, board.top, 2.5, height))
        if inlays:
            batch.add_shapes(np.array(inlays), premultiplied(INLAY_COLOR), radius=6.0)
        color = FRETLESS_LINE_COLOR if self.scene.is_fretless else FRET_COLOR
        batch.add_shapes(np.array(lines), premultiplied(color))
        for fret in range(board.first_fret + 1, last + 1):
            center = (board.fret_line_x(fret - 1) + board.fret_line_x(fret)) / 2
            self._centered(self._title, batch, str(fret), center, board.bottom + 17,
                           theme.TEXT_MUTED if fret in INLAY_FRETS + DOUBLE_INLAY_FRETS else theme.TEXT_FAINT, ratio)
        if board.first_fret:
            self._title.add_text(batch, str(board.first_fret + 1), board.nut - 8, board.top - 6, theme.TEXT_MUTED,
                                 ratio)
        capo = self.scene.capo
        if capo and board.first_fret < capo <= last:
            x = board.fret_line_x(capo) - 7
            batch.add_rect(x - 4, board.top - 4, 8, height + 8, theme.TEXT_MUTED, 3.0)

    def _paint_bowed_guides(self, batch: QuadBatch, board: Board, ratio: float, now: float,
                            sounding: np.ndarray) -> None:
        """Sin trastes: las cintas guía de la 1.ª posición (líneas punteadas con su dedo) y la banda de la posición
        de la mano de lo que suena. Los textos van en la fila de abajo del mástil, donde no los tapa ningún punto: el
        nombre de la banda reemplaza a los dedos de la 1.ª posición y a las posiciones fijas que caen en ella."""
        notes = self.scene.notes
        baseline = board.bottom + 17
        positions = [int(notes.hand_positions[index]) for index in sounding if notes.hand_positions[index]]
        band_span = None
        if positions:
            position = positions[0]
            first = FINGER_SEMITONES[1] + POSITION_SHIFT_SEMITONES * (position - 1)
            last = FINGER_SEMITONES[4] + POSITION_SHIFT_SEMITONES * (position - 1)
            left = board.fret_line_x(first - 1) if first > 1 else board.nut
            right = (board.fret_line_x(last) + board.fret_line_x(last + 1)) / 2
            band = QColor(self.color)
            band.setAlpha(22)
            batch.add_rect(left, board.top - 4, right - left, board.bottom - board.top + 8, band)
            name = position_name(position)
            width = self._title.entry(name, self.color, ratio).logical_width
            self._title.add_text(batch, name, left + 6, baseline, self.color, ratio)
            band_span = (left, max(right, left + 6 + width))
        dash_ys = np.arange(board.top + 2, board.bottom, 7.0)
        for finger, semitones in FINGER_SEMITONES.items():
            x = board.fret_line_x(semitones)
            dashes = np.column_stack([np.full(len(dash_ys), x - 0.75), dash_ys, np.full(len(dash_ys), 1.5),
                                      np.full(len(dash_ys), 2.5)])
            batch.add_shapes(dashes, premultiplied(theme.BORDER_STRONG))
            if band_span is None or positions[0] == 1:
                self._centered(self._title, batch, str(finger), x, baseline, theme.TEXT_FAINT, ratio)
        for position in BOWED_POSITION_LABELS:
            x = board.fret_line_x(FINGER_SEMITONES[1] + POSITION_SHIFT_SEMITONES * (position - 1))
            name = position_name(position)
            half = self._title.entry(name, theme.TEXT_FAINT, ratio).logical_width / 2
            if band_span is not None and x + half > band_span[0] - 8 and x - half < band_span[1] + 8:
                continue
            self._centered(self._title, batch, name, x, baseline, theme.TEXT_FAINT, ratio)

    def _note_point(self, board: Board, index: int) -> tuple[float, float]:
        notes = self.scene.notes
        fret = int(notes.frets[index])
        is_open = fret == 0 or (not self.is_bowed and fret == self.scene.capo and self.scene.capo > 0)
        x = board.note_x(0 if is_open and not self.scene.capo else fret, self.is_bowed)
        if is_open and self.scene.capo:
            x = board.fret_line_x(self.scene.capo) - 7
        return x, board.string_ys[int(notes.strings[index])]

    def _is_on_chip(self, index: int) -> bool:
        """Una cuerda al aire se enciende en su ficha de la izquierda de la cejuela (con cejilla, en la cejilla)."""
        return int(self.scene.notes.fingers[index]) == 0 and (self.is_bowed or not self.scene.capo)

    def _paint_dot(self, batch: QuadBatch, board: Board, index: int, chord: ChordReading | None, ratio: float) -> None:
        x, y = self._note_point(board, index)
        label = self._label(index, chord)
        if int(self.scene.notes.fingers[index]) == 0:
            if self._is_on_chip(index):
                return
            batch.add_rect(x - OPEN_DOT_RADIUS - 1, y - OPEN_DOT_RADIUS - 1, 2 * OPEN_DOT_RADIUS + 2,
                           2 * OPEN_DOT_RADIUS + 2, self.color, OPEN_DOT_RADIUS + 1)
            batch.add_rect(x - OPEN_DOT_RADIUS + 1.5, y - OPEN_DOT_RADIUS + 1.5, 2 * OPEN_DOT_RADIUS - 3,
                           2 * OPEN_DOT_RADIUS - 3, theme.BACKGROUND, OPEN_DOT_RADIUS - 1.5)
            if label:
                self._centered(self._title, batch, label, x, y + 4, self.color, ratio)
            return
        batch.add_rect(x - DOT_RADIUS, y - DOT_RADIUS, 2 * DOT_RADIUS, 2 * DOT_RADIUS, self.color, DOT_RADIUS)
        if label:
            self._centered(self._dot, batch, label, x, y + 4.5, DOT_INK, ratio)

    def _paint_next_dot(self, batch: QuadBatch, board: Board, index: int, chord: ChordReading | None,
                        ratio: float) -> None:
        """Lo que sigue, punteado: un relleno muy tenue y un anillo de puntos."""
        x, y = self._note_point(board, index)
        radius = OPEN_CHIP_RADIUS + 4 if self._is_on_chip(index) else NEXT_DOT_RADIUS
        fill = QColor(self.color)
        fill.setAlpha(26)
        batch.add_rect(x - radius, y - radius, 2 * radius, 2 * radius, fill, radius)
        bead = QColor(self.color)
        bead.setAlpha(170)
        beads = np.column_stack([x + radius * BEAD_COS - 1.5, y + radius * BEAD_SIN - 1.5,
                                 np.full(NEXT_DOT_BEADS, 3.0), np.full(NEXT_DOT_BEADS, 3.0)])
        batch.add_shapes(beads, premultiplied(bead), radius=1.5)
        label = self._label(index, chord)
        if label and not self._is_on_chip(index):
            self._centered(self._title, batch, label, x, y + 4, bead, ratio)

    def _paint_alternatives(self, batch: QuadBatch, board: Board, sounding: np.ndarray) -> None:
        """Las otras cuerdas y trastes que dan la misma nota, tenues (VIS-11), mientras suenan 1 o 2 notas."""
        if self.is_bowed or not 0 < len(sounding) <= MAX_ALTERNATIVE_NOTES:
            return
        notes = self.scene.notes
        color = QColor(self.color)
        color.setAlpha(64)
        last = board.first_fret + board.count
        for index in sounding:
            midi, chosen = int(notes.pitches[index]), int(notes.strings[index])
            for string, open_midi in enumerate(self.scene.tuning):
                fret = midi - open_midi
                if string == chosen or fret < max(1, self.scene.capo) or fret > min(last, self.scene.neck_frets):
                    continue
                x, y = board.note_x(fret, False), board.string_ys[string]
                batch.add_rect(x - ALTERNATIVE_DOT_RADIUS, y - ALTERNATIVE_DOT_RADIUS, 2 * ALTERNATIVE_DOT_RADIUS,
                               2 * ALTERNATIVE_DOT_RADIUS, color, ALTERNATIVE_DOT_RADIUS)

    def _paint_legend(self, batch: QuadBatch, board: Board, now: float, chord: ChordReading | None,
                      ratio: float) -> None:
        baseline = LEGEND_HEIGHT - 8
        x = board.nut
        batch.add_rect(x, baseline - 9, 10, 10, self.color, 5.0)
        sounding_text = translate("StringViewer", "Sounding now")
        x += 16 + self._caption.add_text(batch, sounding_text, x + 16, baseline, theme.TEXT_MUTED, ratio)
        following = self._following_text(now, chord)
        if following:
            fill = QColor(self.color)
            fill.setAlpha(40)
            batch.add_rect(x + 14, baseline - 9, 10, 10, fill, 5.0)
            self._caption.add_text(batch, following, x + 30, baseline, theme.TEXT_MUTED, ratio)
        hint = {FINGERS: translate("StringViewer", "Number: left-hand finger"),
                NOTES: translate("StringViewer", "Letter: note name"),
                INTERVALS: translate("StringViewer", "Degree in the chord")}[self.labels]
        width = self._caption.entry(hint, theme.TEXT_FAINT, ratio).logical_width
        right = board.fret_line_x(board.first_fret + board.count)
        if right - width > x + 220:
            self._caption.add_text(batch, hint, right - width, baseline, theme.TEXT_FAINT, ratio)

    def _following_text(self, now: float, chord: ChordReading | None) -> str:
        notes = self.scene.notes
        if not len(notes):
            return translate("StringViewer", "No notes to show")
        if self.kind in (GUITAR_KIND, UKULELE_KIND):
            following = next_chord(notes, now, chord)
            if following is not None:
                seconds = max(0.0, float(notes.event_starts[following[0]]) - now)
                return translate("StringViewer", "Next {chord}, in {seconds} s").format(chord=self._chord_text(following[1].symbol),
                                                                 seconds=f"{seconds:.1f}")
        names = [self._next_note_name(notes.event_notes(event)[0])
                 for event in notes.upcoming_events(now, UPCOMING_NOTES)]
        if not names:
            return ""
        return translate("StringViewer", "Next {notes}").format(notes=", ".join(names))

    def _next_note_name(self, index: int) -> str:
        notes = self.scene.notes
        name = note_name(int(notes.pitches[index]))
        if self.is_bowed and int(notes.fingers[index]) == 0:
            return translate("StringViewer", "{note} open").format(note=name)
        return name

    # Panel de la derecha.

    def _paint_panel(self, batch: QuadBatch, board: Board, now: float, sounding: np.ndarray, upcoming: list[int],
                     chord: ChordReading | None, ratio: float) -> None:
        left = self.width() - PANEL_WIDTH + 8
        batch.add_rect(left - PANEL_GAP, MARGIN, 1.0, board.bottom + FRET_NUMBER_HEIGHT - MARGIN, theme.BORDER)
        top = board.top
        if self.kind in (GUITAR_KIND, UKULELE_KIND):
            self._paint_chord_panel(batch, left, top, now, sounding, chord, ratio)
        else:
            self._paint_note_panel(batch, left, top, sounding, upcoming, chord, ratio)

    def _paint_chord_panel(self, batch: QuadBatch, left: float, top: float, now: float, sounding: np.ndarray,
                           chord: ChordReading | None, ratio: float) -> None:
        notes = self.scene.notes
        if chord is None:
            if len(sounding):
                index = int(sounding[-1])
                self._big.add_text(batch, note_name(int(notes.pitches[index])), left, top + 40, theme.TEXT, ratio)
                self._caption.add_text(batch, self._place_text(index), left, top + 64, theme.TEXT_MUTED, ratio)
            return
        self._big.add_text(batch, self._chord_text(chord.symbol), left, top + 40, theme.TEXT, ratio)
        quality = QUALITY_LABELS.get(chord.quality)
        if quality:
            self._caption.add_text(batch, QCoreApplication.translate("ChordPanel", quality), left, top + 64,
                                   theme.TEXT_MUTED, ratio)
        shape = self._shape_of([int(index) for index in sounding]) or self._event_shape(notes.current_event(now))
        self._paint_chord_box(batch, left + 12, top + 104, 100, 104, shape, True, ratio)
        following = next_chord(notes, now, chord)
        if following is not None:
            self._title.add_text(batch, translate("StringViewer", "Next"), left + 146, top + 96, theme.TEXT_FAINT,
                                 ratio)
            self._medium.add_text(batch, self._chord_text(following[1].symbol), left + 146, top + 116, theme.TEXT_MUTED, ratio)
            self._paint_chord_box(batch, left + 146, top + 148, 60, 60, self._event_shape(following[0]), False, ratio)
        if self.lane == STRUM_LANE and len(self.scene.strums):
            pattern = " ".join({DOWN: "↓", UP: "↑"}.get(slot, "·") for slot in self.scene.strums.pattern)
            self._title.add_text(batch, translate("StringViewer", "Suggested pattern"), left, top + 236,
                                 theme.TEXT_FAINT, ratio)
            self._medium.add_text(batch, pattern, left, top + 258, theme.TEXT, ratio)

    def _paint_note_panel(self, batch: QuadBatch, left: float, top: float, sounding: np.ndarray, upcoming: list[int],
                          chord: ChordReading | None, ratio: float) -> None:
        notes = self.scene.notes
        if not len(sounding):
            return
        index = int(sounding[0])
        midi = int(notes.pitches[index])
        self._big.add_text(batch, note_name(midi), left, top + 40, theme.TEXT, ratio)
        self._caption.add_text(batch, self._place_text(index), left, top + 64, theme.TEXT_MUTED, ratio)
        if self.is_bowed and len(sounding) > 1:
            partner = int(sounding[1])
            text = translate("StringViewer", "Double stop {note}: {place}").format(
                note=note_name(int(notes.pitches[partner])), place=self._place_text(partner))
            self._caption.add_text(batch, text, left, top + 84, theme.TEXT_MUTED, ratio)
        if self.kind == BASS_KIND:
            self._title.add_text(batch, translate("StringViewer", "CHORD"), left, top + 104, theme.TEXT_FAINT, ratio)
            if chord is not None:
                role = interval_label(midi, chord)
                text = translate("StringViewer", "{chord}: it is {role}").format(chord=self._chord_text(chord.symbol),
                                                                                  role=role_name(role))
                self._medium.add_text(batch, text, left, top + 128, theme.TEXT, ratio)
            else:
                self._caption.add_text(batch, translate("StringViewer", "No chord to compare"), left, top + 128,
                                       theme.TEXT_MUTED, ratio)
        else:
            self._title.add_text(batch, translate("StringViewer", "POSITION"), left, top + 104, theme.TEXT_FAINT, ratio)
            position = int(notes.hand_positions[index])
            text = position_name(position) if position else translate("StringViewer", "Open string")
            self._medium.add_text(batch, text, left, top + 128, theme.TEXT, ratio)
        names = [self._next_note_name(following) for following in upcoming]
        if names:
            text = translate("StringViewer", "Next {notes}").format(notes=", ".join(names))
            self._caption.add_text(batch, text, left, top + 156, theme.TEXT_MUTED, ratio)

    def _place_text(self, index: int) -> str:
        """Cuerda, traste y dedo de una nota ("String E, fret 8, finger 4")."""
        notes = self.scene.notes
        string = NOTE_NAMES[self.scene.tuning[int(notes.strings[index])] % 12]
        finger = int(notes.fingers[index])
        if finger == 0:
            return translate("StringViewer", "String {string}, open").format(string=string)
        if self.is_bowed:
            return translate("StringViewer", "String {string}, finger {finger}").format(string=string, finger=finger)
        return translate("StringViewer", "String {string}, fret {fret}, finger {finger}").format(
            string=string, fret=int(notes.frets[index]), finger=finger)

    def _shape_of(self, indexes: list[int]) -> dict[int, tuple[int, int]]:
        """Cuerda -> (traste, dedo) de unas notas."""
        notes = self.scene.notes
        return {int(notes.strings[index]): (int(notes.frets[index]), int(notes.fingers[index])) for index in indexes}

    def _event_shape(self, event: int) -> dict[int, tuple[int, int]]:
        """La forma que suena apenas empieza un ataque (en un arpegio, con las notas que siguen sonando)."""
        if event < 0:
            return {}
        notes = self.scene.notes
        moment = float(notes.event_starts[event]) + ONSET_TOLERANCE_SECONDS
        return self._shape_of([int(index) for index in notes.sounding(moment)])

    def _paint_chord_box(self, batch: QuadBatch, left: float, top: float, width: float, height: float,
                         shape: dict[int, tuple[int, int]], is_large: bool, ratio: float) -> None:
        """La forma del acorde: las cuerdas en vertical (la más grave a la izquierda), 4 trastes desde el más bajo
        pisado, un punto por nota pisada (con su dedo en el grande), "o" al aire y "x" en las que no suenan."""
        strings = len(self.scene.tuning)
        if strings < 2 or not shape:
            return
        fretted = [fret for fret, finger in shape.values() if finger]
        base = min(fretted) if fretted and max(fretted) > CHORD_BOX_FRETS else 1
        column = width / (strings - 1)
        row = height / CHORD_BOX_FRETS
        if base == 1:
            batch.add_rect(left, top - 4, width, 4, theme.KEY_WHITE_SHADE)
        else:
            self._title.add_text(batch, str(base), left - 18, top + row * 0.5 + 4, theme.TEXT_FAINT, ratio)
        for line in range(CHORD_BOX_FRETS + 1):
            batch.add_rect(left, top + line * row - 0.75, width, 1.5, FRET_COLOR)
        radius = 9.0 if is_large else 6.0
        for string in range(strings):
            x = left + string * column
            batch.add_rect(x - 0.6, top, 1.2, height, STRING_COLOR)
            if string not in shape:
                self._centered(self._title, batch, "x", x, top - 9, theme.TEXT_FAINT, ratio)
                continue
            fret, finger = shape[string]
            if not finger:
                batch.add_rect(x - 4.5, top - 17, 9, 9, self.color, 4.5)
                batch.add_rect(x - 3, top - 15.5, 6, 6, theme.SURFACE, 3.0)
                continue
            y = top + (fret - base + 0.5) * row
            batch.add_rect(x - radius, y - radius, 2 * radius, 2 * radius, self.color, radius)
            if is_large:
                self._centered(self._title, batch, str(finger), x, y + 4, DOT_INK, ratio)

    # Carril de abajo.

    def _paint_roll_lane(self, batch: QuadBatch, renderer, lane: QRectF, now: float, ratio: float) -> None:
        """El rollo en Scroll, en el lugar del carril, con el mismo título."""
        self._title.add_text(batch, translate("StringViewer", "Notes"), MARGIN, lane.top() - 8, theme.TEXT_MUTED, ratio)
        self.roll_lane.paint(batch, renderer, lane, now, self.window_seconds, ratio)

    def _paint_lane(self, batch: QuadBatch, lane: QRectF, now: float, ratio: float) -> None:
        caption = {TABLATURE_LANE: translate("StringViewer", "Tablature"),
                   STRUM_LANE: translate("StringViewer", "Strum"),
                   NOTE_LANE: translate("StringViewer", "Notes")}[self.lane]
        self._title.add_text(batch, caption, MARGIN, lane.top() - 8, theme.TEXT_MUTED, ratio)
        if self.lane == STRUM_LANE:
            arrows = translate("StringViewer", "Arrow down: towards the floor. Arrow up: towards your face.")
            self._title.add_text(batch, arrows,
                                 MARGIN + 70, lane.top() - 8, theme.TEXT_FAINT, ratio)
        batch.add_rect(lane.left(), lane.top(), lane.width(), lane.height(), theme.ROLL_BLACK_ROW)
        start, end = window_bounds(now, self.window_seconds)
        seconds_to_x = lane.width() / (end - start)
        playhead = lane.left() + (now - start) * seconds_to_x
        # Lo ya tocado queda en una franja apagada; lo que suena se dibuja encima con su color.
        batch.add_rect(lane.left(), lane.top(), playhead - lane.left(), lane.height(), PAST_SHADE)
        if self.lane == TABLATURE_LANE:
            self._paint_tab_lane(batch, lane, now, start, end, seconds_to_x, ratio)
        elif self.lane == STRUM_LANE:
            self._paint_strum_lane(batch, lane, now, start, end, seconds_to_x, ratio)
        else:
            self._paint_note_lane(batch, lane, now, start, end, seconds_to_x, ratio)
        batch.add_rect(playhead - 1.0, lane.top(), 2.0, lane.height(), theme.DANGER)

    def _visible_notes(self, start: float, end: float) -> np.ndarray:
        notes = self.scene.notes
        if not len(notes):
            return np.zeros(0, dtype=np.int64)
        first = int(np.searchsorted(notes.starts, start - notes.longest, side="left"))
        last = int(np.searchsorted(notes.starts, end, side="right"))
        candidates = np.arange(first, last)
        return candidates[notes.ends[first:last] >= start]

    def _paint_chord_names(self, batch: QuadBatch, lane: QRectF, start: float, end: float, seconds_to_x: float,
                           ratio: float) -> None:
        """El nombre del acorde arriba del carril donde cambia."""
        notes = self.scene.notes
        first = max(0, int(np.searchsorted(notes.event_starts, start, side="left")) - 1)
        last = int(np.searchsorted(notes.event_starts, end, side="right"))
        previous = ""
        previous_x = -np.inf
        for event in range(first, last):
            reading = chord_at_event(notes, event)
            if reading is None or reading.symbol == previous:
                continue
            previous = reading.symbol
            x = lane.left() + (float(notes.event_starts[event]) - start) * seconds_to_x
            # En un arpegio el acorde cambia nota a nota: solo se escribe el que no pisa al anterior.
            if x >= lane.left() and x - previous_x >= MIN_CHORD_NAME_GAP:
                previous_x = x
                batch.add_rect(x, lane.top() + 4, 1.5, 18, theme.BORDER_STRONG)
                self._title.add_text(batch, self._chord_text(reading.symbol), x + 5, lane.top() + 17, theme.TEXT_MUTED, ratio)

    def _paint_tab_lane(self, batch: QuadBatch, lane: QRectF, now: float, start: float, end: float,
                        seconds_to_x: float, ratio: float) -> None:
        strings = len(self.scene.tuning)
        if not strings:
            return
        top, bottom = lane.top() + 34, lane.bottom() - 14
        gap = min(TAB_MAX_STRING_GAP, (bottom - top) / max(1, strings - 1))
        top += ((bottom - top) - gap * (strings - 1)) / 2  # en un carril alto, las líneas quedan al medio
        ys = [top + (strings - 1 - string) * gap for string in range(strings)]
        batch.add_shapes(np.array([[lane.left(), y - 0.5, lane.width(), 1.0] for y in ys]), premultiplied(TAB_LINE))
        self._paint_chord_names(batch, lane, start, end, seconds_to_x, ratio)
        notes = self.scene.notes
        boxes = LaneBoxes(self.color, theme.ROLL_BLACK_ROW, 4.0)
        for index in self._visible_notes(start, end):
            note_start, note_end = float(notes.starts[index]), float(notes.ends[index])
            x0 = lane.left() + (note_start - start) * seconds_to_x
            x1 = lane.left() + (note_end - start) * seconds_to_x
            y = ys[int(notes.strings[index])]
            label = str(int(notes.frets[index]))
            is_sounding = note_start <= now < note_end
            is_past = note_end <= now
            ink = DOT_INK if is_sounding else theme.TEXT_FAINT if is_past else theme.TEXT
            box = self._dot.entry(label, ink, ratio).logical_width + 2 * TAB_NOTE_PADDING
            if x1 > x0 + box / 2 and not is_past:
                boxes.add_trail(x0 + box / 2, y - 2, x1 - x0 - box / 2, 4)
            boxes.add_box(x0 - box / 2, y - TAB_NOTE_HEIGHT / 2, box, TAB_NOTE_HEIGHT, is_sounding)
            boxes.add_label(label, x0 - box / 2 + TAB_NOTE_PADDING, y + 4.5, ink)
        boxes.paint(batch, self._dot, ratio)

    def _paint_strum_lane(self, batch: QuadBatch, lane: QRectF, now: float, start: float, end: float,
                          seconds_to_x: float, ratio: float) -> None:
        strums = self.scene.strums
        self._paint_chord_names(batch, lane, start, end, seconds_to_x, ratio)
        if not len(strums):
            self._caption.add_text(batch, translate("StringViewer", "No chords to strum in this part"),
                                   lane.left() + lane.width() * 0.3, lane.center().y() + 4, theme.TEXT_FAINT, ratio)
            return
        middle = lane.top() + 28 + (lane.height() - 28) / 2
        first = int(np.searchsorted(strums.times, start - strums.unit, side="left"))
        last = int(np.searchsorted(strums.times, end, side="right"))
        for stroke in range(first, last):
            time = float(strums.times[stroke])
            x = lane.left() + (time - start) * seconds_to_x
            is_current = time <= now < time + strums.unit
            ink = self.color if is_current else theme.TEXT_FAINT if time < now else theme.TEXT
            if is_current:
                highlight = QColor(self.color)
                highlight.setAlpha(40)
                batch.add_rect(x - 16, middle - 26, 32, 52, highlight, 6.0)
            arrow = "↓" if strums.is_down[stroke] else "↑"
            self._centered(self._arrows, batch, arrow, x, middle + 9, ink, ratio)

    def _paint_note_lane(self, batch: QuadBatch, lane: QRectF, now: float, start: float, end: float,
                         seconds_to_x: float, ratio: float) -> None:
        notes = self.scene.notes
        middle = lane.top() + 22 + (lane.height() - 22) / 2
        boxes = LaneBoxes(self.color, theme.SURFACE_RAISED, 6.0)
        for index in self._visible_notes(start, end):
            y = middle + self._lane_row_offset(int(index))
            note_start, note_end = float(notes.starts[index]), float(notes.ends[index])
            x0 = lane.left() + (note_start - start) * seconds_to_x
            x1 = lane.left() + (note_end - start) * seconds_to_x
            is_sounding = note_start <= now < note_end
            is_past = note_end <= now
            string = NOTE_NAMES[self.scene.tuning[int(notes.strings[index])] % 12]
            if self.labels == NOTES:
                label = note_name(int(notes.pitches[index]))
            else:
                label = f"{string} {int(notes.fingers[index])}"
            ink = DOT_INK if is_sounding else theme.TEXT_FAINT if is_past else theme.TEXT
            box = self._dot.entry(label, ink, ratio).logical_width + 2 * TAB_NOTE_PADDING
            if x1 > x0 + box and not is_past:
                boxes.add_trail(x0 + box, y - 2, x1 - x0 - box, 4)
            boxes.add_box(x0, y - 13, box, 26, is_sounding)
            boxes.add_label(label, x0 + TAB_NOTE_PADDING, y + 4.5, ink)
        boxes.paint(batch, self._dot, ratio)

    def _lane_row_offset(self, index: int) -> float:
        """Las frotadas apilan la doble cuerda debajo de la nota de la línea; el bajo va en una sola fila."""
        if not self.is_bowed:
            return 0.0
        notes = self.scene.notes
        event = int(np.searchsorted(notes.event_first, index, side="right")) - 1
        size = int(notes.event_first[event + 1] - notes.event_first[event])
        return (index - int(notes.event_first[event]) - (size - 1) / 2) * LANE_ROW_SPACING

    @staticmethod
    def _centered(atlas: TextAtlas, batch: QuadBatch, text: str, x: float, baseline: float, color: QColor,
                  ratio: float) -> None:
        width = atlas.entry(text, color, ratio).logical_width
        atlas.add_text(batch, text, x - width / 2, baseline, color, ratio)


class StringViewerWidget(StringViewerScene, RhiCanvas):
    """Un visor de cuerdas en su widget QRhi: clic en el carril para buscar, rueda para el zoom del tiempo."""

    seek_requested = Signal(float)

    def __init__(self, clock: PlaybackClock, kind: str, parent: QWidget | None = None) -> None:
        RhiCanvas.__init__(self, parent)
        self._init_strings(clock, kind)
        self.setMinimumHeight(140)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def sizeHint(self) -> QSize:
        return QSize(1100, 420)

    def set_string_scene(self, scene: StringScene) -> None:
        StringViewerScene.set_string_scene(self, scene)
        self.clear_render_error()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        seconds = self.seek_time_at(event.position().x(), event.position().y())
        if seconds is not None:
            self.seek_requested.emit(max(0.0, seconds))

    def wheelEvent(self, event: QWheelEvent) -> None:
        steps = event.angleDelta().y() / 120
        if steps:
            self.zoom(steps)


class OffscreenStringViewer(StringViewerScene, OffscreenSurface):
    """Un visor de cuerdas fuera de pantalla (motor de visores, F10)."""

    def __init__(self, kind: str) -> None:
        self._init_offscreen()
        self._init_strings(self.offscreen_clock, kind)
