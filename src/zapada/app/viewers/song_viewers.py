"""Las notas, la letra y las opciones de los visores de batería, voz y karaoke y la altura escrita o real del
pentagrama (VIS-16, VIS-17, VIS-18, LYR-06, LYR-07). La vista de obra le pasa en cada cambio de capas qué parte y qué
notas muestra cada visor; esta clase arma lo que dibuja cada uno, lo guarda en caché, dice el aviso de cada barra y
guarda sus opciones (las de los visores, por obra en view.json `stage.viewer_options` como las de los demás visores de
familia; las del karaoke, en los ajustes de la app)."""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor

from zapada.app.settings import AppSettings
from zapada.app.tasks.error_messages import error_text, exception_text
from zapada.app.ui import theme
from zapada.app.ui.track_visuals import track_color
from zapada.app.viewers.drums.drum_viewer import DrumHits, build_drum_hits
from zapada.app.viewers.piano.keyboard import HandNoteIndex
from zapada.app.viewers.song_viewer_options import STAFF_PITCH_CONCERT, KaraokeSettingsDialog
from zapada.app.viewers.viewer_catalog import (
    DRUM_VIEWER,
    KARAOKE_VIEWER,
    STAFF_VIEWER,
    VOICE_VIEWER,
    find_instrument,
    is_main_part,
)
from zapada.app.viewers.voice.karaoke_style import KaraokeStyle
from zapada.app.viewers.voice.lyrics_timeline import LyricLine, read_lyric_lines
from zapada.app.viewers.voice.voice_viewer import PitchCurve, VoiceNotes, build_voice_notes, read_pitch_curve
from zapada.app.work.view_state import (
    NOTES_OPTION,
    NOTES_OWN,
    SONG_VIEWER_OPTIONS,
    ViewerOptions,
    resolve_voice_mode,
    song_viewer_option,
    song_viewer_options,
)
from zapada.app.work.wait_session import VOICE_INPUT_OWNER, MicrophoneService
from zapada.audio.playback_clock import PlaybackClock
from zapada.errors import CodedError
from zapada.instruments.model import Instrument
from zapada.works.parts import Part
from zapada.works.work import WorkPaths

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


def voice_instrument(part: Part | None) -> Instrument | None:
    """La ficha de la parte si es una voz (da el rango del visor de voz); leída en otra cosa (un bajo, el piano), None:
    la grilla sale de las notas y no se corre de octava."""
    instrument = None if part is None else find_instrument(part.instrument)
    return instrument if instrument is not None and instrument.family == VOICE_FAMILY else None


def build_part_voice_notes(index: HandNoteIndex | None, instrument: Instrument | None, transpose: int,
                           line_indexes: tuple[HandNoteIndex | None, ...] = ()) -> VoiceNotes:
    """Las barras del visor de voz con las notas de la parte (TRK-13: transpuestas); sin notas, vacías. Con una
    sección partida (`line_indexes`, la más aguda primero), las notas de sus líneas, cada una con su número."""
    loaded = [(line, notes) for line, notes in enumerate(line_indexes, 1) if notes is not None and len(notes.starts)]
    if loaded:
        return build_voice_notes(np.concatenate([notes.starts for _, notes in loaded]),
                                 np.concatenate([notes.ends for _, notes in loaded]),
                                 np.concatenate([notes.pitches for _, notes in loaded]), instrument, transpose,
                                 np.concatenate([np.full(len(notes.starts), line) for line, notes in loaded]))
    if index is None:
        return build_voice_notes(np.zeros(0), np.zeros(0), np.zeros(0, dtype=np.int32), instrument, transpose)
    return build_voice_notes(index.starts, index.ends, index.pitches, instrument, transpose)


def build_part_drum_hits(index: HandNoteIndex | None) -> DrumHits:
    """Los golpes del visor de batería con las notas GM de la parte; sin notas, ninguno."""
    return DrumHits() if index is None else build_drum_hits(index.starts, index.pitches, index.velocities)


