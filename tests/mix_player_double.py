"""Doble del reproductor de la mezcla (fase F5a) con su misma API: guarda el estado en memoria y avisa cada cambio.
No abre ningún dispositivo de sonido: las pruebas de la interfaz nunca reproducen audio real."""
from __future__ import annotations

import copy

from PySide6.QtCore import QObject, Signal

from zapada.mix_state import MixPreset, MixState, PartMode, TrackSettings
from zapada.track_tree import active_preset


class FakeMixPlayer(QObject):
    mix_state_changed = Signal(object)
    track_levels_changed = Signal(dict)
    optimize_invalidated = Signal()
    optimize_ready = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.state = MixState()
        self.calls: list[tuple] = []
        self.optimize_count = 0

    def _changed(self, *call) -> None:
        self.calls.append(call)
        self.mix_state_changed.emit(self.mix_state())

    def _track(self, track_id: str) -> TrackSettings:
        return self.state.tracks.setdefault(track_id, TrackSettings())

    def set_track_gain(self, track_id: str, gain: float) -> None:
        self._track(track_id).volume_percent = round(gain * 100)
        self._changed("set_track_gain", track_id, gain)

    def set_track_muted(self, track_id: str, is_muted: bool) -> None:
        self._track(track_id).is_muted = is_muted
        self._changed("set_track_muted", track_id, is_muted)

    def set_track_solo(self, track_id: str, is_solo: bool) -> None:
        self._track(track_id).is_soloed = is_solo
        self._changed("set_track_solo", track_id, is_solo)

    def apply_preset(self, preset: MixPreset) -> None:
        part = self.state.your_part.track
        self.state.tracks = {}
        self.state.is_your_part_enabled = preset == MixPreset.WITHOUT_MY_PART and part is not None
        if preset == MixPreset.ONLY_MY_PART and part is not None:
            self.state.tracks[part] = TrackSettings(is_soloed=True)
        self._changed("apply_preset", preset)

    def set_play_along(self, is_enabled: bool) -> None:
        self.state.is_your_part_enabled = is_enabled
        self._changed("set_play_along", is_enabled)

    def set_my_part(self, track_id: str | None) -> None:
        self.state.your_part.track = track_id
        self._changed("set_my_part", track_id)

    def set_part_mode(self, mode: PartMode) -> None:
        self.state.your_part.mode = PartMode(mode).value
        self._changed("set_part_mode", mode)

    def set_guide_level(self, level: float) -> None:
        self.state.your_part.guide_percent = round(level * 100)
        self._changed("set_guide_level", level)

    def is_original_active(self) -> bool:
        return active_preset(self.state) == MixPreset.ALL

    def mix_state(self) -> MixState:
        return copy.deepcopy(self.state)

    def start_optimize(self) -> None:
        self.optimize_count += 1
