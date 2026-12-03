"""Las notas, la letra y las opciones de los visores de batería, voz y karaoke y la altura escrita o real del
pentagrama (VIS-16, VIS-17, VIS-18, LYR-06, LYR-07). La vista de obra le pasa en cada cambio de capas qué parte y qué
notas muestra cada visor; esta clase arma lo que dibuja cada uno, lo guarda en caché, dice el aviso de cada barra y
guarda sus opciones (las de los visores, por obra en view.json; las del karaoke, en los ajustes de la app)."""
from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor

from zapada.app import theme
from zapada.app.drum_viewer import DrumHits, build_drum_hits
from zapada.app.error_messages import exception_text
from zapada.app.karaoke_style import KaraokeStyle
from zapada.app.keyboard import HandNoteIndex
from zapada.app.lyrics_timeline import LyricLine, read_lyric_lines
from zapada.app.settings import AppSettings
from zapada.app.song_viewer_options import STAFF_PITCH_CONCERT, KaraokeSettingsDialog
from zapada.app.track_visuals import track_color
from zapada.app.view_state import ViewerOptions
from zapada.app.viewer_catalog import (
    DRUM_VIEWER, KARAOKE_VIEWER, STAFF_VIEWER, VOICE_VIEWER, find_instrument, is_main_part,
)
from zapada.app.voice_viewer import PitchCurve, VoiceNotes, build_voice_notes, read_pitch_curve
from zapada.errors import CodedError
from zapada.parts import Part
from zapada.work import WorkPaths

logger = logging.getLogger(__name__)

VOICE_FAMILY = "voice"


def file_stamp(path: Path) -> int | None:
    """La fecha de un archivo en nanosegundos, None si no existe."""
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return None


def staff_pitch_offset(part: Part | None, pitch: str) -> int:
    """Cuánto se corre el pentagrama para mostrar la altura escrita: lo contrario de la transposición de la ficha
    (sonido real menos escrito). Con altura real, o con un instrumento que suena como se escribe, nada."""
    if part is None or is_main_part(part) or pitch == STAFF_PITCH_CONCERT:
        return 0
    instrument = find_instrument(part.instrument)
    return 0 if instrument is None else -instrument.transposition


