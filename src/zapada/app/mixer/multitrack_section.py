"""La vista multipista dentro de la vista de obra: arma los carriles de la obra abierta, lee en segundo plano su onda,
sus notas, la letra y los acordes, sigue la cola de trabajos para el estado de cada carril y es el mezclador: M, S,
volumen y Yo toco de cada cabecera van al mismo estado de la mezcla que el panel Pistas y Yo toco de la barra."""
from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal

from zapada.app.mixer.lane_transcription import LaneNotes, LaneTranscription
from zapada.app.mixer.mix_view import MixSection
from zapada.app.mixer.mixer_dock import MixerDock
from zapada.app.mixer.multitrack_canvas import CHORDS_ROW_KEY, SECTIONS_ROW_KEY
from zapada.app.mixer.multitrack_lanes import LaneContent, LyricSyllable, build_lyric_syllables
from zapada.app.mixer.multitrack_view import MultitrackView
from zapada.app.player.controller import PlayerController
from zapada.app.tasks.jobs import Job, JobQueue, JobStatus
from zapada.app.tasks.pipeline_runner import CHORDS_STAGE, STRUCTURE_STAGE
from zapada.app.ui.live_text import translate
from zapada.app.ui.workers import KeyedTasks, LatestTask
from zapada.app.viewers.drums.drum_viewer import DrumHits
from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.note_sources import read_note_source
from zapada.app.viewers.song_viewers import build_part_drum_hits
from zapada.app.viewers.viewer_menus import instrument_name, part_color, part_icon, part_name
from zapada.app.viewers.voice.lyrics_timeline import read_lyric_lines
from zapada.app.viewers.voice.voice_viewer import PitchCurve, read_pitch_curve
from zapada.app.work.stage_slots import StageSlots
from zapada.audio.mix_state import MixState, PartMode
from zapada.audio.track_peaks import TrackPeaks, level_at, load_track_peaks
from zapada.audio.track_tree import audible_tracks, find_node, part_choice, track_ids, track_settings, walk
from zapada.chords.document import ChordsDocument, chord_spans_on_moments, document_key, restyle_chords
from zapada.errors import CodedError
from zapada.score.harmony import Key
from zapada.separation.stems import LEAD_VOCALS_STEM
from zapada.structure.document import Section
from zapada.works.annotations import Annotation
from zapada.works.multitrack import (
    DRAWING_DRUMS,
    DRAWING_GUITAR,
    DRAWING_VOICE,
    ChordSpan,
    Lane,
    Strums,
    build_lanes,
    chord_moments,
    find_strums,
    is_multitrack,
    read_chord_spans,
    read_work_chords,
)
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)


@dataclass
class LaneNotesData:
    """Lo que se lee de las notas de un carril en segundo plano."""

    notes: HandNoteIndex | None = None
    drum_hits: DrumHits | None = None
    pitch_curve: PitchCurve | None = None
    syllables: list[LyricSyllable] = field(default_factory=list)
    strums: Strums | None = None


@dataclass(frozen=True)
class WorkChords:
    """La fila global de acordes, su tonalidad y los acordes propios de cada carril de guitarra."""

    chords: list[ChordSpan]
    key: Key | None
    lane_chords: dict[str, list[ChordSpan]]


def audio_stamp(audio_file: Path | None) -> tuple | None:
    """La identidad de la pista en disco (ruta, tamaño y fecha): si se rehace la separación cambia y la onda en
    memoria se vuelve a calcular, como la caché del disco."""
    if audio_file is None:
        return None
    try:
        status = audio_file.stat()
    except OSError:
        return None
    return audio_file, status.st_size, status.st_mtime_ns


def lyrics_track(lanes: Sequence[Lane]) -> str:
    """El carril que lleva la letra: la voz principal, si no las voces, si no el primer carril de voz."""
    voices = [lane.track for lane in lanes if lane.drawing == DRAWING_VOICE]
    for track in (LEAD_VOCALS_STEM, "vocals"):
        if track in voices:
            return track
    return voices[0] if voices else ""