class SongViewers(QObject):
    """Datos y opciones de los visores de batería, voz y karaoke y la altura del pentagrama."""

    options_changed = Signal()
    staff_offset_changed = Signal()
    message_posted = Signal(str)

    def __init__(self, stage, settings: AppSettings, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.stage = stage
        self.settings = settings
        self._options: ViewerOptions = {}
        self.lines: list[LyricLine] = []
        self._lyrics_key: tuple | None = None
        self._drum_key: tuple | None = None
        self._voice_key: tuple | None = None
        self._curve_cache: dict[Path, tuple[int | None, PitchCurve | None]] = {}
        self.voice_notes = VoiceNotes()
        self.staff_part: Part | None = None
        self.microphone: MicrophoneService | None = None
        self.clock: PlaybackClock | None = None
        self.settings_dialog: KaraokeSettingsDialog | None = None
        self.stage.karaoke.set_style(settings.karaoke_style)
        self.stage.voice_karaoke.set_style(settings.karaoke_style)
        self._connect_options()

    def _connect_options(self) -> None:
        stage = self.stage
        stage.drum_options.layout_chosen.connect(self._on_drum_layout)
        stage.drum_options.hidden_lanes_changed.connect(self._on_hidden_lanes)
        stage.drum_options.kit_toggled.connect(self._on_drum_kit)
        stage.drum_options.zoom.zoom_in_button.clicked.connect(lambda: stage.drums.zoom(1))
        stage.drum_options.zoom.zoom_out_button.clicked.connect(lambda: stage.drums.zoom(-1))
        stage.voice_options.mode_chosen.connect(self._on_voice_mode)
        stage.voice_options.lyrics_toggled.connect(self._on_voice_lyrics)
        stage.voice_options.curve_toggled.connect(self._on_voice_curve)
        stage.voice_options.my_voice_toggled.connect(self._on_my_voice)
        stage.voice_options.my_voice_bars_requested.connect(self._on_my_voice_bars_requested)
        stage.notes_modes.mode_applied.connect(self._on_notes_mode_applied)
        stage.voice_options.zoom.zoom_in_button.clicked.connect(lambda: stage.voice.zoom(1))
        stage.voice_options.zoom.zoom_out_button.clicked.connect(lambda: stage.voice.zoom(-1))
        stage.karaoke_options.settings_button.clicked.connect(self.show_karaoke_settings)
        stage.staff_pitch_options.pitch_chosen.connect(self._on_staff_pitch)

    # Opciones.
    def option(self, viewer: str, name: str):
        return song_viewer_option(self._options, viewer, name)

    def options(self) -> ViewerOptions:
        """Las opciones elegidas (sin las de omisión) para view.json `stage.viewer_options`."""
        return {viewer: dict(values) for viewer, values in self._options.items()}

    def set_options(self, options: ViewerOptions) -> None:
        """Las opciones guardadas de la obra (las de estos visores, de todas las de view.json), sin avisar."""
        self._options = {viewer: {name: value for name, value in values.items() if name != NOTES_OPTION}
                         for viewer, values in options.items() if viewer in SONG_VIEWER_OPTIONS}
        self._options = {viewer: values for viewer, values in self._options.items() if values}
        stage = self.stage
        layout_name, hidden_lanes = self.option(DRUM_VIEWER, "layout"), self.option(DRUM_VIEWER, "hidden_lanes")
        is_kit_visible = self.option(DRUM_VIEWER, "kit")
        stage.drum_options.set_options(layout_name, hidden_lanes, is_kit_visible)
        stage.drums.set_layout(layout_name)
        stage.drums.set_hidden_lanes(hidden_lanes)
        stage.drums.set_kit_visible(is_kit_visible)
        is_lyrics_visible, is_curve_visible = self.option(VOICE_VIEWER, "lyrics"), self.option(VOICE_VIEWER,
                                                                                              "original_curve")
        stage.voice_options.set_options(is_lyrics_visible, is_curve_visible)
        stage.voice.set_lyrics_visible(is_lyrics_visible)
        stage.voice.set_curve_visible(is_curve_visible)
        self._apply_voice_mode()
        self._refresh_staff_options()

    def _change_option(self, viewer: str, name: str, value) -> None:
        """Guarda una opción (sin las de omisión, como en view.json) y avisa."""
        values = {**self._options.get(viewer, {}), name: list(value) if isinstance(value, tuple) else value}
        self._options[viewer] = song_viewer_options(viewer, values)
        if not self._options[viewer]:
            del self._options[viewer]
        self.options_changed.emit()

    def _on_drum_layout(self, layout_name: str) -> None:
        self.stage.drums.set_layout(layout_name)
        self._change_option(DRUM_VIEWER, "layout", layout_name)

    def _on_hidden_lanes(self, lanes: tuple) -> None:
        self.stage.drums.set_hidden_lanes(lanes)
        self.stage.drum_options.set_options(self.option(DRUM_VIEWER, "layout"), tuple(lanes),
                                            self.option(DRUM_VIEWER, "kit"))
        self._change_option(DRUM_VIEWER, "hidden_lanes", tuple(lanes))

    def voice_mode(self) -> str:
        """El modo del visor de voz que se ve: el elegido o, sin elegir, Ambos con letra y Rollo sin ella."""
        return resolve_voice_mode(self.option(VOICE_VIEWER, "mode"), bool(self.lines))

    def _apply_voice_mode(self) -> None:
        mode = self.voice_mode()
        self.stage.voice_panel.set_mode(mode)
        self.stage.voice_options.set_mode(mode)

    def choose_voice_mode(self, mode: str) -> None:
        """Elige el modo del visor de voz desde la paleta (igual que el selector de su barra)."""
        self._on_voice_mode(mode)

    def _on_voice_mode(self, mode: str) -> None:
        self._change_option(VOICE_VIEWER, "mode", mode)
        self._apply_voice_mode()

    def _on_drum_kit(self, is_visible: bool) -> None:
        self.stage.drums.set_kit_visible(is_visible)
        self._change_option(DRUM_VIEWER, "kit", is_visible)

    def _on_voice_lyrics(self, is_visible: bool) -> None:
        self.stage.voice.set_lyrics_visible(is_visible)
        self._change_option(VOICE_VIEWER, "lyrics", is_visible)

    def _on_voice_curve(self, is_visible: bool) -> None:
        self.stage.voice.set_curve_visible(is_visible)
        self._change_option(VOICE_VIEWER, "original_curve", is_visible)

    def attach_microphone(self, microphone: MicrophoneService, clock: PlaybackClock) -> None:
        """El micrófono de la práctica y el reloj de la obra: Mi voz dibuja sus lecturas mientras suena."""
        self.microphone = microphone
        self.clock = clock
        microphone.pitch_received.connect(self._on_sung_pitch)

    def is_my_voice_on(self) -> bool:
        return self.stage.voice_options.my_voice_button.isChecked()

    def _on_notes_mode_applied(self, viewer: str, mode: str) -> None:
        if viewer == VOICE_VIEWER:
            self.stage.voice_options.set_notes_mode(mode)

    def toggle_my_voice(self) -> None:
        """Mi voz desde la paleta: en Scroll o Falling hace lo mismo que tocar el chip."""
        options = self.stage.voice_options
        if options.is_my_voice_blocked:
            self._on_my_voice_bars_requested()
        else:
            options.my_voice_button.toggle()

    def _on_my_voice_bars_requested(self) -> None:
        """Mi voz tocado en Scroll o Falling: el visor vuelve a Barras y Mi voz se prende."""
        self.stage.notes_modes.choose(VOICE_VIEWER, NOTES_OWN)
        self.stage.voice_options.my_voice_button.setChecked(True)

    def _on_my_voice(self, is_visible: bool) -> None:
        """Mi voz: abre el micrófono (uno solo, compartido con el modo espera) o lo suelta; si no se puede abrir, se
        apaga y avisa."""
        voice = self.stage.voice
        if self.microphone is None:
            return
        if is_visible and not self.microphone.acquire(VOICE_INPUT_OWNER):
            self.message_posted.emit(error_text(self.microphone.error) if self.microphone.error else self.tr("The microphone could not be opened"))
            button = self.stage.voice_options.my_voice_button
            button.blockSignals(True)
            button.setChecked(False)
            button.blockSignals(False)
            return
        voice.set_my_voice_visible(is_visible)
        if not is_visible:
            self.microphone.release(VOICE_INPUT_OWNER)

    def _on_sung_pitch(self, sung) -> None:
        if self.is_my_voice_on() and self.clock is not None and self.clock.state().is_playing:
            self.stage.voice.add_my_voice_point(sung.time, sung.midi)

    def _on_staff_pitch(self, pitch: str) -> None:
        self._change_option(STAFF_VIEWER, "pitch", pitch)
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
        return staff_pitch_offset(self.staff_part, self.option(STAFF_VIEWER, "pitch"))

    def _refresh_staff_options(self) -> None:
        part = self.staff_part
        instrument = None if part is None or is_main_part(part) else find_instrument(part.instrument)
        is_transposing = instrument is not None and instrument.transposition != 0
        self.stage.staff_pitch_options.set_state(self.option(STAFF_VIEWER, "pitch"), is_transposing)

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
        self.stage.voice_karaoke.set_style(style)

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
        self.stage.voice_karaoke.set_lines(self.lines)
        self.stage.voice.set_lyrics(self.lines)
        self._apply_voice_mode()

    def apply(self, paths: WorkPaths | None, parts: dict[str, Part | None], indexes: dict[str, HandNoteIndex | None],
              transpose: int, line_indexes: tuple[HandNoteIndex | None, ...] = ()) -> None:
        """Lo que muestra cada visor en el escenario: la parte de su lugar con sus notas (TRK-13: transpuestas) y, en
        la voz, las líneas de la sección si la parte está partida."""
        shown = self.stage.shown_viewers()
        if KARAOKE_VIEWER in shown or VOICE_VIEWER in shown:
            self.load_lyrics(paths)
        if DRUM_VIEWER in shown:
            self._apply_drums(parts.get(DRUM_VIEWER), indexes.get(DRUM_VIEWER))
        if VOICE_VIEWER in shown:
            self._apply_voice(paths, parts.get(VOICE_VIEWER), indexes.get(VOICE_VIEWER), transpose, line_indexes)

    @staticmethod
    def part_color(part: Part | None) -> QColor:
        return QColor(theme.RIGHT_HAND if is_main_part(part) else track_color(part.track))

    def _apply_drums(self, part: Part | None, index: HandNoteIndex | None) -> None:
        """Los golpes de la parte; la regla la pone la vista de obra con los compases (`DrumScene.set_measure_times`)."""
        key = (id(index), None if index is None else len(index.starts))
        if key != self._drum_key:
            self._drum_key = key
            self.stage.drums.set_hits(build_part_drum_hits(index))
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
                     transpose: int, line_indexes: tuple[HandNoteIndex | None, ...] = ()) -> None:
        """La voz de la parte con el rango de su ficha si es una voz (`voice_instrument`) y su curva original."""
        instrument = voice_instrument(part)
        curve = self._pitch_curve(paths, part)
        key = (id(index), None if index is None else len(index.starts), None if instrument is None
               else instrument.id, transpose, id(curve),
               tuple((id(notes), None if notes is None else len(notes.starts)) for notes in line_indexes))
        if key != self._voice_key:
            self._voice_key = key
            self.voice_notes = build_part_voice_notes(index, instrument, transpose, line_indexes)
            self.stage.voice.set_voice(self.voice_notes, curve)
        self.stage.voice.set_note_color(self.part_color(part))

    # Barras.
    def notice(self, viewer: str) -> str:
        """El aviso de la barra de uno de estos visores (vacío si no hay)."""
        is_missing_lyrics = not self.lines and (viewer == KARAOKE_VIEWER
                                                or (viewer == VOICE_VIEWER and self.voice_mode() != "roll"))
        if viewer == VOICE_VIEWER and self.voice_notes.octave_shift:
            return self.tr("Octave shift {octaves:+d}: the part does not fit this voice").format(
                octaves=self.voice_notes.octave_shift)
        if is_missing_lyrics:
            return self.tr("No lyrics yet: transcribe them from the Jobs panel")
        return ""

    def repaint(self, is_shown) -> None:
        """Repinta los visores que están en el escenario (`is_shown(viewer)`)."""
        for viewer, canvas in self.stage.song_canvases.items():
            if is_shown(viewer):
                canvas.update()
        if is_shown(VOICE_VIEWER):
            self.stage.voice_karaoke.update()