class SongViewers(QObject):
    """Datos y opciones de los visores de batería, voz y karaoke y la altura del pentagrama."""

    options_changed = Signal()
    staff_offset_changed = Signal()
    message_posted = Signal(str)

    def __init__(self, stage, settings: AppSettings, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.stage = stage
        self.settings = settings
        self.options = ViewerOptions()
        self.lines: list[LyricLine] = []
        self._lyrics_key: tuple | None = None
        self._drum_key: tuple | None = None
        self._voice_key: tuple | None = None
        self._curve_cache: dict[Path, tuple[int | None, PitchCurve | None]] = {}
        self.voice_notes = VoiceNotes()
        self.staff_part: Part | None = None
        self.settings_dialog: KaraokeSettingsDialog | None = None
        self.stage.karaoke.set_style(settings.karaoke_style)
        self._connect_options()

    def _connect_options(self) -> None:
        stage = self.stage
        stage.drum_options.layout_chosen.connect(self._on_drum_layout)
        stage.drum_options.hidden_lanes_changed.connect(self._on_hidden_lanes)
        stage.drum_options.zoom.zoom_in_button.clicked.connect(lambda: stage.drums.zoom(1))
        stage.drum_options.zoom.zoom_out_button.clicked.connect(lambda: stage.drums.zoom(-1))
        stage.voice_options.lyrics_toggled.connect(self._on_voice_lyrics)
        stage.voice_options.curve_toggled.connect(self._on_voice_curve)
        stage.voice_options.zoom.zoom_in_button.clicked.connect(lambda: stage.voice.zoom(1))
        stage.voice_options.zoom.zoom_out_button.clicked.connect(lambda: stage.voice.zoom(-1))
        stage.karaoke_options.settings_button.clicked.connect(self.show_karaoke_settings)
        stage.staff_pitch_options.pitch_chosen.connect(self._on_staff_pitch)

    # Opciones.
    def set_options(self, options: ViewerOptions) -> None:
        """Las opciones guardadas de la obra, sin avisar."""
        self.options = options
        stage = self.stage
        stage.drum_options.set_options(options.drum_layout, options.hidden_drum_lanes)
        stage.drums.set_layout(options.drum_layout)
        stage.drums.set_hidden_lanes(options.hidden_drum_lanes)
        stage.voice_options.set_options(options.is_voice_lyrics_visible, options.is_voice_curve_visible)
        stage.voice.set_lyrics_visible(options.is_voice_lyrics_visible)
        stage.voice.set_curve_visible(options.is_voice_curve_visible)
        self._refresh_staff_options()

    def _change_options(self, **changes) -> None:
        self.options = replace(self.options, **changes)
        self.options_changed.emit()

    def _on_drum_layout(self, layout_name: str) -> None:
        self.stage.drums.set_layout(layout_name)
        self._change_options(drum_layout=layout_name)

    def _on_hidden_lanes(self, lanes: tuple) -> None:
        self.stage.drums.set_hidden_lanes(lanes)
        self.stage.drum_options.set_options(self.options.drum_layout, tuple(lanes))
        self._change_options(hidden_drum_lanes=tuple(lanes))

    def _on_voice_lyrics(self, is_visible: bool) -> None:
        self.stage.voice.set_lyrics_visible(is_visible)
        self._change_options(is_voice_lyrics_visible=is_visible)

    def _on_voice_curve(self, is_visible: bool) -> None:
        self.stage.voice.set_curve_visible(is_visible)
        self._change_options(is_voice_curve_visible=is_visible)

    def _on_staff_pitch(self, pitch: str) -> None:
        self._change_options(staff_pitch=pitch)
        self._refresh_staff_options()
        self.staff_offset_changed.emit()

    # Pentagrama.
    def set_staff_part(self, part: Part | None) -> bool:
        """La parte del pentagrama; True si con ella cambia el corrimiento de altura escrita."""
        before = self.staff_offset()
        self.staff_part = part
        self._refresh_staff_options()
        return self.staff_offset() != before

    def staff_offset(self) -> int:
        return staff_pitch_offset(self.staff_part, self.options.staff_pitch)

    def _refresh_staff_options(self) -> None:
        part = self.staff_part
        instrument = None if part is None or is_main_part(part) else find_instrument(part.instrument)
        is_transposing = instrument is not None and instrument.transposition != 0
        self.stage.staff_pitch_options.set_state(self.options.staff_pitch, is_transposing)

    # Karaoke.
    def show_karaoke_settings(self) -> None:
        if self.settings_dialog is None:
            self.settings_dialog = KaraokeSettingsDialog(self.settings.karaoke_style, self.stage.window())
            self.settings_dialog.style_changed.connect(self.set_karaoke_style)
        else:
            self.settings_dialog.show_style(self.settings.karaoke_style)
        self.settings_dialog.show()
        self.settings_dialog.raise_()

    def set_karaoke_style(self, style: KaraokeStyle) -> None:
        self.settings.karaoke_style = style
        self.stage.karaoke.set_style(style)

    # Notas y letra.
    def load_lyrics(self, paths: WorkPaths | None) -> None:
        """Lee la letra de la obra si cambió desde la última vez (o la olvida si la obra no tiene)."""
        path = None if paths is None else paths.lyrics_file
        key = None if path is None else (path, file_stamp(path))
        if key == self._lyrics_key:
            return
        self._lyrics_key = key
        try:
            self.lines = [] if path is None else read_lyric_lines(path)
        except CodedError as error:
            logger.error("No se pudo leer la letra %s: %s", path, error)
            self.message_posted.emit(self.tr("Could not read the lyrics: {error}").format(error=exception_text(error)))
            self.lines = []
        self.stage.karaoke.set_lines(self.lines)
        self.stage.voice.set_lyrics(self.lines)

    def apply(self, paths: WorkPaths | None, parts: dict[str, Part | None], indexes: dict[str, HandNoteIndex | None],
              transpose: int) -> None:
        """Lo que muestra cada visor en el escenario: la parte de su lugar con sus notas (TRK-13: transpuestas)."""
        shown = self.stage.shown_viewers()
        if KARAOKE_VIEWER in shown or VOICE_VIEWER in shown:
            self.load_lyrics(paths)
        if DRUM_VIEWER in shown:
            self._apply_drums(parts.get(DRUM_VIEWER), indexes.get(DRUM_VIEWER))
        if VOICE_VIEWER in shown:
            self._apply_voice(paths, parts.get(VOICE_VIEWER), indexes.get(VOICE_VIEWER), transpose)

    @staticmethod
    def part_color(part: Part | None) -> QColor:
        return QColor(theme.ACCENT if is_main_part(part) else track_color(part.track))

    def _apply_drums(self, part: Part | None, index: HandNoteIndex | None) -> None:
        """Los golpes de la parte; la regla la pone la vista de obra con los compases (`DrumScene.set_measure_times`)."""
        key = (id(index), None if index is None else len(index.starts))
        if key != self._drum_key:
            self._drum_key = key
            hits = DrumHits() if index is None else build_drum_hits(index.starts, index.pitches, index.velocities)
            self.stage.drums.set_hits(hits)
        self.stage.drums.set_note_color(self.part_color(part))

    def _pitch_curve(self, paths: WorkPaths | None, part: Part | None) -> PitchCurve | None:
        """La curva de la voz original de la parte (solo las pistas transcriptas la tienen), leída una vez por fecha
        del archivo."""
        if paths is None or part is None or is_main_part(part) or not part.has_notes:
            return None
        path = paths.notes_file(part.notes_source)
        stamp = file_stamp(path)
        cached = self._curve_cache.get(path)
        if cached is not None and cached[0] == stamp:
            return cached[1]
        try:
            curve = read_pitch_curve(path) if stamp is not None else None
        except CodedError as error:
            logger.error("No se pudo leer la curva de la voz %s: %s", path, error)
            self.message_posted.emit(self.tr("Could not read the pitch of the voice: {error}").format(
                error=exception_text(error)))
            curve = None
        self._curve_cache[path] = (stamp, curve)
        return curve

    def _apply_voice(self, paths: WorkPaths | None, part: Part | None, index: HandNoteIndex | None,
                     transpose: int) -> None:
        """La ficha de la parte da el rango solo si es una voz; leída en otra cosa (un bajo, el piano), la grilla
        sale de las notas y no se corre de octava."""
        instrument = None if part is None else find_instrument(part.instrument)
        voice_instrument = instrument if instrument is not None and instrument.family == VOICE_FAMILY else None
        curve = self._pitch_curve(paths, part)
        key = (id(index), None if index is None else len(index.starts), None if voice_instrument is None
               else voice_instrument.id, transpose, id(curve))
        if key != self._voice_key:
            self._voice_key = key
            if index is None:
                self.voice_notes = build_voice_notes(np.zeros(0), np.zeros(0), np.zeros(0, dtype=np.int32),
                                                     voice_instrument, transpose)
            else:
                self.voice_notes = build_voice_notes(index.starts, index.ends, index.pitches, voice_instrument,
                                                     transpose)
            self.stage.voice.set_voice(self.voice_notes, curve)
        self.stage.voice.set_note_color(self.part_color(part))

    # Barras.
    def notice(self, viewer: str) -> str:
        """El aviso de la barra de uno de estos visores (vacío si no hay)."""
        if viewer == VOICE_VIEWER and self.voice_notes.octave_shift:
            return self.tr("Octave shift {octaves:+d}: the part does not fit this voice").format(
                octaves=self.voice_notes.octave_shift)
        if viewer == KARAOKE_VIEWER and not self.lines:
            return self.tr("No lyrics yet: transcribe them from the Jobs panel")
        return ""

    def repaint(self) -> None:
        shown = self.stage.shown_viewers()
        for viewer, widget in ((DRUM_VIEWER, self.stage.drums), (VOICE_VIEWER, self.stage.voice),
                               (KARAOKE_VIEWER, self.stage.karaoke)):
            if viewer in shown:
                widget.update()