def _read_layer(paths: WorkPaths, lane: Lane, layer: str, read, *arguments):
    """Lee una capa del carril (curva, letra); si su archivo está roto, el carril solo pierde esa capa y se registra."""
    try:
        return read(*arguments)
    except (CodedError, OSError) as error:
        logger.error("Obra %s: no se pudo leer %s del carril %s: %s", paths.root, layer, lane.track, error)
        return None


def load_lanes_notes(paths: WorkPaths, lanes: Sequence[Lane]) -> dict[str, LaneNotesData]:
    """Corre en segundo plano: las notas de cada carril que las tiene (con los golpes de la batería, la curva y la
    letra de la voz y los rasgueos de la guitarra). Un carril con su archivo roto queda sin notas y se registra."""
    loaded: dict[str, LaneNotesData] = {}
    lyrics_lane = lyrics_track(lanes)
    for lane in lanes:
        data = LaneNotesData()
        if lane.has_notes:
            notes_path = paths.notes_file(lane.notes_source)
            try:
                source = read_note_source(lane.notes_source, notes_path,
                                          paths.score_dir / f"{lane.notes_source}.tempo.json")
            except (CodedError, OSError, ValueError, KeyError, TypeError) as error:
                logger.error("Obra %s: no se pudieron leer las notas del carril %s: %s", paths.root, lane.track, error)
            else:
                data.notes = HandNoteIndex.from_arrays(source.arrays)
                if lane.drawing == DRAWING_DRUMS:
                    data.drum_hits = build_part_drum_hits(data.notes)
                elif lane.drawing == DRAWING_VOICE:
                    data.pitch_curve = _read_layer(paths, lane, "la curva de afinación", read_pitch_curve, notes_path)
                elif lane.drawing == DRAWING_GUITAR:
                    data.strums = find_strums(data.notes.starts, data.notes.ends, data.notes.pitches)
        if lane.track == lyrics_lane:
            lines = _read_layer(paths, lane, "la letra", read_lyric_lines, paths.lyrics_file)
            data.syllables = build_lyric_syllables([syllable for line in lines or [] for syllable in line.syllables])
        loaded[lane.track] = data
    return loaded


def read_lanes_chords(notes: dict[str, HandNoteIndex], harmonic_tracks: Sequence[str], guitar_tracks: Sequence[str],
                      measure_times: np.ndarray, duration: float) -> WorkChords:
    """Corre en segundo plano: la fila global con las notas de los carriles armónicos y los acordes de cada
    guitarra, leídos con la misma tonalidad."""
    note_sets = [(notes[track].starts, notes[track].ends, notes[track].pitches)
                 for track in harmonic_tracks if track in notes]
    chords, key = read_work_chords(note_sets, measure_times, duration)
    moments = chord_moments(measure_times, duration)
    lane_chords = {track: read_chord_spans(notes[track].starts, notes[track].ends, notes[track].pitches, moments, key)
                   for track in guitar_tracks if track in notes}
    return WorkChords(chords, key, lane_chords)


ORIGINAL_LEVELS_INTERVAL_MS = 33


def harmony_status_text(stage: str, job: Job) -> str:
    """Lo que dice una fila vacía de la regla mientras corre el trabajo de `stage`: en cola o con su avance."""
    is_chords = stage == CHORDS_STAGE
    if job.status != JobStatus.RUNNING:
        return translate("Multitrack", "Chords queued") if is_chords else translate("Multitrack", "Sections queued")
    percent = round((job.overall_fraction() or 0.0) * 100)
    template = translate("Multitrack", "Reading chords... {percent} %") if is_chords else translate(
        "Multitrack", "Finding sections... {percent} %")
    return template.format(percent=percent)


