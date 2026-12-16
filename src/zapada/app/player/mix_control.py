"""The mix from the player controller: opening and closing the mixer (the original audio, the separated tracks, the
MIDI audio and the click, with their pitch and tempo), volumes, pan, M and S, Play along, curation, undo, levels and the
sync of the video with the mix."""
from __future__ import annotations

import logging
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QT_TRANSLATE_NOOP, QTimer

from zapada.app.player.listening import ListeningMode, listening_gains, mix_amplitude
from zapada.app.player.live_voices import LiveTrack
from zapada.app.tasks.error_messages import error_text
from zapada.app.ui.workers import LatestTask
from zapada.audio.equalizer import FLAT_EQ, EqChain
from zapada.audio.instrument_sounds import SoundChoice, sound_choices
from zapada.audio.mix_proxy import mix_source_paths
from zapada.audio.mix_state import (
    GUIDE_SLIDER,
    MAX_GUIDE_PERCENT,
    MAX_PAN_PERCENT,
    MIN_GUIDE_PERCENT,
    NO_CURATION,
    ORIGINAL_SOURCE,
    TRANSCRIPTION_SOURCE,
    VOLUME_DECIMALS,
    MixHistory,
    MixPreset,
    MixState,
    PartMode,
    TrackSource,
    apply_preset,
    eq_slider,
    is_original_mix,
    line_fallback_gains,
    load_mix_state,
    meter_gains,
    midi_tracks,
    pan_slider,
    part_eqs,
    part_gains,
    part_pans,
    part_term,
    playback_mix,
    recorded_state,
    save_mix_state,
    source_eqs,
    source_gains,
    source_pans,
    sung_term,
    sung_tracks,
    volume_slider,
    with_all_sources,
    with_track_solo,
    with_track_source,
)
from zapada.audio.part_audio import current_renders, list_note_parts
from zapada.audio.soundfont import SAMPLE_RATE as FLUIDSYNTH_SAMPLE_RATE
from zapada.audio.track_tree import WorkTracks, build_track_tree, drum_lanes, shown_lines
from zapada.errors import CodedError, ErrorInfo
from zapada.separation.curated_tracks import (
    CuratedTracks,
    read_current_curated_tracks,
    record_curation_decision,
    record_curation_decisions,
)
from zapada.separation.grouping import read_grouping_settings
from zapada.separation.percussion_tracks import read_percussion_tracks_or_none
from zapada.separation.recuration import recurate_work
from zapada.separation.stem_curation import SENSITIVITIES
from zapada.separation.stems import present_children, read_manifest_or_none
from zapada.transcription.section_split import line_files, section_lines_of
from zapada.transcription.track_notes import read_current_tracks_manifest
from zapada.works.work import WorkPaths, resolve_work_path

logger = logging.getLogger(__name__)

# Drift between the video (mpv) and the mix above which mpv jumps to where the mix sounds, at most once per
# SYNC_CORRECTION_INTERVAL_SECONDS.
VIDEO_SYNC_TOLERANCE_SECONDS = 0.08
SYNC_CORRECTION_INTERVAL_SECONDS = 1.0
# Restarts of the mixer process accepted within the window before giving up and telling the user.
MIX_RESTART_LIMIT = 3
MIX_RESTART_WINDOW_SECONDS = 60.0
# A seek while the mix sounds keeps it muted until mpv shows the new frame (playback-restart), so video and audio
# start together; if mpv does not report it within this time, the mix goes on anyway.
SEEK_HOLD_LIMIT_SECONDS = 1.0
MIX_SAVE_DELAY_MILLISECONDS = 300


def recurate_in_background(stems_dir: Path, sensitivity: str) -> ErrorInfo | None:
    """Curates the work again at `sensitivity` (seconds, no model); the error, if any, for the interface."""
    try:
        recurate_work(stems_dir, sensitivity)
    except CodedError as error:
        logger.error("Could not curate %s again at %s: %s", stems_dir, sensitivity, error.info)
        return error.info
    return None


