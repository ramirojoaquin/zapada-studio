"""La mezcla de pistas separadas desde el controlador del reproductor: abrir y cerrar el mezclador, volúmenes, paneo,
M y S, Yo toco, curación, deshacer, niveles y la sincronía del video con la mezcla."""
from __future__ import annotations

import logging
import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QT_TRANSLATE_NOOP, QTimer

from zapada.app.player.listening import ListeningMode, listening_gains
from zapada.app.tasks.error_messages import error_text
from zapada.audio.equalizer import FLAT_EQ, EqChain
from zapada.audio.mix_proxy import mix_source_paths
from zapada.audio.mix_state import (
    GUIDE_SLIDER,
    MAX_GUIDE_PERCENT,
    MAX_PAN_PERCENT,
    MIN_GUIDE_PERCENT,
    NO_CURATION,
    VOLUME_DECIMALS,
    MixHistory,
    MixPreset,
    MixState,
    PartMode,
    apply_preset,
    eq_slider,
    is_original_mix,
    line_fallback_gains,
    load_mix_state,
    meter_gains,
    pan_slider,
    part_eqs,
    part_gains,
    part_pans,
    part_term,
    save_mix_state,
    source_eqs,
    source_gains,
    source_pans,
    volume_slider,
)
from zapada.audio.takes import Take, read_takes, take_sources
from zapada.errors import CodedError, ErrorInfo
from zapada.separation.curated_tracks import CuratedTracks, read_curated_tracks, record_curation_decision
from zapada.separation.stems import OTHERS_STEM, StemsManifest, present_children, read_manifest_or_none
from zapada.transcription.section_split import line_files, section_lines_of
from zapada.transcription.track_notes import read_tracks_manifest
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

# Desfase entre el video (mpv) y la mezcla por encima del cual mpv salta a donde suena la mezcla, a lo sumo una vez
# por SYNC_CORRECTION_INTERVAL_SECONDS.
VIDEO_SYNC_TOLERANCE_SECONDS = 0.08
SYNC_CORRECTION_INTERVAL_SECONDS = 1.0
# Reinicios del proceso del mezclador que se aceptan en la ventana antes de rendirse y avisar.
MIX_RESTART_LIMIT = 3
MIX_RESTART_WINDOW_SECONDS = 60.0


# Going back from the mix to the original, mpv puts Rubber Band back in its chain with the audio muted for this time:
# the click of inserting the filter mid-signal (measured, see docs/app.md) is not heard and the mix fades out.
ORIGINAL_SWITCH_SECONDS = 0.15
# A seek while the mix sounds keeps it muted until mpv shows the new frame (playback-restart), so video and audio
# start together; if mpv does not report it within this time, the mix goes on anyway.
SEEK_HOLD_LIMIT_SECONDS = 1.0
MIX_SAVE_DELAY_MILLISECONDS = 300