class MultitrackSection(QObject):
    """Los carriles de la obra abierta y su mezcla. `open_requested` pide abrir una parte en su visor."""

    open_requested = Signal(str)
    transcribe_requested = Signal(str)
    annotation_requested = Signal(str)

    def __init__(self, controller: PlayerController, mix: MixSection, stage_slots: StageSlots, queue: JobQueue,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.mix = mix
        self.stage_slots = stage_slots
        self.queue = queue
        self.view = MultitrackView(controller.clock)
        self.view.hide()
        self.dock = MixerDock()
        self.dock.hide()
        self.paths: WorkPaths | None = None
        self.lanes: list[Lane] = []
        self.contents: dict[str, LaneContent] = {}
        self._peaks: dict[str, tuple[object, TrackPeaks]] = {}
        self._notes: dict[str, HandNoteIndex] = {}
        self._audio_chords: ChordsDocument | None = None
        self._work_chords: WorkChords | None = None
        self._chord_style = "names"
        self._is_chord_simplified = False
        self._measure_times = np.zeros(0)
        self._measure_numbers = np.zeros(0, dtype=np.int32)
        self.peaks_tasks = KeyedTasks("leer la onda de las pistas", self)
        self.peaks_tasks.finished.connect(self._on_peaks_loaded)
        self.peaks_tasks.failed.connect(self._on_peaks_failed)
        self.notes_task = LatestTask("leer las notas de los carriles", self)
        self.notes_task.finished.connect(self._on_notes_loaded)
        self.notes_task.failed.connect(lambda error: logger.error("Notas de los carriles: %s", error))
        self.chords_task = LatestTask("leer los acordes de la obra", self)
        self.chords_task.finished.connect(self._on_chords_loaded)
        self.chords_task.failed.connect(lambda error: logger.error("Acordes de la obra: %s", error))
        # Con el audio original sonando no hay mezclador de pistas que mida: los vúmetros siguen a los picos ya
        # calculados de cada pista en el cabezal (sin inventar señal) y el maestro a su suma de potencias.
        self._original_levels_timer = QTimer(self)
        self._original_levels_timer.setInterval(ORIGINAL_LEVELS_INTERVAL_MS)
        self._original_levels_timer.timeout.connect(self._update_original_levels)
        self._connect_signals()

    def _connect_signals(self) -> None:
        view = self.view
        player = self.mix.player
        view.mute_toggled.connect(player.set_track_muted)
        view.solo_toggled.connect(player.set_track_solo)
        view.volume_changed.connect(lambda track, percent: player.set_track_gain(track, percent / 100))
        view.mine_toggled.connect(self.set_mine)
        view.pan_changed.connect(lambda track, percent: player.set_track_pan(track, percent / 100))
        dock = self.dock
        dock.mute_toggled.connect(player.set_track_muted)
        dock.solo_toggled.connect(player.set_track_solo)
        dock.volume_changed.connect(lambda track, percent: player.set_track_gain(track, percent / 100))
        dock.pan_changed.connect(lambda track, percent: player.set_track_pan(track, percent / 100))
        dock.eq_changed.connect(player.set_track_eq)
        dock.eq_reset_requested.connect(player.reset_track_eq)
        dock.mine_toggled.connect(self.set_mine)
        dock.open_requested.connect(self.open_requested)
        self.mix.add_click_strip(dock.click_strip)
        view.open_requested.connect(self.open_requested)
        view.annotation_requested.connect(self.annotation_requested)
        view.transcribe_requested.connect(self.transcribe_requested)
        view.seek_requested.connect(self.controller.seek)
        view.loop_requested.connect(self.controller.set_loop)
        self.controller.duration_changed.connect(lambda _duration: self._on_duration_changed())
        player.mix_state_changed.connect(self._on_mix_state_changed)
        player.track_levels_changed.connect(self._on_levels_changed)
        player.track_stereo_levels_changed.connect(self._on_stereo_levels_changed)
        player.master_levels_changed.connect(self.dock.set_master_levels)
        player.levels_cleared.connect(self._on_levels_cleared)
        player.pause_changed.connect(lambda _is_paused: self._sync_original_levels())
        player.mix_state_changed.connect(lambda _state: self._sync_original_levels())

    # Obra ------------------------------------------------------------------------------------------------------

    def is_multitrack(self) -> bool:
        """La obra abre en la multipista: más de 1 instrumento y el mezclador para sus cabeceras."""
        return is_multitrack(self.lanes) and self.mix.is_available()

    def open_work(self, paths: WorkPaths) -> None:
        self.close_work()
        self.view.reset_view()
        self.paths = paths
        self.refresh_work()

    def refresh_work(self) -> None:
        """Rearma los carriles con las partes de la obra (al abrirla o tras un trabajo terminado): la onda en caché se
        conserva y las notas se vuelven a leer."""
        if self.paths is None:
            return
        try:
            self.lanes = build_lanes(self.paths.root, self.stage_slots.parts)
        except CodedError as error:
            logger.error("Obra %s: no se pudieron armar los carriles: %s", self.paths.root, error)
            self.lanes = []
        self.contents = {lane.track: self._build_content(lane) for lane in self.lanes}
        self.view.set_lanes(list(self.contents.values()))
        self.dock.set_lanes(list(self.contents.values()))
        self.mix.chips.set_lanes(tuple(self.contents))
        self._apply_timeline()
        self.refresh_transcriptions()
        for lane in self.lanes:
            stamp = audio_stamp(lane.audio_file)
            cached = self._peaks.get(lane.track)
            if cached is not None and cached[0] == stamp:
                self.contents[lane.track].peaks = cached[1]
            elif lane.audio_file is not None:
                self.peaks_tasks.submit((lane.track, stamp), load_track_peaks, self.paths, lane.track,
                                        lane.audio_file)
        self.notes_task.start(load_lanes_notes, self.paths, list(self.lanes))
        if self.mix.is_available():
            self._on_mix_state_changed(self.mix.player.mix_state())

    def close_work(self) -> None:
        self.peaks_tasks.cancel_all()
        self.notes_task.cancel()
        self.chords_task.cancel()
        self.paths = None
        self.lanes = []
        self.contents = {}
        self._peaks = {}
        self._notes = {}
        self.view.set_lanes([])
        self.dock.set_lanes([])
        self.mix.chips.set_lanes(())
        self._work_chords = None
        self._audio_chords = None
        self.view.set_chords([], None)
        self.view.set_sections([])

    def _build_content(self, lane: Lane) -> LaneContent:
        part = next(part for part in self.stage_slots.parts if part.track == lane.track)
        instrument = lane.instrument
        return LaneContent(lane.track, lambda: part_name(part), lambda: instrument_name(instrument), part_color(part),
                           part_icon(part), lane.drawing, lane.range_low, lane.range_high, lane.can_transcribe,
                           transcription=LaneTranscription(LaneNotes.HAS_NOTES if lane.has_notes
                                                           else LaneNotes.MISSING))

    # Tiempo ----------------------------------------------------------------------------------------------------

    def set_measures(self, measure_times: Sequence[float], measure_numbers: Sequence[int] | None = None) -> None:
        """Los compases de la regla (los marcados a mano o el mapa de tempo); cambian también los acordes."""
        self._measure_times = np.asarray(measure_times, dtype=np.float64)
        self._measure_numbers = (np.arange(1, len(self._measure_times) + 1, dtype=np.int32)
                                 if measure_numbers is None else np.asarray(measure_numbers, dtype=np.int32))
        self._apply_timeline()
        self._start_chords()

    def _apply_timeline(self) -> None:
        self.view.set_timeline(self.controller.clock.duration, self._measure_times, self._measure_numbers)

    def _on_duration_changed(self) -> None:
        self._apply_timeline()
        self._start_chords()

    def set_loop(self, loop: tuple[float, float] | None) -> None:
        self.view.set_loop(loop)

    def set_annotations(self, annotations: Sequence[Annotation]) -> None:
        self.view.set_annotations(annotations)

    # Datos en segundo plano ------------------------------------------------------------------------------------

    def _on_peaks_loaded(self, key: tuple, peaks: TrackPeaks) -> None:
        track, stamp = key
        self._peaks[track] = (stamp, peaks)
        content = self.contents.get(track)
        if content is not None:
            content.peaks = peaks
            self._refresh_lane_views()

    def _refresh_lane_views(self) -> None:
        """Las cabeceras de los carriles y las tiras del mezclador se redibujan juntas."""
        self.view.refresh_lanes()
        self.dock.refresh_lanes()

    def _on_peaks_failed(self, key: tuple, error: str) -> None:
        logger.error("Obra %s: no se pudo leer la onda de %s: %s", self.paths.root if self.paths else "", key[0], error)

    def _on_notes_loaded(self, loaded: dict[str, LaneNotesData]) -> None:
        self._notes = {}
        for track, data in loaded.items():
            content = self.contents.get(track)
            if content is None:
                continue
            content.notes = None if content.drawing == DRAWING_DRUMS else data.notes
            content.drum_hits = data.drum_hits
            content.pitch_curve = data.pitch_curve
            content.syllables = data.syllables
            content.strums = data.strums
            if data.notes is not None:
                self._notes[track] = data.notes
        self._refresh_lane_views()
        self._start_chords()

    def _start_chords(self) -> None:
        """La fila global sale de los carriles armónicos (piano, guitarra, bajo y demás con altura, sin voces ni
        batería); sin sus notas todavía, espera."""
        if self._audio_chords is not None:
            self._show_global_chords()
        if self.paths is None or not self._notes:
            return
        harmonic = [lane.track for lane in self.lanes if lane.drawing not in (DRAWING_VOICE, DRAWING_DRUMS)]
        guitars = [lane.track for lane in self.lanes if lane.drawing == DRAWING_GUITAR]
        self.chords_task.start(read_lanes_chords, dict(self._notes), harmonic, guitars, self._measure_times.copy(),
                               self.controller.clock.duration)

    def _on_chords_loaded(self, chords: WorkChords) -> None:
        for track, spans in chords.lane_chords.items():
            if track in self.contents:
                self.contents[track].chords = spans
        self._work_chords = chords
        self._show_global_chords()
        self._refresh_lane_views()

    def set_audio_chords(self, document: ChordsDocument | None) -> None:
        """Los acordes del audio para la fila global; None vuelve a los de las notas de los carriles."""
        self._audio_chords = document
        if document is None and self._work_chords is None:
            self.view.set_chords([], None)
        self._show_global_chords()

    def set_chord_style(self, style: str, is_simplified: bool) -> None:
        self._chord_style, self._is_chord_simplified = style, is_simplified
        self._show_global_chords()

    def _show_global_chords(self) -> None:
        """La fila global: los acordes del audio si se eligieron, y si no los de las notas, con el estilo elegido."""
        if self._audio_chords is not None:
            moments = chord_moments(self._measure_times, self.controller.clock.duration)
            spans, key = chord_spans_on_moments(self._audio_chords.chords, moments), document_key(self._audio_chords)
        elif self._work_chords is not None:
            spans, key = self._work_chords.chords, self._work_chords.key
        else:
            return
        self.view.set_chords(restyle_chords(spans, key, self._chord_style, self._is_chord_simplified), key)

    def set_sections(self, sections: Sequence[Section]) -> None:
        self.view.set_sections(sections)

    # Estado de la transcripción --------------------------------------------------------------------------------

    def refresh_transcriptions(self) -> None:
        """El estado de cada carril sin notas sigue a la cola: en cola, transcribiendo con su avance, falló o falta."""
        if self.paths is None:
            return
        self._refresh_harmony_progress()
        is_changed = False
        for part in self.stage_slots.parts:
            content = self.contents.get(part.track)
            if content is None:
                continue
            state = self.stage_slots.lane_transcription(part)
            if state != content.transcription:
                content.transcription = state
                is_changed = True
        if is_changed:
            self._refresh_lane_views()

    def _refresh_harmony_progress(self) -> None:
        """Las filas vacías de acordes y de secciones siguen a su trabajo en la cola: en cola o con su avance."""
        status = {}
        for key, stage in ((CHORDS_ROW_KEY, CHORDS_STAGE), (SECTIONS_ROW_KEY, STRUCTURE_STAGE)):
            job = self.queue.active_job(self.paths.root, stage)
            if job is not None:
                status[key] = harmony_status_text(stage, job)
        self.view.set_harmony_progress(status)

    # Mezcla ----------------------------------------------------------------------------------------------------

    def set_mine(self, track: str, is_mine: bool) -> None:
        """El switch Yo toco de una cabecera: elige esa parte y prende Yo toco, o lo apaga (el de la barra lo sigue)."""
        node = find_node(self.mix.tree, track)
        if not is_mine:
            self.mix.set_enabled(False)
            return
        if node is None:
            return
        self.mix.choose_part(part_choice(node))
        self.mix.set_enabled(True)

    def _on_mix_state_changed(self, state: MixState) -> None:
        if self.paths is None or not self.mix.is_available():
            return
        mine = state.your_part.track if state.is_your_part_enabled else None
        present = track_ids(self.mix.tree)
        for track in self.contents:
            settings = track_settings(state, track)
            self.view.set_lane_mix(track, settings.is_muted, settings.is_soloed, settings.volume_percent,
                                   track == mine, settings.pan_percent)
            self.dock.set_lane_mix(track, settings.is_muted, settings.is_soloed, settings.volume_percent,
                                   settings.pan_percent, track == mine, settings.eq)
            header = self.view.headers.get(track)
            if header is not None:
                for widget in (header.mute_button, header.solo_button, header.volume, header.pan,
                               header.mine_switch):
                    widget.setEnabled(track in present)
        self.dock.set_available(present)
        player = self.mix.player
        self.view.set_audible(set(audible_tracks(self.mix.tree, player.current_source_gains(),
                                                 player.current_meter_gains())), mine or "",
                               state.your_part.guide_percent if state.your_part.mode == PartMode.GUIDE else None)

    def _on_levels_changed(self, levels: dict) -> None:
        """El vúmetro de cada cabecera: una madre muestra el mayor entre el suyo y el de sus hijas, como el panel."""
        if not self.view.isVisible():
            return
        shown = {}
        for node in walk(self.mix.tree):
            if node.id in self.contents:
                shown[node.id] = max(float(levels.get(child.id, 0.0)) for child in walk((node,)))
        self.view.set_levels(shown)

    def _sync_original_levels(self) -> None:
        """El temporizador corre solo mientras suena el original; al parar vuelven los vúmetros a cero."""
        player = self.mix.player
        is_original_sounding = self.controller.clock.is_playing and not player.is_mix_sounding
        if is_original_sounding and not self._original_levels_timer.isActive():
            self._original_levels_timer.start()
        elif not is_original_sounding and self._original_levels_timer.isActive():
            self._original_levels_timer.stop()
            if not player.is_mix_sounding:
                self._on_levels_cleared()

    def _update_original_levels(self) -> None:
        player = self.mix.player
        if player.is_mix_sounding or not self.controller.clock.is_playing:
            self._sync_original_levels()
            return
        seconds = self.controller.clock.now()
        window = ORIGINAL_LEVELS_INTERVAL_MS / 1000.0
        levels = {track: level_at(peaks, seconds, window) for track, (_stamp, peaks) in self._peaks.items()}
        power = sum(level * level for level in levels.values()) ** 0.5
        master = min(1.0, power * (player.volume_percent / 100.0) ** 3)
        self._on_stereo_levels_changed({track: (level, level) for track, level in levels.items()})
        self._on_levels_changed(levels)
        self.dock.set_master_levels((master, master))

    def _on_levels_cleared(self) -> None:
        self.view.reset_levels()
        self.dock.reset_levels()

    def _on_stereo_levels_changed(self, levels: dict) -> None:
        """Los vúmetros estéreo de las cabeceras y de las tiras del mezclador; una madre muestra el mayor de cada canal
        entre el suyo y el de sus hijas."""
        if not self.view.isVisible() and not self.dock.isVisible():
            return
        shown = {}
        for node in walk(self.mix.tree):
            if node.id in self.contents:
                pairs = [levels.get(child.id, (0.0, 0.0)) for child in walk((node,))]
                shown[node.id] = (max(pair[0] for pair in pairs), max(pair[1] for pair in pairs))
        if self.view.isVisible():
            self.view.set_stereo_levels(shown)
        if self.dock.isVisible():
            self.dock.set_levels(shown)