class MixControlMixin:
    """The separated-track mix of PlayerController. The host provides `track_mixer`, the clock, the listening mode
    and `_mpv_time`."""

    def _init_mix(self) -> None:
        self._mix_paths: WorkPaths | None = None
        self._work_id = ""
        self._stem_names: tuple[str, ...] = ()
        self._curated: CuratedTracks | None = None
        self._curated_mix = NO_CURATION
        self._recuration = LatestTask("curate the separated tracks again", self)
        self._recuration.finished.connect(self._on_recurated)
        self._recuration.failed.connect(self._on_recuration_failed)
        self._line_files: dict[str, str] = {}
        self._splittable_sections: dict[str, int] = {}
        self._percussion_lanes: dict[str, int] = {}
        self._manifest_stamp = 0
        self._mix_state = MixState()
        self._mix_history = MixHistory()
        self._is_mix_loaded = False
        # MIDI audio of each part (zapada.audio.part_audio): the one there is and the one the mixer process has.
        self._part_renders: dict[str, Path] = {}
        self._midi_loading_tracks: frozenset[str] = frozenset()
        self._midi_loading_progress = (0, 0)
        self._sent_part_renders: dict[str, Path] = {}
        # The lyrics sung by the synthetic voice (zapada.singing), track to file: another source of the track.
        self._sung_files: dict[str, Path] = {}
        # The files the mixer process has (or is loading): empty while nothing was sent.
        self._sent_sources: dict[str, str] = {}
        self._mix_restarts: list[float] = []
        self.is_mix_sounding = False
        self._is_waiting_for_restart = False
        self._last_sync_correction = 0.0
        self.sync_corrections = 0
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(MIX_SAVE_DELAY_MILLISECONDS)
        self._save_timer.timeout.connect(self._save_mix_state)
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.setInterval(round(SEEK_HOLD_LIMIT_SECONDS * 1000))
        self._hold_timer.timeout.connect(self._release_mix_hold)

    def open_mix(self, paths: WorkPaths, work_id: str) -> None:
        """When a work opens: reads its separated tracks and the saved mixer state, and loads the mixer process with
        the original audio and the tracks. A work without audio (a score) loads it when its MIDI is rendered."""
        is_same_work = self._mix_paths is not None and self._mix_paths.root == paths.root
        self.close_mix()
        if not is_same_work:
            self.transcription_path = None
        self._mix_paths, self._work_id = paths, work_id
        self._mix_history.clear()
        try:
            self._mix_state = load_mix_state(paths)
        except CodedError as error:
            logger.error("Could not read the mixer state of %s: %s", paths.root, error.info)
            self._report_error(error.info)
            self._mix_state = MixState()
        manifest = read_manifest_or_none(paths.stems_manifest_file)
        stems = [] if manifest is None else [stem for stem in manifest.stems if (paths.stems_dir / stem.file).is_file()]
        self._stem_names = tuple(stem.name for stem in stems)
        self._read_sung_files()
        self._read_curation()
        if self._derive_listening_mode():
            self.apply_listening_mode()
        self.mix_state_changed.emit(self._mix_state.copy())
        self._manifest_stamp = paths.stems_manifest_file.stat().st_mtime_ns if manifest is not None else 0
        self._send_mix_load()

    def _send_mix_load(self) -> None:
        """Sends the mixer the sources of the open work with the current mix and speed; nothing if it has none."""
        self._sent_part_renders = dict(self._part_renders)
        sources = self._mixer_sources()
        self._sent_sources = sources
        if not sources:
            return
        self.track_mixer.send("load", sources, self._mix_sample_rate(), self._mixer_gains(), self._mixer_audio(),
                              self._mixer_meter_gains(), self._mixer_pans(), self._mixer_eqs())

    def _mix_sample_rate(self) -> int:
        """The rate of the mix: that of the separated tracks, or else that of the original audio, or else FluidSynth's
        (a score without audio). Every source of a work is written at that rate."""
        import soundfile

        manifest = read_manifest_or_none(self._mix_paths.stems_manifest_file) if self._stem_names else None
        if manifest is not None:
            return manifest.sample_rate
        if self._mix_paths.audio_file.is_file():
            try:
                return soundfile.info(str(self._mix_paths.audio_file)).samplerate
            except RuntimeError as error:
                logger.error("Could not read the rate of %s: %s", self._mix_paths.audio_file, error)
        return FLUIDSYNTH_SAMPLE_RATE

    def _mixer_audio(self) -> tuple[float, float, bool]:
        """Speed as a fraction, pitch shift in semitones (fine tuning included) and whether they are coupled."""
        return self.independent_speed_percent / 100, self.pitch_shift_semitones, self.is_coupled

    def _mixer_sources(self) -> dict[str, str]:
        """The mixer files: the original audio, the separated and curated tracks, the MIDI audio of each part and the
        rendered MIDI of the transcription."""
        sources: dict[str, str] = {}
        if self._mix_paths.audio_file.is_file():
            sources[ORIGINAL_SOURCE] = str(self._mix_paths.audio_file)
        manifest = read_manifest_or_none(self._mix_paths.stems_manifest_file) if self._stem_names else None
        if manifest is not None:
            sources.update(mix_source_paths(self._mix_paths, manifest, self._curated, self._line_files))
        sources.update({part_term(track): str(path) for track, path in self._sent_part_renders.items()})
        sources.update({sung_term(track): str(path) for track, path in self._sung_files.items()})
        if self.transcription_path is not None:
            sources[TRANSCRIPTION_SOURCE] = str(self.transcription_path)
        return sources

    def _send_mixer_sources(self, state: MixState | None = None) -> None:
        """Sends the mixer its sources with the levels of `state` (the current mix state if None)."""
        self._sent_part_renders = dict(self._part_renders)
        self._sent_sources = self._mixer_sources()
        self.track_mixer.send("sources", self._sent_sources, self._mixer_gains(state),
                              self._mixer_meter_gains(state), self._mixer_pans(state), self._mixer_eqs(state))

    def _refresh_mixer_sources(self) -> None:
        """A source appeared or changed (the rendered MIDI): the loaded mixer swaps its sources, one still loading
        gets them when it loads (`_on_mix_loaded`) and a work that had none loads the mixer now."""
        if self._mix_paths is None:
            return
        if self._is_mix_loaded:
            self._send_mixer_sources()
            self._invalidate_stale_proxy()
        elif not self._sent_sources:
            self._send_mix_load()

    def attach_part_renders(self, renders: dict[str, Path]) -> None:
        """The MIDI audio of each part with the sound of its instrument (zapada.audio.part_audio, track to file): in
        each track with the MIDI source plays it in the mixer with the M, S, volume and pan of its lane. An empty
        dictionary removes it."""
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

    def _read_sung_files(self) -> bool:
        """Reads which tracks of the open work have their lyrics sung by the synthetic voice; True if that changed."""
        paths = self._mix_paths
        found = {} if paths is None else {track: paths.sung_track_file(track) for track in self._stem_names
                                          if paths.sung_track_file(track).is_file()}
        if found == self._sung_files:
            return False
        self._sung_files = found
        return True

    def refresh_sung_tracks(self) -> None:
        """The sing-lyrics step wrote (or a redo removed) a sung track: the mixer gets it as one more source."""
        if not self._read_sung_files():
            return
        self._refresh_mixer_sources()
        self._apply_levels()
        self._update_mix_engine()
        self.listening_changed.emit()

    def has_sung_track(self, track_id: str) -> bool:
        """The track has its lyrics sung by the synthetic voice, ready to play."""
        return track_id in self._sung_files

    def part_render_tracks(self) -> tuple[str, ...]:
        """The tracks whose MIDI audio the mixer has."""
        return tuple(self._part_renders)

    def is_part_midi_wanted(self) -> bool:
        """Some track has the MIDI source and there is MIDI audio of the parts: the mixer plays it, track by track."""
        return bool(self._part_renders or self._ready_live_tracks()) and self.has_recording and self.has_midi_source()

    def attach_live_tracks(self, tracks: dict[str, LiveTrack]) -> None:
        """The tracks that play their MIDI live (not rendered), loaded ahead whatever their source so that switching to
        MIDI is instant: each one sounds while its track plays as MIDI, and keeps its recording until its voice is
        ready. An empty dictionary unloads all of them."""
        if self.live_voices is None:
            return
        known = {track: live for track, live in tracks.items() if track in self.mix_track_ids()}
        if self.live_voices.set_tracks(known):
            self._on_live_voices_changed()

    def is_live_available(self) -> bool:
        return self.live_voices is not None and self.live_voices.is_available()

    def eq_tracks(self, tracks) -> frozenset[str]:
        """The tracks among `tracks` whose lane has an equalizer on: their MIDI needs the mixer, so it is rendered."""
        eqs = part_eqs(self._mix_state, self._stem_names, tuple(tracks), self._curated_mix)
        return frozenset(eqs)

    def live_tracks(self) -> tuple[str, ...]:
        """The tracks asked to play live (their voice may still be loading)."""
        return self.live_voices.live_tracks() if self.live_voices is not None else ()

    def _ready_live_tracks(self) -> tuple[str, ...]:
        if self.live_voices is None:
            return ()
        return tuple(track for track in self.live_voices.live_tracks() if self.live_voices.is_voice_ready(track))

    def _played_parts(self) -> tuple[str, ...]:
        """The tracks whose MIDI the app has ready to play: the mixer's renders and the live voices that are loaded."""
        return (*self._sent_part_renders, *(track for track in self._ready_live_tracks()
                                            if track not in self._sent_part_renders))

    def _mixed_part_renders(self) -> frozenset[str]:
        """The tracks whose MIDI the mixer plays from its render. The part renderer reports every up-to-date render on
        disk, those an export or Optimize made for the tracks that play live too: a track whose live voice is ready
        plays that voice, so its MIDI never sounds twice."""
        return frozenset(self._sent_part_renders) - frozenset(self._ready_live_tracks())

    def _on_live_voice_ready(self, _track: str) -> None:
        self._on_live_voices_changed()

    def _on_live_voice_failed(self, _track: str, _info: ErrorInfo) -> None:
        self._on_live_voices_changed()

    def _on_live_voices_changed(self) -> None:
        """A live voice came, went or finished loading: the recorded tracks and the voices get their levels."""
        self._send_mixer_gains()
        self._apply_levels()
        self._update_mix_engine()
        self._invalidate_stale_proxy()
        self.midi_loading_changed.emit()
        self.listening_changed.emit()

    def _send_live_voice_levels(self) -> None:
        """Gain and pan of each live voice, from the M, S, volume and pan of its lane and the master volume; the output
        stays open while some voice is heard."""
        if self.live_voices is None or self._mix_paths is None:
            return
        self.live_voices.set_wanted(self._wanted_midi_tracks(self.live_voices.live_tracks()))
        ready = self._ready_live_tracks()
        state = self._mix_state
        if ready:
            midi = self._midi_tracks(state)
            gains = part_gains(state, self._stem_names, ready, self._curated_mix)
            pans = part_pans(state, self._stem_names, ready, self._curated_mix)
            master = 0.0 if self.is_muted else mix_amplitude(self.volume_percent, 1.0)
            self.live_voices.set_levels({track: (gains[track] * master if track in midi else 0.0, pans[track])
                                         for track in ready})
        self.live_voices.set_active(bool(ready) and self.is_part_midi_wanted() and self._active_proxy is None)

    def _wanted_midi_tracks(self, tracks) -> frozenset[str]:
        """Among `tracks`, the ones that should sound as MIDI now: their source (or a group's) is MIDI and the mix hears
        them (M, S and the drums' whole MIDI or track by track)."""
        midi = sorted(midi_tracks(self._mix_state, self._stem_names, tracks, self._curated_mix))
        gains = part_gains(self._mix_state, self._stem_names, midi, self._curated_mix)
        return frozenset(track for track in midi if gains[track] > 0.0)

    def has_midi_source(self) -> bool:
        """Some track of the open work has the MIDI source (with or without its MIDI audio rendered yet)."""
        return any(self._mix_state.settings(track).source == TrackSource.MIDI for track in self.mix_track_ids())

    def midi_source_tracks(self) -> tuple[str, ...]:
        """The tracks of the open work whose source is MIDI."""
        return tuple(track for track in self.mix_track_ids()
                     if self._mix_state.settings(track).source == TrackSource.MIDI)

    def midi_track_count(self) -> tuple[int, int]:
        """How many of the work's mixer tracks have the MIDI source, and how many tracks it has."""
        tracks = self.mix_track_ids()
        return sum(self._mix_state.settings(track).source == TrackSource.MIDI for track in tracks), len(tracks)

    def sung_track_count(self) -> int:
        """How many tracks play their lyrics sung by the synthetic voice now."""
        return len(self._voiced_tracks(self._mix_state))

    def set_track_source(self, track_id: str, source: TrackSource | str) -> None:
        """What a track plays: its recording (Original) or its MIDI audio. The others are not touched."""
        self._check_track(track_id)
        self._change_mix(with_track_source(self._mix_state, track_id, TrackSource(source)))

    def set_track_sound(self, track_id: str, sound: str) -> None:
        """The sound the MIDI of a track plays with: the catalog instrument it takes it from ("" = its own). It is
        saved at once because the render of the part reads it from work.json."""
        self._change_track(track_id, lambda settings: replace(settings, sound=sound), is_saved_now=True)

    def track_sound(self, track_id: str) -> str:
        return self._mix_state.settings(track_id).sound

    def track_sound_choices(self, track_id: str) -> list[SoundChoice]:
        """The sounds the MIDI of the track can be changed to (those of its instrument family); empty if it has no
        part with notes."""
        if self._mix_paths is None:
            return []
        try:
            part = next((part for part in list_note_parts(self._mix_paths.root) if part.track == track_id), None)
        except CodedError as error:
            logger.error("Could not read the parts of %s: %s", self._mix_paths.root, error)
            return []
        return [] if part is None else sound_choices(part.instrument, part.family)

    def set_midi_loading_tracks(self, tracks: frozenset[str]) -> None:
        """The tracks whose MIDI sound is being prepared: they keep playing what they played until it is ready."""
        if tracks != self._midi_loading_tracks:
            self._midi_loading_tracks = tracks
            self._midi_loading_progress = (0, 0)
            self.midi_loading_changed.emit()

    def set_midi_loading_progress(self, done: int, total: int) -> None:
        """How many of the parts being prepared are ready."""
        self._midi_loading_progress = (done, total)
        self.midi_loading_changed.emit()

    def midi_loading_tracks(self) -> frozenset[str]:
        """The tracks whose MIDI sound is being prepared for them to be heard: rendered, or loading their live voice
        (a voice loaded ahead for a track that plays its recording does not count)."""
        live = self.live_voices.loading_tracks() if self.live_voices is not None else frozenset()
        return self._midi_loading_tracks | self._wanted_midi_tracks(live)

    def midi_loading_progress(self) -> tuple[int, int]:
        return self._midi_loading_progress

    def set_all_track_sources(self, source: TrackSource | str) -> None:
        """Every track of the work plays its recording or its MIDI audio (undone in one step); a soloed percussion
        instrument stays as MIDI so its solo still sounds (`with_all_sources`)."""
        self._change_mix(with_all_sources(self._mix_state, self.mix_track_ids(), TrackSource(source),
                                          self._curated_mix))

    def _derive_listening_mode(self) -> bool:
        """What is heard follows the sources of the tracks of a separated work: MIDI as soon as one track plays its MIDI
        audio, the original otherwise. True if it changed."""
        if not self.mix_track_ids():
            return False
        mode = ListeningMode.TRANSCRIPTION if self.has_midi_source() else ListeningMode.ORIGINAL
        if mode == self.listening_mode:
            return False
        self.listening_mode = mode
        return True

    def _send_mixer_gains(self) -> None:
        self._send_live_voice_levels()
        if not self._is_mix_loaded:
            return
        self.track_mixer.send("gains", self._mixer_gains(), self._mixer_meter_gains(), self._mixer_pans(),
                              self._mixer_eqs())
        self._invalidate_stale_proxy()

    def _read_curation(self) -> None:
        """Reads the curation of the open work (its 6 SW tracks and Other, if it has one) and forgets the state of the
        units that no longer exist. An unreadable curation.json is reported and the mixer goes on with the tracks of
        stems.json."""
        self._curated, self._curated_mix = None, NO_CURATION
        if self._stem_names:
            try:
                self._curated = read_current_curated_tracks(self._mix_paths.curation_file,
                                                            read_grouping_settings())
            except CodedError as error:
                logger.error("Could not read the curation of %s: %s", self._mix_paths.root, error.info)
                self._report_error(error.info)
        if self._curated is not None:
            self._curated_mix = self._curated.mix()
        self._read_section_lines()
        self._prune_missing_tracks(self._mix_state)

    def _prune_missing_tracks(self, state: MixState) -> None:
        """Forgets the settings of the tracks the work no longer has, and the Play along part if it was one of them."""
        present = set(self.mix_track_ids())
        state.tracks = {name: settings for name, settings in state.tracks.items() if name in present}
        if state.your_part.track not in (None, *present):
            state.your_part.track, state.your_part.instrument = None, None

    def _read_section_lines(self) -> None:
        """The lines of each section of tracks.json (Choir 1, Trumpet 2) whose section is in the mixer: those the
        grouping shows (the person split the section, or its lines are all clean) are tracks; the others only count
        for the offer to split them (`splittable_sections`). The percussion instruments of the drums transcription
        are tracks that sound inside the drums (`CuratedMix.shared`). An unreadable tracks.json is reported and the
        mixer goes on without lines."""
        found, files, shown, dirty, shared, percussion = {}, {}, {}, frozenset(), {}, {}
        present = {*self._stem_names, *self._curated_mix.parents}
        if self._mix_paths is not None and self._stem_names:
            try:
                manifest = read_current_tracks_manifest(self._mix_paths)
            except CodedError as error:
                logger.error("Could not read the lines of %s: %s", self._mix_paths.root, error.info)
                self._report_error(error.info)
            else:
                found, _ = section_lines_of(manifest, present)
                files = line_files(manifest, present)
                found = {line: section for line, section in found.items()
                         if resolve_work_path(self._mix_paths.root, files[line]).is_file()}
                grouping = read_grouping_settings()
                shown, dirty = shown_lines(self._curated, manifest, grouping)
                shown = {line: section for line, section in shown.items() if line in found}
                percussion = drum_lanes(manifest)
                shared = self._shared_tracks(percussion, shown)
        counts = Counter(section for line, section in found.items() if line not in shown)
        self._splittable_sections = {section: count for section, count in counts.items() if count >= 2}
        self._percussion_lanes = percussion
        self._line_files = {line: files[line] for line in shown}
        self._curated_mix = replace(self._curated_mix, lines=shown, dirty_lines=dirty & shown.keys(), shared=shared)

    def _shared_tracks(self, percussion_lanes: dict[str, int], lines: dict[str, str]) -> dict[str, str]:
        """The tracks whose sound is inside their group's file (the percussion instruments), each with its group."""
        stems = read_manifest_or_none(self._mix_paths.stems_manifest_file)
        if stems is None:
            return {}
        tree = build_track_tree(stems, frozenset(), self._curated, lines, percussion_lanes,
                                read_percussion_tracks_or_none(self._mix_paths.percussion_tracks_file))
        return WorkTracks(tree, self._curated, lines).curated_mix().shared

    def section_lines(self) -> dict[str, str]:
        """The lines of the sections of the open work the user split into lines, each with its section."""
        return dict(self._curated_mix.lines)

    def percussion_lanes(self) -> dict[str, int]:
        """The hits of each percussion instrument the drums transcription of the open work found (none before it):
        the tree makes a track of each one that has enough."""
        return dict(self._percussion_lanes)

    def splittable_sections(self) -> dict[str, int]:
        """The sections of the mixer with 2 or more lines that are still one track, with their number of lines."""
        return dict(self._splittable_sections)

    def reload_mix_if_stems_changed(self) -> None:
        """After a new (or redone) separation of the open work, loads the tracks again; after splitting a section into
        lines (or going back to 1), adds or removes its lines."""
        paths = self._mix_paths
        if paths is None or not paths.stems_manifest_file.is_file():
            return
        self.refresh_sung_tracks()
        if paths.stems_manifest_file.stat().st_mtime_ns != self._manifest_stamp:
            self.open_mix(paths, self._work_id)
            return
        before = (self._curated_mix.lines, self._curated_mix.dirty_lines, self._line_files, self._splittable_sections,
                  self._curated_mix.shared)
        self._read_section_lines()
        if (self._curated_mix.lines, self._curated_mix.dirty_lines, self._line_files, self._splittable_sections,
                self._curated_mix.shared) == before:
            return
        self._prune_missing_tracks(self._mix_state)
        if self._is_mix_loaded:
            self._send_mixer_sources()
            self._invalidate_stale_proxy()
        self._apply_levels()
        self._update_mix_engine()
        self.mix_state_changed.emit(self._mix_state.copy())

    def close_mix(self) -> None:
        """When the work closes: saves what is pending, goes back to the original and unloads the tracks."""
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._save_mix_state()
        if self.is_mix_sounding:
            self._stop_mix()
        self._cancel_optimize_job()
        if self._is_mix_loaded:
            self.track_mixer.send("unload")
        self._is_mix_loaded = False
        self._active_proxy = None
        self._part_renders, self._sent_part_renders, self._sent_sources = {}, {}, {}
        self._sung_files = {}
        if self.live_voices is not None:
            self.live_voices.set_tracks({})
            self.live_voices.set_active(False)
        self._mix_paths, self._work_id, self._stem_names = None, "", ()
        self._curated, self._curated_mix = None, NO_CURATION
        self._splittable_sections = {}
        self._percussion_lanes = {}
        self._recuration.cancel()
        self._mix_state = MixState()
        self._mix_history.clear()

    def are_tracks_loaded(self) -> bool:
        """The mixer has the separated tracks of the open work. A work without them still loads the mixer, with its
        original audio only."""
        return self._is_mix_loaded and bool(self._stem_names)

    def track_names(self) -> tuple[str, ...]:
        """The separated tracks of the open work, in the order of the manifest."""
        return self._stem_names

    def mix_track_ids(self) -> tuple[str, ...]:
        """The mixer tracks: the separated ones, the curated units of the background mix, the lines of each section
        and the percussion instruments that sound inside the drums."""
        return tuple(dict.fromkeys((*self._stem_names, *self._curated_mix.parents, *self._curated_mix.lines,
                                    *self._curated_mix.shared)))

    def curated_tracks(self) -> CuratedTracks | None:
        """The Other curation of the open work, with the user's decisions; None if it has none."""
        return self._curated

    def mix_state(self) -> MixState:
        return self._mix_state.copy()

    def is_original_active(self) -> bool:
        """The original audio sounds: there are no separated tracks or the mixer state leaves everything as recorded
       . It does not depend on what is heard (the sources of the tracks)."""
        return is_original_mix(self._mix_state, self._stem_names, self._curated_mix)

    def is_original_playback(self) -> bool:
        """What plays is the original recording alone: the mix leaves everything as recorded and no track plays its
        MIDI audio or its sung lyrics (Optimize and the exports have nothing to mix then)."""
        return (self.is_original_active() and not self.is_part_midi_wanted()
                and not self._voiced_tracks(self._mix_state))

    def set_track_volume_percent(self, track_id: str, volume_percent: float) -> None:
        """Volume of a track in percent, from 0 to 100: the unit the mixer shows and mix.json keeps."""
        percent = round(max(0.0, min(100.0, float(volume_percent))), VOLUME_DECIMALS)
        percent = int(percent) if percent.is_integer() else percent
        self._change_track(track_id, lambda settings: replace(settings, volume_percent=percent),
                           slider=volume_slider(track_id))

    def set_track_pan_percent(self, track_id: str, pan_percent: float) -> None:
        """Pan of a track in percent, from -100 (left) to 100 (right); 0 is the center."""
        percent = round(max(-MAX_PAN_PERCENT, min(MAX_PAN_PERCENT, pan_percent)))
        self._change_track(track_id, lambda settings: replace(settings, pan_percent=percent),
                           slider=pan_slider(track_id))

    def set_track_eq(self, track_id: str, band: str, value: float) -> None:
        """A knob of a track's equalizer (`low`, `mid`, `mid_hz`, `high` or `high_pass`); the change is ramped."""
        field_names = {"low": "low_db", "mid": "mid_db", "mid_hz": "mid_hz", "high": "high_db",
                       "high_pass": "high_pass_hz"}
        self._change_track(track_id,
                           lambda settings: replace(settings, eq=replace(settings.eq, **{field_names[band]: value})),
                           slider=eq_slider(track_id, band))

    def reset_track_eq(self, track_id: str) -> None:
        """Flattens a track's equalizer (right click on its knobs)."""
        self._change_track(track_id, lambda settings: replace(settings, eq=FLAT_EQ))

    def set_track_muted(self, track_id: str, is_muted: bool) -> None:
        self._change_track(track_id, lambda settings: replace(settings, is_muted=is_muted))

    def set_track_solo(self, track_id: str, is_solo: bool) -> None:
        """S of a track. A percussion instrument whose sound is inside its group's recording plays as MIDI while it is
        soloed (`with_track_solo`): it cannot sound alone from the recording."""
        self._check_track(track_id)
        self._change_mix(with_track_solo(self._mix_state, track_id, is_solo, self._curated_mix))

    def apply_preset(self, preset: MixPreset) -> None:
        self._change_mix(apply_preset(self._mix_state, preset))

    def set_play_along(self, is_enabled: bool) -> None:
        """The I play switch."""
        state = self._mix_state.copy()
        state.is_your_part_enabled = is_enabled
        self._change_mix(state)

    def set_my_part(self, track_id: str | None, instrument: str | None = None) -> None:
        """The Play along part. `instrument` is the catalog instrument chosen when it is not the track itself (a sax
        that sounds inside `other`); it does not change the sound, it is kept to name the part."""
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
        """Level of the guide, from 0.05 to 0.5 (5 to 50 %)."""
        state = self._mix_state.copy()
        state.your_part.guide_percent = max(MIN_GUIDE_PERCENT, min(MAX_GUIDE_PERCENT, round(level * 100)))
        self._change_mix(state, slider=GUIDE_SLIDER)

    def set_expanded_tracks(self, track_ids: list[str]) -> None:
        """The families expanded in the track list (kept per work, they do not change the sound)."""
        state = self._mix_state.copy()
        state.expanded = list(track_ids)
        self._change_mix(state)

    def record_curation(self, key: str, action: str, choice: str | None = None, instrument: str | None = None) -> None:
        """What the user decides about the curation: recover, remove, fold, return, answer
        or confirm. It is saved in curation.json and the mix keeps sounding with the new tracks."""
        if self._mix_paths is None or self._curated is None:
            raise ValueError("The open work has no curation")
        try:
            record_curation_decision(self._mix_paths.curation_file, key, action, choice, instrument)
        except CodedError as error:
            logger.error("Could not save the decision %s on %s: %s", action, key, error.info)
            self._report_error(error.info)
            return
        self._reload_curation()

    def record_curation_decisions(self, decisions: list[tuple[str, str]]) -> None:
        """Several decisions at once (`split` or `join`), as the answer to the split question of the mode ask-once."""
        if self._mix_paths is None or self._curated is None:
            raise ValueError("The open work has no curation")
        try:
            record_curation_decisions(self._mix_paths.curation_file, decisions)
        except CodedError as error:
            logger.error("Could not save the decisions %s: %s", decisions, error.info)
            self._report_error(error.info)
            return
        self._reload_curation()

    def is_recurating(self) -> bool:
        """A change of sensitivity is curating the work again in the background."""
        return self._recuration.is_running

    def set_sensitivity(self, sensitivity: str) -> None:
        """Curates the work again at another sensitivity, in the background and without separating again (seconds):
        the user's decisions are kept and the mix swaps its tracks when it ends (`curation_changed`). While it runs a
        new change is ignored."""
        if self._mix_paths is None or self._curated is None:
            raise ValueError("The open work has no curation")
        if sensitivity not in SENSITIVITIES:
            raise ValueError(f"unknown sensitivity {sensitivity!r}")
        if self._recuration.is_running or sensitivity == self._curated.sensitivity:
            return
        self._recuration.start(recurate_in_background, self._mix_paths.stems_dir, sensitivity)
        self.curation_changed.emit()

    def _on_recurated(self, error: ErrorInfo | None) -> None:
        if error is not None:
            self._report_error(error)
        if self._mix_paths is None:
            return
        self._reload_curation()

    def _on_recuration_failed(self, message: str) -> None:
        """An unexpected error (not a CodedError) while curating again: the work keeps its curation as it was."""
        logger.error("Curating the separated tracks again failed: %s", message)
        if self._mix_paths is not None:
            self._reload_curation()

    def reload_curation(self) -> None:
        """Reads the curation again with the grouping settings now in the environment (the person changed them): the
        tree of tracks is derived anew from the same files, without separating again."""
        if self._mix_paths is not None:
            self._reload_curation()

    def _reload_curation(self) -> None:
        """Reads curation.json again after a decision or a new sensitivity: the mixer swaps the sources that changed
        and the panel tracks are rebuilt."""
        previous_sources = self._curated_sources()
        previous_state = self._mix_state.copy()
        self._read_curation()
        changed, self._mix_state = self._mix_state, previous_state
        if self._is_mix_loaded and self._curated is not None and self._curated_sources() != previous_sources:
            self._send_mixer_sources(changed)
        self.curation_changed.emit()
        if changed == self._mix_state:
            if self._is_mix_loaded:
                self._invalidate_stale_proxy()
            self.mix_state_changed.emit(changed.copy())
            return
        self._change_mix(changed, is_user_edit=False)

    def _curated_sources(self) -> dict[str, str]:
        """The files of the curated units and of the lines the mixer plays (they change with the user's decisions)."""
        units = self._curated.source_files() if self._curated is not None else {}
        return {**units, **self._line_files}

    def _check_track(self, track_id: str) -> None:
        if track_id not in self.mix_track_ids():
            raise ValueError(f"The work has no track {track_id!r}")

    def _change_track(self, track_id: str, change, slider: str = "", is_saved_now: bool = False) -> None:
        self._check_track(track_id)
        state = self._mix_state.copy()
        settings = change(state.settings(track_id))
        if settings.is_default():
            state.tracks.pop(track_id, None)
        else:
            state.tracks[track_id] = settings
        self._change_mix(state, slider=slider, is_saved_now=is_saved_now)

    def can_undo_mix(self) -> bool:
        return self._mix_history.can_undo()

    def can_redo_mix(self) -> bool:
        return self._mix_history.can_redo()

    def undo_mix(self) -> bool:
        """Undoes the last mixer change (M, S, volumes, shortcuts, Play along). False with nothing to undo."""
        return self._restore_mix(self._mix_history.undo(self._mix_state))

    def redo_mix(self) -> bool:
        return self._restore_mix(self._mix_history.redo(self._mix_state))

    def _restore_mix(self, state: MixState | None) -> bool:
        """Goes back to a state of the history. The tracks the work no longer has (a curated unit the user removed
        later) are forgotten, and the Play along part too if it was one of them."""
        if state is None:
            return False
        self._prune_missing_tracks(state)
        self._change_mix(state, is_user_edit=False)
        return True

    def _change_mix(self, state: MixState, is_user_edit: bool = True, slider: str = "",
                    is_saved_now: bool = False) -> None:
        """Applies a new mixer state. A user change (not an undo, nor what a curation decision brings along) goes into
        the undo history; consecutive ones of the same `slider` make a single step. It is saved after a moment, or
        before anyone is told when `is_saved_now` (what reads work.json, like the render of a part, needs it)."""
        if state == self._mix_state:
            return
        if is_user_edit and self._mix_history.record(self._mix_state, state, slider):
            self.mix_edited.emit()
        self._mix_state = state
        if self._mix_paths is not None:
            if is_saved_now:
                self._save_timer.stop()
                self._save_mix_state()
            else:
                self._save_timer.start()
        if self._derive_listening_mode():
            self.apply_listening_mode()
        else:
            self._send_mixer_gains()
            self._update_mix_engine()
        self.mix_state_changed.emit(state.copy())
        # A track that now has to sound as MIDI may still be loading its voice: its row says so.
        self.midi_loading_changed.emit()

    def _source_gains(self) -> dict[str, float]:
        return source_gains(self._mix_state, self._stem_names, self._curated_mix)

    def _source_pans(self) -> dict[str, float]:
        return source_pans(self._mix_state, self._stem_names, self._curated_mix)

    def current_source_pans(self) -> dict[str, float]:
        """The pan of each file of the current mix (from -1 to 1; Optimize and the video export use it)."""
        return self._source_pans()

    def _source_eqs(self) -> dict[str, EqChain]:
        return source_eqs(self._mix_state, self._stem_names, self._curated_mix)

    def current_source_eqs(self) -> dict[str, EqChain]:
        """The equalizer of each file of the current mix (Optimize and the export use it)."""
        return self._source_eqs()

    def current_playback_mix(self) -> tuple[dict[str, float], dict[str, float], dict[str, EqChain]]:
        """The gains, pans and equalizers of what the mix plays (the ones Optimize and the exports use): the file of
        each recorded track and the MIDI audio of each track with the MIDI source."""
        renders = self._played_parts() if self.is_part_midi_wanted() else ()
        return playback_mix(self._mix_state, self._stem_names, renders, self._curated_mix, tuple(self._sung_files))

    def live_tracks_without_render(self) -> tuple[str, ...]:
        """The tracks that play live and have no up-to-date render on disk: the exports and Optimize mix the render of
        what the user hears, so these are rendered (on demand) before them."""
        midi = self._midi_tracks(self._mix_state)
        pending = tuple(track for track in self._ready_live_tracks()
                        if track in midi and track not in self._sent_part_renders)
        if not pending or self._mix_paths is None or not self.is_part_midi_wanted():
            return ()
        try:
            rendered = current_renders(self._mix_paths.root)
        except CodedError as error:
            logger.error("Could not read the renders of %s: %s", self._mix_paths.root, error)
            return pending
        return tuple(track for track in pending if track not in rendered)

    def _midi_sounds(self) -> dict[str, str]:
        """The sound chosen for each track that plays its MIDI: what its render (or live voice) is made with."""
        return {track: settings.sound for track, settings in self._mix_state.tracks.items()
                if settings.sound and settings.source == TrackSource.MIDI}

    def live_part_gains(self) -> dict[str, float]:
        """The gain of the render (`part_term`) each live track would have in an export: part of the Optimize key."""
        gains = self.current_playback_mix()[0]
        return {part_term(track): gains[part_term(track)] for track in self._ready_live_tracks()
                if part_term(track) in gains}

    def current_source_gains(self) -> dict[str, float]:
        """The gains of each file of the current mix (the ones Optimize and the video export use)."""
        return self._source_gains()

    def current_meter_gains(self) -> dict[str, float]:
        """At what gain each curated unit of the current mix is heard."""
        return self._meter_gains()

    def _meter_gains(self) -> dict[str, float]:
        return meter_gains(self._mix_state, self._stem_names, self._curated_mix)

    def is_transcription_wanted(self) -> bool:
        """What is heard includes the MIDI and the mixer plays the rendered transcription: neither the parts nor the
        live piano play it. A work with tracks never plays it: each track plays its own MIDI, or its recording while
        that MIDI is not ready, never the notes of the whole work with another instrument."""
        return (self.transcription_path is not None and self.listening_mode != ListeningMode.ORIGINAL
                and not self.mix_track_ids() and not self.is_part_midi_wanted() and not self.is_live_piano_ready())

    def _listening_shares(self) -> tuple[float, float]:
        """How loud the recording and the MIDI sound in the mixer. With the audio of the parts each track chooses
        between its recording and its MIDI (`_mixer_gains`); the rendered transcription replaces the whole recording."""
        if self.is_part_midi_wanted():
            return 1.0, 1.0
        if self.is_transcription_wanted():
            return listening_gains(self.listening_mode, self.has_recording)
        return 1.0, 0.0

    def _midi_tracks(self, state: MixState) -> frozenset[str]:
        """The tracks that play their MIDI audio now: MIDI source and a render the mixer has."""
        if not self.is_part_midi_wanted():
            return frozenset()
        return midi_tracks(state, self._stem_names, self._played_parts(), self._curated_mix)

    def _voiced_tracks(self, state: MixState) -> frozenset[str]:
        """The tracks that play their lyrics sung by the synthetic voice now: that source and a sung track."""
        return sung_tracks(state, self._sung_files) - self._midi_tracks(state)

    def _mixer_gains(self, state: MixState | None = None) -> dict[str, float]:
        """What the mixer gets: the original audio, while the mix leaves everything as recorded, or else the recorded
        tracks, with their share of what is heard and, for each track with the MIDI source and a render, its MIDI audio
        with the M, S and volume of its lane in place of its recording; or the rendered transcription."""
        state = self._mix_state if state is None else state
        recorded_share, midi_share = self._listening_shares()
        midi = self._midi_tracks(state)
        voiced = self._voiced_tracks(state)
        recorded = recorded_state(state, midi | voiced)
        is_original = is_original_mix(recorded, self._stem_names, self._curated_mix)
        track_share = 0.0 if is_original else recorded_share
        gains = {ORIGINAL_SOURCE: recorded_share if is_original else 0.0}
        gains.update({name: gain * track_share
                      for name, gain in source_gains(recorded, self._stem_names, self._curated_mix).items()})
        rendered = self._mixed_part_renders()
        for track, gain in part_gains(state, self._stem_names, self._played_parts(), self._curated_mix).items():
            if track in self._sent_part_renders:
                gains[part_term(track)] = gain * midi_share if track in midi and track in rendered else 0.0
        # The sung lyrics are a recording too: they sound with the recorded tracks, in place of their track.
        for track, gain in part_gains(state, self._stem_names, tuple(self._sung_files), self._curated_mix).items():
            gains[sung_term(track)] = gain * recorded_share if track in voiced else 0.0
        # Play along on a line that is not clean: the sister lines sound in MIDI instead of the section's recording.
        for track, gain in line_fallback_gains(state, self._stem_names, self._curated_mix).items():
            if track in self._sent_part_renders:
                gains[part_term(track)] = gains.get(part_term(track), 0.0) + gain * recorded_share
        gains[TRANSCRIPTION_SOURCE] = midi_share if self.is_transcription_wanted() else 0.0
        return gains

    def needs_line_fallback(self) -> bool:
        """Play along chose a line that is not clean: its sister lines need their MIDI audio."""
        return bool(line_fallback_gains(self._mix_state, self._stem_names, self._curated_mix))

    def _mixer_meter_gains(self, state: MixState | None = None) -> dict[str, float]:
        """The gain each track's meter reads with. While the original audio sounds in their place, the tracks are
        read only for their meters, at the gain they would sound with."""
        state = self._mix_state if state is None else state
        recorded_share = self._listening_shares()[0]
        state = recorded_state(state, self._midi_tracks(state) | self._voiced_tracks(state))
        gains = meter_gains(state, self._stem_names, self._curated_mix)
        if is_original_mix(state, self._stem_names, self._curated_mix):
            gains = source_gains(state, self._stem_names, self._curated_mix) | gains
        return {name: gain * recorded_share for name, gain in gains.items()}

    def _mixer_pans(self, state: MixState | None = None) -> dict[str, float]:
        state = self._mix_state if state is None else state
        pans = source_pans(state, self._stem_names, self._curated_mix)
        for track, pan in part_pans(state, self._stem_names, self._sent_part_renders, self._curated_mix).items():
            pans[part_term(track)] = pan
        for track, pan in part_pans(state, self._stem_names, tuple(self._sung_files), self._curated_mix).items():
            pans[sung_term(track)] = pan
        return pans

    def _mixer_eqs(self, state: MixState | None = None) -> dict[str, EqChain]:
        state = self._mix_state if state is None else state
        eqs = source_eqs(state, self._stem_names, self._curated_mix)
        for track, chain in part_eqs(state, self._stem_names, self._sent_part_renders, self._curated_mix).items():
            eqs[part_term(track)] = chain
        for track, chain in part_eqs(state, self._stem_names, tuple(self._sung_files), self._curated_mix).items():
            eqs[sung_term(track)] = chain
        return eqs

    def _save_mix_state(self) -> None:
        if self._mix_paths is None:
            return
        try:
            save_mix_state(self._mix_paths, self._mix_state)
        except (CodedError, OSError) as error:
            info = ErrorInfo.from_exception(error)
            logger.error("Could not save the mixer state of %s: %s", self._mix_paths.root, info)
            self._report_error(info)

    def _report_error(self, info: ErrorInfo) -> None:
        self.error_occurred.emit(error_text(info))

    def _on_mix_loaded(self, _duration: float) -> None:
        if self._mix_paths is None:
            return
        self._is_mix_loaded = True
        self.track_mixer.send("loop", *self._mix_loop())
        self._send_click_state()
        if self._sent_part_renders != self._part_renders or self._sent_sources != self._mixer_sources():
            self._send_mixer_sources()
        self._apply_levels()
        self._update_mix_engine()

    def _on_mix_failed(self, info: ErrorInfo) -> None:
        """The mixer cannot sound (unreadable tracks, no device, the process died): mpv plays the original audio."""
        logger.error("Track mixer not available: %s", info)
        self._forget_count_in()
        if self.is_mix_sounding:
            self._stop_mix()
        self._is_mix_loaded = False
        self._sent_sources = {}
        self._report_error(info)

    def _on_mix_process_ended(self) -> None:
        """The mixer process died: it is started again with the current state (gains, solo, mute, speed, loop and the
        clock position; the new mixer resumes when it loads). Meanwhile mpv plays the original audio. If it was already
        restarted MIX_RESTART_LIMIT times in MIX_RESTART_WINDOW_SECONDS, or it cannot load, the interface says so and
        the original goes on."""
        if self.is_terminated or self._mix_paths is None:
            return
        now = time.monotonic()
        self._mix_restarts = [moment for moment in self._mix_restarts if now - moment < MIX_RESTART_WINDOW_SECONDS]
        if len(self._mix_restarts) >= MIX_RESTART_LIMIT or not self._mixer_sources():
            self._on_mix_failed(ErrorInfo("mix-process-ended"))
            return
        self._mix_restarts.append(now)
        logger.warning("Restarting the mixer process of %s (restart %d of %d)", self._mix_paths.root,
                       len(self._mix_restarts), MIX_RESTART_LIMIT)
        self._is_mix_loaded = False
        self._is_waiting_for_restart = False
        self._hold_timer.stop()
        self.is_mix_sounding = False
        self._apply_mute()
        self._apply_mpv_audio()
        self._send_mix_load()

    def _wants_mix(self) -> bool:
        """The mix sounds as soon as the mixer has what is heard: the original audio or the tracks and, when it
        plays it, the rendered transcription. Until then (or if the mixer fails) mpv sounds alone."""
        if not self._is_mix_loaded:
            return False
        if self.is_transcription_wanted() and TRANSCRIPTION_SOURCE not in self._sent_sources:
            return False
        return not (self.is_original_active() and self.has_recording and ORIGINAL_SOURCE not in self._sent_sources)

    def _update_mix_engine(self) -> None:
        if self.is_terminated:
            return
        is_wanted = self._wants_mix()
        if is_wanted and not self.is_mix_sounding:
            self._start_mix()
        elif not is_wanted and self.is_mix_sounding:
            self._stop_mix()

    def _start_mix(self) -> None:
        """From mpv to the mix: mpv goes silent and stops correcting the pitch, and the mix starts where the clock
        is."""
        self.is_mix_sounding = True
        self._apply_mute()
        self._apply_mpv_audio()
        self.track_mixer.send("seek", self.clock.now(), False)
        self.track_mixer.send("play", self.clock.is_playing)
        self.track_mixer.send("open")

    def _stop_mix(self) -> None:
        """From the mix to mpv (the mixer failed or the work closes): the mix stops and mpv is heard with its own pitch
        and tempo."""
        self.is_mix_sounding = False
        self._forget_count_in()
        self._is_waiting_for_restart = False
        self._hold_timer.stop()
        self.track_mixer.send("play", False)
        self.track_mixer.send("close")
        self._apply_mpv_audio()
        self._apply_mute()
        self._clear_levels()

    def _release_mix_hold(self) -> None:
        self._hold_timer.stop()
        if self._is_waiting_for_restart:
            self._is_waiting_for_restart = False
            self.track_mixer.send("hold", False)

    def _clear_levels(self) -> None:
        """The meters go back to zero (pause or end of the mix)."""
        track_ids = self.mix_track_ids()
        self.track_levels_changed.emit({name: 0.0 for name in track_ids})
        self.track_stereo_levels_changed.emit({name: (0.0, 0.0) for name in track_ids})
        self.master_levels_changed.emit((0.0, 0.0))
        self.levels_cleared.emit()

    def _on_mix_position(self, seconds: float, stamp: float, levels: dict, master: tuple) -> None:
        """What the mixer reports while it sounds: the clock follows the mix, the meters get the level of each track
        and, if the video drifted far, mpv jumps to where the mix sounds."""
        if not self.is_mix_sounding or not self.clock.is_playing or self._is_waiting_for_restart:
            return
        self.clock.observe(seconds, stamp)
        stereo = {name: self._track_level(levels, name) for name in self.mix_track_ids()}
        for parent, children in present_children(self._stem_names).items() if self._sent_part_renders else ():
            stereo[parent] = tuple(max(pair)
                                   for pair in zip(stereo[parent], *(stereo[child] for child in children),
                                                   strict=False))
        self.track_levels_changed.emit({name: max(pair) for name, pair in stereo.items()})
        self.track_stereo_levels_changed.emit(stereo)
        self.master_levels_changed.emit(master)
        self._correct_video_drift(seconds, stamp)

    @staticmethod
    def _track_level(levels: dict, track: str) -> tuple[float, float]:
        """Level of a lane: the highest of its recorded track, its MIDI audio and its sung lyrics, per channel."""
        sources = [levels.get(name, (0.0, 0.0)) for name in (track, part_term(track), sung_term(track))]
        return max(level[0] for level in sources), max(level[1] for level in sources)

    def video_drift(self, mix_seconds: float, stamp: float) -> float | None:
        """How far the video (mpv) is ahead (+) or behind (-) the mix at the instant `stamp`."""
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
        logger.info("Video %.0f ms off the mix: mpv jumps to %.3f s", drift * 1000, target)
        self._run_async(QT_TRANSLATE_NOOP("Player", "Could not seek: {error}"), "seek", str(target), "absolute+exact")
