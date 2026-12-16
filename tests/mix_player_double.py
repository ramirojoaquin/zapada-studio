"""Double of the mix player (`PlayerController`) with the same API: it reads and saves the state in work.json like
it does and reports each change. It opens no sound device and loads no tracks: the interface tests with this
double need no audio files."""
from __future__ import annotations

import copy
from dataclasses import replace

from PySide6.QtCore import QObject, Signal

from zapada.audio.click import ClickSettings
from zapada.audio.equalizer import FLAT_EQ
from zapada.audio.mix_state import (
    FLAT_EQ,
    GUIDE_SLIDER,
    NO_CURATION,
    MixHistory,
    MixPreset,
    MixState,
    PartMode,
    TrackSettings,
    TrackSource,
    apply_preset,
    eq_slider,
    load_mix_state,
    meter_gains,
    pan_slider,
    save_mix_state,
    source_gains,
    volume_slider,
    with_track_solo,
)
from zapada.audio.track_tree import active_preset
from zapada.errors import CodedError
from zapada.separation.curated_tracks import CuratedTracks, read_curated_tracks, record_curation_decision
from zapada.separation.recuration import recurate_work
from zapada.separation.stems import read_manifest_or_none
from zapada.works.work import WorkPaths


class FakeMixPlayer(QObject):
    mix_state_changed = Signal(object)
    track_levels_changed = Signal(dict)
    track_stereo_levels_changed = Signal(dict)
    master_levels_changed = Signal(tuple)
    levels_cleared = Signal()
    pause_changed = Signal(bool)
    curation_changed = Signal()
    mix_edited = Signal()
    listening_changed = Signal()
    optimize_invalidated = Signal()
    optimize_ready = Signal()
    optimize_stopped = Signal()
    click_changed = Signal()
    midi_loading_changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.state = MixState()
        self.history = MixHistory()
        self._recorded = MixState()
        self.paths: WorkPaths | None = None
        self.names: tuple[str, ...] = ()
        self.curation: CuratedTracks | None = None
        self.lines: dict[str, str] = {}
        self.shared: dict[str, str] = {}
        # The tracks whose lyrics the synthetic voice already sang.
        self.sung_tracks: set[str] = set()
        self.calls: list[tuple] = []
        self.optimize_count = 0
        self.is_optimize_possible = True
        self.is_part_midi_playing = False
        self.click = ClickSettings()
        self.is_click_possible = True

    def open_mix(self, paths: WorkPaths, work_id: str) -> None:
        self.close_mix()
        self.paths = paths
        manifest = read_manifest_or_none(paths.stems_manifest_file)
        self.names = () if manifest is None else tuple(stem.name for stem in manifest.stems)
        self.curation = read_curated_tracks(paths.curation_file) if self.names else None
        try:
            self.state = load_mix_state(paths)
        except CodedError:
            self.state = MixState()
        self.calls.append(("open_mix", work_id))
        self.history.clear()
        self._recorded = self.mix_state()
        self.mix_state_changed.emit(self.mix_state())

    def reload_mix_if_stems_changed(self) -> None:
        self.calls.append(("reload_mix_if_stems_changed",))

    def close_mix(self) -> None:
        self.paths, self.names, self.state, self.curation = None, (), MixState(), None

    def _curated_mix(self):
        curated = NO_CURATION if self.curation is None else self.curation.mix()
        return replace(curated, lines=dict(self.lines), shared=dict(self.shared))

    def section_lines(self) -> dict[str, str]:
        return dict(self.lines)

    def splittable_sections(self) -> dict[str, int]:
        return {}

    def percussion_lanes(self) -> dict[str, int]:
        return {}

    def has_sung_track(self, track: str) -> bool:
        return track in self.sung_tracks

    def mix_track_ids(self) -> tuple[str, ...]:
        return (*dict.fromkeys((*self.names, *self._curated_mix().parents, *self.lines, *self.shared)),)

    def current_source_gains(self) -> dict[str, float]:
        return source_gains(self.state, self.names, self._curated_mix())

    def current_meter_gains(self) -> dict[str, float]:
        return meter_gains(self.state, self.names, self._curated_mix())

    def curated_tracks(self) -> CuratedTracks | None:
        return self.curation

    def record_curation(self, key: str, action: str, choice: str | None = None, instrument: str | None = None) -> None:
        record_curation_decision(self.paths.curation_file, key, action, choice, instrument)
        self.curation = read_curated_tracks(self.paths.curation_file)
        self.calls.append(("record_curation", key, action, choice, instrument))
        self.curation_changed.emit()
        self.mix_state_changed.emit(self.mix_state())

    def set_sensitivity(self, sensitivity: str) -> None:
        """Like the player, but on the same thread: it curates again and reports."""
        recurate_work(self.paths.stems_dir, sensitivity)
        self.curation = read_curated_tracks(self.paths.curation_file)
        self.calls.append(("set_sensitivity", sensitivity))
        self.curation_changed.emit()
        self.mix_state_changed.emit(self.mix_state())

    def is_recurating(self) -> bool:
        return False

    def track_names(self) -> tuple[str, ...]:
        return self.names

    def _changed(self, *call, is_user_edit: bool = True, slider: str = "") -> None:
        """Like the player: a user change goes into the undo history (the same MixHistory)."""
        self.calls.append(call)
        if is_user_edit and self.history.record(self._recorded, self.state, slider):
            self.mix_edited.emit()
        self._recorded = self.mix_state()
        if self.paths is not None:
            save_mix_state(self.paths, self.state)
        self.mix_state_changed.emit(self.mix_state())

    def can_undo_mix(self) -> bool:
        return self.history.can_undo()

    def can_redo_mix(self) -> bool:
        return self.history.can_redo()

    def undo_mix(self) -> bool:
        state = self.history.undo(self.mix_state())
        if state is None:
            return False
        self.state = state
        self._changed("undo_mix", is_user_edit=False)
        return True

    def redo_mix(self) -> bool:
        state = self.history.redo(self.mix_state())
        if state is None:
            return False
        self.state = state
        self._changed("redo_mix", is_user_edit=False)
        return True

    def _track(self, track_id: str) -> TrackSettings:
        return self.state.tracks.setdefault(track_id, TrackSettings())

    def set_track_volume_percent(self, track_id: str, volume_percent: float) -> None:
        self._track(track_id).volume_percent = round(volume_percent)
        self._changed("set_track_volume_percent", track_id, volume_percent, slider=volume_slider(track_id))

    def set_track_pan_percent(self, track_id: str, pan_percent: float) -> None:
        self._track(track_id).pan_percent = round(pan_percent)
        self._changed("set_track_pan_percent", track_id, pan_percent, slider=pan_slider(track_id))

    def set_track_eq(self, track_id: str, band: str, value: float) -> None:
        field_names = {"low": "low_db", "mid": "mid_db", "mid_hz": "mid_hz", "high": "high_db",
                       "high_pass": "high_pass_hz"}
        settings = self._track(track_id)
        settings.eq = replace(settings.eq, **{field_names[band]: value})
        self._changed("set_track_eq", track_id, band, value, slider=eq_slider(track_id, band))

    def reset_track_eq(self, track_id: str) -> None:
        self._track(track_id).eq = FLAT_EQ
        self._changed("reset_track_eq", track_id)

    def set_track_muted(self, track_id: str, is_muted: bool) -> None:
        self._track(track_id).is_muted = is_muted
        self._changed("set_track_muted", track_id, is_muted)

    def set_track_solo(self, track_id: str, is_solo: bool) -> None:
        self.state = with_track_solo(self.state, track_id, is_solo, self._curated_mix())
        self._changed("set_track_solo", track_id, is_solo)

    def set_track_source(self, track_id: str, source: str) -> None:
        track = self._track(track_id)
        track.source, track.is_solo_midi = TrackSource(source), False
        self._changed("set_track_source", track_id, source)

    def set_track_sound(self, track_id: str, sound: str) -> None:
        self._track(track_id).sound = sound
        self._changed("set_track_sound", track_id, sound)

    def track_sound(self, track_id: str) -> str:
        return self.state.settings(track_id).sound

    def track_sound_choices(self, track_id: str) -> list:
        return []

    def midi_loading_tracks(self) -> frozenset[str]:
        return frozenset()

    def midi_loading_progress(self) -> tuple[int, int]:
        return 0, 0

    def apply_preset(self, preset: MixPreset) -> None:
        self.state = apply_preset(self.state, preset)
        self._changed("apply_preset", preset)

    def set_play_along(self, is_enabled: bool) -> None:
        self.state.is_your_part_enabled = is_enabled
        self._changed("set_play_along", is_enabled)

    def set_my_part(self, track_id: str | None, instrument: str | None = None) -> None:
        self.state.your_part.track = track_id
        self.state.your_part.instrument = instrument if track_id is not None else None
        self._changed("set_my_part", track_id)

    def set_part_mode(self, mode: PartMode) -> None:
        self.state.your_part.mode = PartMode(mode)
        self._changed("set_part_mode", mode)

    def set_guide_level(self, level: float) -> None:
        self.state.your_part.guide_percent = round(level * 100)
        self._changed("set_guide_level", level, slider=GUIDE_SLIDER)

    def set_expanded_tracks(self, track_ids: list[str]) -> None:
        self.state.expanded = list(track_ids)
        self._changed("set_expanded_tracks", tuple(track_ids))

    # The double sends its levels by hand: it behaves like a mix that is sounding, so the section does not derive levels
    # from the peaks.
    is_mix_sounding = True
    volume_percent = 100

    def is_original_active(self) -> bool:
        return active_preset(self.state) == MixPreset.ALL

    def is_original_playback(self) -> bool:
        return self.is_original_active()

    def needs_line_fallback(self) -> bool:
        return False

    def click_settings(self) -> ClickSettings:
        return self.click

    def can_click(self) -> bool:
        return self.is_click_possible

    def set_click_enabled(self, is_enabled: bool) -> None:
        self.click = replace(self.click, is_enabled=is_enabled)
        self.calls.append(("set_click_enabled", is_enabled))
        self.click_changed.emit()

    def set_click_volume(self, percent: int) -> None:
        self.click = replace(self.click, volume_percent=percent)
        self.calls.append(("set_click_volume", percent))
        self.click_changed.emit()

    def set_click_muted(self, is_muted: bool) -> None:
        self.click = replace(self.click, is_muted=is_muted)
        self.calls.append(("set_click_muted", is_muted))
        self.click_changed.emit()

    def is_optimized(self) -> bool:
        return False

    def mix_state(self) -> MixState:
        return copy.deepcopy(self.state)

    def is_part_midi_wanted(self) -> bool:
        return self.is_part_midi_playing

    def midi_track_count(self) -> tuple[int, int]:
        tracks = self.mix_track_ids()
        return sum(self.state.settings(track).source == TrackSource.MIDI for track in tracks), len(tracks)

    def sung_track_count(self) -> int:
        return 0

    def is_transcription_wanted(self) -> bool:
        return False

    def start_optimize(self) -> bool:
        self.optimize_count += 1
        return self.is_optimize_possible