class MixControlMixin:
    """The separated-track mix of PlayerController. The host provides `track_mixer`, the clock, the listening mode
    and `_mpv_time`."""

    def _init_mix(self) -> None:
        self._mix_paths: WorkPaths | None = None
        self._work_id = ""
        self._stem_names: tuple[str, ...] = ()
        self._curated: CuratedTracks | None = None
        self._curated_mix = NO_CURATION
        self._line_files: dict[str, str] = {}
        self._manifest_stamp = 0
        self._mix_state = MixState()
        self._mix_history = MixHistory()
        self._is_mix_loaded = False
        # MIDI audio of each part (zapada.audio.part_audio): the one there is and the one the mixer process has.
        self._part_renders: dict[str, Path] = {}
        self._sent_part_renders: dict[str, Path] = {}
        # Takes recorded over the work (zapada.audio.takes): those of takes.json and their file by name in the mixer.
        self._takes: list[Take] = []
        self._take_files: dict[str, Path] = {}
        self._mix_restarts: list[float] = []
        self.is_mix_sounding = False
        self._is_switching_to_original = False
        self._is_waiting_for_restart = False
        self._last_sync_correction = 0.0
        self.sync_corrections = 0
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(MIX_SAVE_DELAY_MILLISECONDS)
        self._save_timer.timeout.connect(self._save_mix_state)
        self._switch_timer = QTimer(self)
        self._switch_timer.setSingleShot(True)
        self._switch_timer.setInterval(round(ORIGINAL_SWITCH_SECONDS * 1000))
        self._switch_timer.timeout.connect(self._finish_switch_to_original)
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.setInterval(round(SEEK_HOLD_LIMIT_SECONDS * 1000))
        self._hold_timer.timeout.connect(self._release_mix_hold)

    def open_mix(self, paths: WorkPaths, work_id: str) -> None:
        """Al abrir una obra: lee sus pistas separadas y el estado guardado del mezclador, y carga las pistas en el
        proceso del mezclador. Sin pistas, el mezclador no tiene nada y suena siempre el original."""
        self.close_mix()
        self._mix_paths, self._work_id = paths, work_id
        self._mix_history.clear()
        try:
            self._mix_state = load_mix_state(paths)
        except CodedError as error:
            logger.error("No se pudo leer el estado del mezclador de %s: %s", paths.root, error.info)
            self._report_error(error.info)
            self._mix_state = MixState()
        manifest = read_manifest_or_none(paths.stems_manifest_file)
        stems = [] if manifest is None else [stem for stem in manifest.stems if (paths.stems_dir / stem.file).is_file()]
        self._stem_names = tuple(stem.name for stem in stems)
        self._read_takes()
        self._read_curation()
        self.mix_state_changed.emit(self._mix_state.copy())
        if not stems:
            return
        self._manifest_stamp = paths.stems_manifest_file.stat().st_mtime_ns
        self._send_mix_load(manifest)

    def _send_mix_load(self, manifest: StemsManifest) -> None:
        """Manda al mezclador las pistas de la obra abierta con la mezcla y la velocidad de ahora."""
        self._sent_part_renders = dict(self._part_renders)
        self.track_mixer.send("load", self._mixer_sources(manifest), manifest.sample_rate, self._mixer_gains(),
                              self._mixer_audio(),
                              self._mixer_meter_gains(), self._mixer_pans(), self._mixer_eqs())

    def _mixer_audio(self) -> tuple[float, float, bool]:
        """Speed as a fraction, pitch shift in semitones (fine tuning included) and whether they are coupled."""
        return self.independent_speed_percent / 100, self.pitch_shift_semitones, self.is_coupled

    def _mixer_sources(self, manifest: StemsManifest) -> dict[str, str]:
        """Los archivos del mezclador: las pistas separadas y curadas y el audio MIDI de cada parte."""
        sources = mix_source_paths(self._mix_paths, manifest, self._curated, self._line_files)
        sources.update({term: str(path) for term, path in self._take_files.items()})
        sources.update({part_term(track): str(path) for track, path in self._sent_part_renders.items()})
        return sources

    def _send_mixer_sources(self, state: MixState | None = None) -> None:
        """Sends the mixer its sources with the levels of `state` (the current mix state if None)."""
        manifest = read_manifest_or_none(self._mix_paths.stems_manifest_file)
        if manifest is None:
            return
        self._sent_part_renders = dict(self._part_renders)
        self.track_mixer.send("sources", self._mixer_sources(manifest), self._mixer_gains(state),
                              self._mixer_meter_gains(state), self._mixer_pans(state), self._mixer_eqs(state))

    def attach_part_renders(self, renders: dict[str, Path]) -> None:
        """El audio MIDI de cada parte con el sonido de su ficha (zapada.audio.part_audio, pista a archivo): en MIDI y en
        Ambos suena en el mezclador con el M, S, volumen y paneo de su carril. Un diccionario vacío lo quita."""
        renders = {track: Path(path) for track, path in renders.items() if track in self.mix_track_ids()}
        if renders == self._part_renders:
            return
        self._part_renders = renders
        if self._is_mix_loaded:
            self._send_mixer_sources()
            self._invalidate_stale_proxy()
        self._apply_levels()
        self._update_mix_engine()
        self.listening_changed.emit()

    def part_render_tracks(self) -> tuple[str, ...]:
        """Las pistas cuyo audio MIDI tiene el mezclador."""
        return tuple(self._part_renders)

    def is_part_midi_wanted(self) -> bool:
        """Lo que se escucha incluye el MIDI y hay audio MIDI de las partes: lo toca el mezclador, pista por pista."""
        return bool(self._part_renders) and self.has_recording and self.listening_mode != ListeningMode.ORIGINAL

    def _send_mixer_gains(self) -> None:
        if not self._is_mix_loaded:
            return
        self.track_mixer.send("gains", self._mixer_gains(), self._mixer_meter_gains(), self._mixer_pans(),
                              self._mixer_eqs())
        self._invalidate_stale_proxy()

    def _read_curation(self) -> None:
        """Lee la curación de Otros de la obra abierta (si tiene) y olvida el estado de las unidades que ya no existen.
        Un curation.json ilegible se avisa y el mezclador sigue con las pistas de stems.json."""
        self._curated, self._curated_mix = None, NO_CURATION
        if OTHERS_STEM in self._stem_names:
            try:
                self._curated = read_curated_tracks(self._mix_paths.curation_file)
            except CodedError as error:
                logger.error("No se pudo leer la curación de %s: %s", self._mix_paths.root, error.info)
                self._report_error(error.info)
        if self._curated is not None:
            self._curated_mix = self._curated.mix()
        self._read_section_lines()
        self._prune_missing_tracks(self._mix_state)

    def _prune_missing_tracks(self, state: MixState) -> None:
        """Forgets the settings of the tracks the work no longer has, and the Yo toco part if it was one of them."""
        present = set(self.known_track_ids())
        state.tracks = {name: settings for name, settings in state.tracks.items() if name in present}
        if state.your_part.track not in (None, *present):
            state.your_part.track, state.your_part.instrument = None, None

    def _read_section_lines(self) -> None:
        """Las líneas de cada sección de tracks.json (Coro 1, Trompeta 2) cuya sección está en el mezclador. Un
        tracks.json ilegible se avisa y el mezclador sigue sin líneas."""
        lines, dirty, files = {}, frozenset(), {}
        if self._mix_paths is not None and self._stem_names:
            try:
                manifest = read_tracks_manifest(self._mix_paths)
            except CodedError as error:
                logger.error("No se pudieron leer las líneas de %s: %s", self._mix_paths.root, error.info)
                self._report_error(error.info)
            else:
                lines, dirty = section_lines_of(manifest)
                files = line_files(manifest)
        present = {*self._stem_names, *self._curated_mix.parents}
        lines = {line: section for line, section in lines.items()
                 if section in present and (self._mix_paths.root / files[line]).is_file()}
        self._line_files = {line: files[line] for line in lines}
        self._curated_mix = replace(self._curated_mix, lines=lines, dirty_lines=dirty & lines.keys())

    def section_lines(self) -> dict[str, str]:
        """Las líneas de las secciones de la obra abierta, cada una con su sección."""
        return dict(self._curated_mix.lines)

    def reload_mix_if_stems_changed(self) -> None:
        """Tras una separación nueva (o rehecha) de la obra abierta, vuelve a cargar las pistas; tras partir una
        sección en líneas (o volver a 1), suma o saca sus líneas."""
        paths = self._mix_paths
        if paths is None or not paths.stems_manifest_file.is_file():
            return
        if paths.stems_manifest_file.stat().st_mtime_ns != self._manifest_stamp:
            self.open_mix(paths, self._work_id)
            return
        before = (self._curated_mix.lines, self._curated_mix.dirty_lines, self._line_files)
        self._read_section_lines()
        if (self._curated_mix.lines, self._curated_mix.dirty_lines, self._line_files) == before:
            return
        self._prune_missing_tracks(self._mix_state)
        if self._is_mix_loaded:
            self._send_mixer_sources()
            self._invalidate_stale_proxy()
        self._apply_levels()
        self._update_mix_engine()
        self.mix_state_changed.emit(self._mix_state.copy())

    def close_mix(self) -> None:
        """Al cerrar la obra: guarda lo pendiente, vuelve al original y descarga las pistas."""
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._save_mix_state()
        if self.is_mix_sounding:
            self._stop_mix()
        if self._switch_timer.isActive():
            self._switch_timer.stop()
            self._finish_switch_to_original()
        self._cancel_optimize_job()
        if self._is_mix_loaded:
            self.track_mixer.send("unload")
        self._is_mix_loaded = False
        self._active_proxy = None
        self._part_renders, self._sent_part_renders = {}, {}
        self._takes, self._take_files = [], {}
        self._mix_paths, self._work_id, self._stem_names = None, "", ()
        self._curated, self._curated_mix = None, NO_CURATION
        self._mix_state = MixState()
        self._mix_history.clear()

    def is_mix_loaded(self) -> bool:
        """El proceso del mezclador ya tiene las pistas de la obra abierta (puede sonar la mezcla)."""
        return self._is_mix_loaded

    def track_names(self) -> tuple[str, ...]:
        """Las pistas separadas de la obra abierta, en el orden del manifiesto."""
        return self._stem_names

    def mix_track_ids(self) -> tuple[str, ...]:
        """Las pistas del mezclador: las separadas, las unidades curadas de Otros y las líneas de cada sección."""
        return (*self._stem_names, *self._curated_mix.parents, *self._curated_mix.lines)

    def known_track_ids(self) -> tuple[str, ...]:
        """Las pistas del mezclador y las tomas grabadas: todo lo que puede tener su M, S y volumen en obra.json."""
        return (*self.mix_track_ids(), *self._take_files)

    def _gain_names(self) -> tuple[str, ...]:
        """Las fuentes que entran a las ganancias: las pistas separadas y las tomas (una toma con S calla el resto)."""
        return (*self._stem_names, *self._take_files)

    def takes(self) -> list[Take]:
        """Las tomas de la obra abierta cuyo archivo está en disco."""
        return [take for take in self._takes if take.term in self._take_files]

    def _read_takes(self) -> None:
        """Lee takes.json de la obra abierta. Uno ilegible se avisa y la obra sigue sin tomas."""
        self._takes, self._take_files = [], {}
        if self._mix_paths is None:
            return
        try:
            self._takes = read_takes(self._mix_paths)
        except CodedError as error:
            logger.error("No se pudieron leer las tomas de %s: %s", self._mix_paths.root, error.info)
            self._report_error(error.info)
            return
        self._take_files = take_sources(self._mix_paths, self._takes)

    def reload_takes(self) -> None:
        """Tras grabar, renombrar o borrar una toma: relee takes.json, olvida el estado de las que ya no están y, si
        cambiaron los archivos, se los manda al mezclador."""
        if self._mix_paths is None:
            return
        previous_files = dict(self._take_files)
        self._read_takes()
        state = self._mix_state.copy()
        self._prune_missing_tracks(state)
        if self._is_mix_loaded and self._take_files != previous_files:
            self._send_mixer_sources()
            self._invalidate_stale_proxy()
        self._mix_state = state
        self._save_timer.start()
        self._apply_levels()
        self._update_mix_engine()
        self.mix_state_changed.emit(state.copy())
        self.listening_changed.emit()

    def curated_tracks(self) -> CuratedTracks | None:
        """La curación de Otros de la obra abierta, con las decisiones del usuario; None si no tiene."""
        return self._curated

    def mix_state(self) -> MixState:
        return self._mix_state.copy()

    def is_original_active(self) -> bool:
        """Suena el audio original: no hay pistas separadas o el estado del mezclador deja todo como en la grabación
        (TRK-05). No depende de qué se escucha (Original, MIDI o Ambos)."""
        return not self._take_files and is_original_mix(self._mix_state, self._stem_names, self._curated_mix)

    def set_track_gain(self, track_id: str, gain: float) -> None:
        """Volumen de una pista, de 0 a 1."""
        percent = round(max(0.0, min(1.0, gain)) * 100, VOLUME_DECIMALS)
        percent = int(percent) if percent.is_integer() else percent
        self._change_track(track_id, lambda settings: replace(settings, volume_percent=percent),
                           slider=volume_slider(track_id))

    def set_track_pan(self, track_id: str, pan: float) -> None:
        """Panorama de una pista, de -1 (izquierda) a 1 (derecha); 0 es el centro."""
        percent = round(max(-1.0, min(1.0, pan)) * MAX_PAN_PERCENT)
        self._change_track(track_id, lambda settings: replace(settings, pan_percent=percent),
                           slider=pan_slider(track_id))

    def set_track_eq(self, track_id: str, band: str, value: float) -> None:
        """Una perilla del ecualizador de una pista (`low`, `mid`, `mid_hz`, `high` o `high_pass`); el cambio se rampa."""
        field_names = {"low": "low_db", "mid": "mid_db", "mid_hz": "mid_hz", "high": "high_db",
                       "high_pass": "high_pass_hz"}
        self._change_track(track_id, lambda settings: replace(settings, eq=replace(settings.eq, **{field_names[band]: value})),
                           slider=eq_slider(track_id, band))

    def reset_track_eq(self, track_id: str) -> None:
        """Deja plano el ecualizador de una pista (click derecho en sus perillas)."""
        self._change_track(track_id, lambda settings: replace(settings, eq=FLAT_EQ))

    def set_track_muted(self, track_id: str, is_muted: bool) -> None:
        self._change_track(track_id, lambda settings: replace(settings, is_muted=is_muted))

    def set_track_solo(self, track_id: str, is_solo: bool) -> None:
        self._change_track(track_id, lambda settings: replace(settings, is_soloed=is_solo))

    def apply_preset(self, preset: MixPreset) -> None:
        self._change_mix(apply_preset(self._mix_state, preset))

    def set_play_along(self, is_enabled: bool) -> None:
        """El switch Yo toco."""
        state = self._mix_state.copy()
        state.is_your_part_enabled = is_enabled
        self._change_mix(state)

    def set_my_part(self, track_id: str | None, instrument: str | None = None) -> None:
        """La parte de Yo toco. `instrument` es el instrumento del catálogo elegido cuando no es la pista misma (un
        saxo que suena dentro de `other`); no cambia el sonido, se guarda para nombrar la parte."""
        if track_id is not None:
            self._check_track(track_id)
        state = self._mix_state.copy()
        state.your_part.track = track_id
        state.your_part.instrument = instrument if track_id is not None else None
        self._change_mix(state)

    def set_part_mode(self, mode: PartMode) -> None:
        state = self._mix_state.copy()
        state.your_part.mode = mode
        self._change_mix(state)

    def set_guide_level(self, level: float) -> None:
        """Nivel de la guía, de 0,05 a 0,5 (5 a 50 %)."""
        state = self._mix_state.copy()
        state.your_part.guide_percent = max(MIN_GUIDE_PERCENT, min(MAX_GUIDE_PERCENT, round(level * 100)))
        self._change_mix(state, slider=GUIDE_SLIDER)

    def set_expanded_tracks(self, track_ids: list[str]) -> None:
        """Las familias expandidas en la lista de pistas (se guardan por obra, no cambian el sonido)."""
        state = self._mix_state.copy()
        state.expanded = list(track_ids)
        self._change_mix(state)

    def record_curation(self, key: str, action: str, choice: str | None = None, instrument: str | None = None) -> None:
        """Lo que el usuario decide sobre la curación de Otros (MEGA-10, MEGA-11, MEGA-14): recuperar, sacar, plegar,
        devolver, contestar o confirmar. Se guarda en curation.json y la mezcla sigue sonando con las pistas nuevas."""
        if self._mix_paths is None or self._curated is None:
            raise ValueError("La obra abierta no tiene curación de Otros")
        try:
            record_curation_decision(self._mix_paths.curation_file, key, action, choice, instrument)
        except CodedError as error:
            logger.error("No se pudo guardar la decisión %s sobre %s: %s", action, key, error.info)
            self._report_error(error.info)
            return
        previous_sources = self._curated.source_files()
        previous_state = self._mix_state.copy()
        self._read_curation()
        changed, self._mix_state = self._mix_state, previous_state
        if self._is_mix_loaded and self._curated is not None and self._curated.source_files() != previous_sources:
            self._send_mixer_sources(changed)
        self.curation_changed.emit()
        if changed == self._mix_state:
            if self._is_mix_loaded:
                self._invalidate_stale_proxy()
            self.mix_state_changed.emit(changed.copy())
            return
        self._change_mix(changed, is_user_edit=False)

    def _check_track(self, track_id: str) -> None:
        if track_id not in self.known_track_ids():
            raise ValueError(f"La obra no tiene la pista {track_id!r}")

    def _change_track(self, track_id: str, change, slider: str = "") -> None:
        self._check_track(track_id)
        state = self._mix_state.copy()
        settings = change(state.settings(track_id))
        if settings.is_default():
            state.tracks.pop(track_id, None)
        else:
            state.tracks[track_id] = settings
        self._change_mix(state, slider=slider)

    def can_undo_mix(self) -> bool:
        return self._mix_history.can_undo()

    def can_redo_mix(self) -> bool:
        return self._mix_history.can_redo()

    def undo_mix(self) -> bool:
        """Deshace el último cambio del mezclador (M, S, volúmenes, atajos, Yo toco). False sin nada que deshacer."""
        return self._restore_mix(self._mix_history.undo(self._mix_state))

    def redo_mix(self) -> bool:
        return self._restore_mix(self._mix_history.redo(self._mix_state))

    def _restore_mix(self, state: MixState | None) -> bool:
        """Vuelve a un estado de la historia. Las pistas que la obra ya no tiene (una unidad curada que el usuario sacó
        después) se olvidan, y la parte de Yo toco también si era una de ellas."""
        if state is None:
            return False
        self._prune_missing_tracks(state)
        self._change_mix(state, is_user_edit=False)
        return True

    def _change_mix(self, state: MixState, is_user_edit: bool = True, slider: str = "") -> None:
        """Aplica un estado nuevo del mezclador. Un cambio del usuario (no un deshacer ni lo que arrastra una decisión
        de la curación) queda en la historia de deshacer; los de un mismo `slider` seguidos, en un solo paso."""
        if state == self._mix_state:
            return
        if is_user_edit and self._mix_history.record(self._mix_state, state, slider):
            self.mix_edited.emit()
        self._mix_state = state
        if self._mix_paths is not None:
            self._save_timer.start()
        self._send_mixer_gains()
        self._update_mix_engine()
        self.mix_state_changed.emit(state.copy())

    def _source_gains(self) -> dict[str, float]:
        return source_gains(self._mix_state, self._gain_names(), self._curated_mix)

    def _source_pans(self) -> dict[str, float]:
        return source_pans(self._mix_state, self._gain_names(), self._curated_mix)

    def current_source_pans(self) -> dict[str, float]:
        """El panorama de cada archivo de la mezcla de hoy (de -1 a 1; lo usan Optimizar y la exportación de video)."""
        return self._source_pans()

    def _source_eqs(self) -> dict[str, EqChain]:
        return source_eqs(self._mix_state, self._stem_names, self._curated_mix)

    def current_source_eqs(self) -> dict[str, EqChain]:
        """El ecualizador de cada archivo de la mezcla de hoy (lo usan Optimizar y la exportación)."""
        return self._source_eqs()

    def current_source_gains(self) -> dict[str, float]:
        """Las ganancias de cada archivo de la mezcla de hoy (las que usa Optimizar y la exportación de video)."""
        return self._source_gains()

    def current_meter_gains(self) -> dict[str, float]:
        """Con qué ganancia se oye cada unidad curada de la mezcla de hoy."""
        return self._meter_gains()

    def _meter_gains(self) -> dict[str, float]:
        return meter_gains(self._mix_state, self._gain_names(), self._curated_mix)

    def _listening_shares(self) -> tuple[float, float]:
        """Cuánto suenan las pistas grabadas y el audio MIDI de las partes en el mezclador."""
        if not self.is_part_midi_wanted():
            return 1.0, 0.0
        return listening_gains(self.listening_mode, self.mix_balance, self.has_recording)

    def _mixer_gains(self, state: MixState | None = None) -> dict[str, float]:
        """Lo que manda el mezclador: las pistas grabadas con su parte de lo que se escucha y, en MIDI o Ambos, el
        audio MIDI de cada parte con el M, S y volumen de su carril."""
        state = self._mix_state if state is None else state
        recorded_share, midi_share = self._listening_shares()
        gains = {name: gain * recorded_share
                 for name, gain in source_gains(state, self._gain_names(), self._curated_mix).items()}
        for track, gain in part_gains(state, self._gain_names(), self._sent_part_renders, self._curated_mix).items():
            gains[part_term(track)] = gain * midi_share
        # Yo toco en una línea que no es limpia: las hermanas suenan en MIDI en lugar de la grabación de la sección.
        for track, gain in line_fallback_gains(state, self._gain_names(), self._curated_mix).items():
            if track in self._sent_part_renders:
                gains[part_term(track)] = gains.get(part_term(track), 0.0) + gain * recorded_share
        return gains

    def needs_line_fallback(self) -> bool:
        """Yo toco eligió una línea que no es limpia: las hermanas necesitan su audio MIDI."""
        return bool(line_fallback_gains(self._mix_state, self._gain_names(), self._curated_mix))

    def _mixer_meter_gains(self, state: MixState | None = None) -> dict[str, float]:
        state = self._mix_state if state is None else state
        recorded_share = self._listening_shares()[0]
        return {name: gain * recorded_share
                for name, gain in meter_gains(state, self._gain_names(), self._curated_mix).items()}

    def _mixer_pans(self, state: MixState | None = None) -> dict[str, float]:
        state = self._mix_state if state is None else state
        pans = source_pans(state, self._gain_names(), self._curated_mix)
        for track, pan in part_pans(state, self._gain_names(), self._sent_part_renders, self._curated_mix).items():
            pans[part_term(track)] = pan
        return pans

    def _mixer_eqs(self, state: MixState | None = None) -> dict[str, EqChain]:
        state = self._mix_state if state is None else state
        eqs = source_eqs(state, self._stem_names, self._curated_mix)
        for track, chain in part_eqs(state, self._stem_names, self._sent_part_renders, self._curated_mix).items():
            eqs[part_term(track)] = chain
        return eqs

    def _save_mix_state(self) -> None:
        if self._mix_paths is None:
            return
        try:
            save_mix_state(self._mix_paths, self._mix_state)
        except (CodedError, OSError) as error:
            info = ErrorInfo.from_exception(error)
            logger.error("No se pudo guardar el estado del mezclador de %s: %s", self._mix_paths.root, info)
            self._report_error(info)

    def _report_error(self, info: ErrorInfo) -> None:
        self.error_occurred.emit(error_text(info))

    def _on_mix_loaded(self, _duration: float) -> None:
        if self._mix_paths is None:
            return
        self._is_mix_loaded = True
        self.track_mixer.send("loop", *self._mix_loop())
        self._send_click_state()
        if self._sent_part_renders != self._part_renders:
            self._send_mixer_sources()
        self._apply_levels()
        self._update_mix_engine()

    def _on_mix_failed(self, info: ErrorInfo) -> None:
        """El mezclador no puede sonar (pistas ilegibles, sin dispositivo, proceso caído): vuelve el original."""
        logger.error("Mezclador de pistas no disponible: %s", info)
        self._forget_count_in()
        if self.is_mix_sounding:
            self._stop_mix()
            self._switch_timer.stop()
            self._finish_switch_to_original()
        self._is_mix_loaded = False
        self._report_error(info)

    def _on_mix_process_ended(self) -> None:
        """El proceso del mezclador murió: se vuelve a levantar con el estado de ahora (ganancias, solo, silencio,
        velocidad, loop y la posición del reloj; el mezclador nuevo retoma al cargar). Mientras tanto suena el original.
        Si ya se reinició MIX_RESTART_LIMIT veces en MIX_RESTART_WINDOW_SECONDS, o no se puede cargar, se avisa en la
        interfaz y sigue el original."""
        if self.is_terminated or self._mix_paths is None:
            return
        now = time.monotonic()
        self._mix_restarts = [moment for moment in self._mix_restarts if now - moment < MIX_RESTART_WINDOW_SECONDS]
        manifest = read_manifest_or_none(self._mix_paths.stems_manifest_file)
        if len(self._mix_restarts) >= MIX_RESTART_LIMIT or manifest is None:
            self._on_mix_failed(ErrorInfo("mix-process-ended"))
            return
        self._mix_restarts.append(now)
        logger.warning("Se reinicia el proceso del mezclador de %s (reinicio %d de %d)", self._mix_paths.root,
                       len(self._mix_restarts), MIX_RESTART_LIMIT)
        self._is_mix_loaded = False
        self._is_waiting_for_restart = False
        self._hold_timer.stop()
        self.is_mix_sounding = False
        self._is_switching_to_original = False
        self._apply_mute()
        self._apply_mpv_audio()
        self._send_mix_load(manifest)

    def _wants_mix(self) -> bool:
        """Suena la mezcla cuando hay pistas cargadas, el estado no es "todo sonando" y lo que se escucha incluye la
        grabación. Sin el piano en vivo (el MIDI es el WAV que mezcla mpv) la mezcla solo reemplaza al original en
        el modo Original."""
        if not self._is_mix_loaded or not self.has_recording:
            return False
        if self.is_part_midi_wanted():
            return True
        if self.is_click_wanted() and self.listening_gains()[0] > 0.0:
            return True
        if self.is_original_active():
            return False
        if not self.is_live_piano_ready() and self.listening_mode != ListeningMode.ORIGINAL:
            return False
        return self.listening_gains()[0] > 0.0

    def _update_mix_engine(self) -> None:
        if self.is_terminated:
            return
        is_wanted = self._wants_mix()
        if is_wanted and not self.is_mix_sounding:
            self._start_mix()
        elif not is_wanted and self.is_mix_sounding:
            self._stop_mix()

    def _start_mix(self) -> None:
        """Del original a la mezcla: mpv se calla y deja de estirar, y la mezcla arranca donde está el reloj."""
        self._switch_timer.stop()
        self._is_switching_to_original = False
        self.is_mix_sounding = True
        self._apply_mute()
        self._apply_mpv_audio()
        self.track_mixer.send("seek", self.clock.now(), False)
        self.track_mixer.send("play", self.clock.is_playing)
        self.track_mixer.send("open")

    def _stop_mix(self) -> None:
        """De la mezcla al original: mpv vuelve a poner su estiramiento callado y, pasado ORIGINAL_SWITCH_SECONDS, se
        oye mpv y la mezcla se apaga."""
        self.is_mix_sounding = False
        self._forget_count_in()
        self._is_switching_to_original = True
        self._is_waiting_for_restart = False
        self._hold_timer.stop()
        self._apply_mute()
        self._apply_mpv_audio()
        self._switch_timer.start()

    def _finish_switch_to_original(self) -> None:
        self._is_switching_to_original = False
        self._apply_mute()
        if not self.is_mix_sounding:
            self.track_mixer.send("play", False)
            self.track_mixer.send("close")
            self._clear_levels()

    def _release_mix_hold(self) -> None:
        self._hold_timer.stop()
        if self._is_waiting_for_restart:
            self._is_waiting_for_restart = False
            self.track_mixer.send("hold", False)

    def _clear_levels(self) -> None:
        """Los vúmetros vuelven a cero (pausa, fin de la mezcla o cambio al audio original)."""
        track_ids = self.mix_track_ids()
        self.track_levels_changed.emit({name: 0.0 for name in track_ids})
        self.track_stereo_levels_changed.emit({name: (0.0, 0.0) for name in track_ids})
        self.master_levels_changed.emit((0.0, 0.0))
        self.levels_cleared.emit()

    def _on_mix_position(self, seconds: float, stamp: float, levels: dict, master: tuple) -> None:
        """Lo que informa el mezclador mientras suena: el reloj sigue a la mezcla, los vúmetros reciben el nivel de cada
        pista y, si el video quedó lejos, mpv salta a donde suena la mezcla."""
        if not self.is_mix_sounding or not self.clock.is_playing or self._is_waiting_for_restart:
            return
        self.clock.observe(seconds, stamp)
        stereo = {name: self._track_level(levels, name) for name in self.mix_track_ids()}
        for parent, children in present_children(self._stem_names).items() if self._sent_part_renders else ():
            stereo[parent] = tuple(max(pair) for pair in zip(stereo[parent], *(stereo[child] for child in children), strict=False))
        self.track_levels_changed.emit({name: max(pair) for name, pair in stereo.items()})
        self.track_stereo_levels_changed.emit(stereo)
        self.master_levels_changed.emit(master)
        self._correct_video_drift(seconds, stamp)

    @staticmethod
    def _track_level(levels: dict, track: str) -> tuple[float, float]:
        """Nivel de un carril: el de su pista grabada y el de su audio MIDI, el mayor de cada canal."""
        recorded = levels.get(track, (0.0, 0.0))
        midi = levels.get(part_term(track), (0.0, 0.0))
        return max(recorded[0], midi[0]), max(recorded[1], midi[1])

    def video_drift(self, mix_seconds: float, stamp: float) -> float | None:
        """Cuánto va el video (mpv) delante (+) o detrás (-) de la mezcla en el instante `stamp`."""
        if self._mpv_time is None:
            return None
        position, observed_at = self._mpv_time
        return position + (stamp - observed_at) * self.clock.speed - mix_seconds

    def _correct_video_drift(self, mix_seconds: float, stamp: float) -> None:
        drift = self.video_drift(mix_seconds, stamp)
        if drift is None or abs(drift) <= VIDEO_SYNC_TOLERANCE_SECONDS:
            return
        if stamp - self._last_sync_correction < SYNC_CORRECTION_INTERVAL_SECONDS:
            return
        self._last_sync_correction = stamp
        self.sync_corrections += 1
        target = mix_seconds + (time.monotonic() - stamp) * self.clock.speed
        logger.info("Video a %.0f ms de la mezcla: mpv salta a %.3f s", drift * 1000, target)
        self._run_async(QT_TRANSLATE_NOOP("Player", "seek"), "seek", str(target), "absolute+exact")
