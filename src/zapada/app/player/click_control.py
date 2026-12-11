"""The click and the count-in from the player controller: settings, beat grid and the wait for the count before
releasing the video. The sound comes from the mixer process (zapada.audio.click), so the click needs the track mix
loaded: without separated tracks there is no click."""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QT_TRANSLATE_NOOP

from zapada.audio.click import MAX_COUNT_IN_BARS, ClickGrid, ClickSettings

PERCENT = 100.0


class ClickControlMixin:
    """The click of PlayerController. The host provides `track_mixer` and the mix state (`_is_mix_loaded`)."""

    def _init_click(self) -> None:
        self._click_settings = ClickSettings()
        self._click_grid: ClickGrid | None = None
        self._is_counting_in = False
        self._is_mix_started_by_count_in = False

    def click_settings(self) -> ClickSettings:
        return self._click_settings

    def has_click_grid(self) -> bool:
        return self._click_grid is not None and len(self._click_grid) > 0

    def can_click(self) -> bool:
        """The click sounds if there are separated tracks loaded and somewhere to take the beat from."""
        return self._is_mix_loaded and self.has_recording and self.has_click_grid()

    def is_click_wanted(self) -> bool:
        """The click or the count-in are asked for and can play: the mixer becomes the clock."""
        settings = self._click_settings
        return (settings.is_enabled or settings.count_in_bars > 0) and self.can_click()

    def is_counting_in(self) -> bool:
        return self._is_counting_in

    def set_click_grid(self, grid: ClickGrid | None) -> None:
        self._click_grid = grid
        self._send_click_grid()
        self._update_mix_engine()
        self.click_changed.emit()

    def set_click_settings(self, settings: ClickSettings) -> None:
        """Applies the whole settings (when a work opens); single ones go through the `set_click_*` methods."""
        self._click_settings = settings
        self._send_click_settings()
        self._update_mix_engine()
        self.click_changed.emit()

    def set_click_enabled(self, is_enabled: bool) -> None:
        self.set_click_settings(replace(self._click_settings, is_enabled=is_enabled))

    def set_click_volume(self, percent: int) -> None:
        self.set_click_settings(replace(self._click_settings, volume_percent=max(0, min(100, percent))))

    def set_click_muted(self, is_muted: bool) -> None:
        self.set_click_settings(replace(self._click_settings, is_muted=is_muted))

    def set_count_in_bars(self, bars: int) -> None:
        self.set_click_settings(replace(self._click_settings, count_in_bars=max(0, min(MAX_COUNT_IN_BARS, bars))))

    def set_click_bpm(self, bpm: float | None) -> None:
        self.set_click_settings(replace(self._click_settings, bpm=bpm))

    def _send_click_grid(self) -> None:
        if not self._is_mix_loaded:
            return
        grid = self._click_grid
        if grid is None or len(grid) == 0:
            self.track_mixer.send("click_grid", None)
        else:
            self.track_mixer.send("click_grid", grid.times.tolist(), grid.is_accent.tolist())

    def _send_click_settings(self) -> None:
        if not self._is_mix_loaded:
            return
        settings = self._click_settings
        amplitude = 0.0 if settings.is_muted else settings.volume_percent / PERCENT
        self.track_mixer.send("click", settings.is_enabled, amplitude)

    def _send_click_state(self) -> None:
        self._send_click_grid()
        self._send_click_settings()

    def _begin_count_in(self) -> bool:
        """With the count-in asked for, the video waits paused and the mixer counts and goes on by itself."""
        bars = self._click_settings.count_in_bars
        if not (self.is_mix_sounding and bars > 0 and self.can_click()) or self._is_counting_in:
            return False
        self._is_counting_in = True
        self.track_mixer.send("seek", self.clock.now(), False)
        self.track_mixer.send("count_in", bars)
        self.click_changed.emit()
        return True

    def _cancel_count_in(self) -> None:
        if not self._is_counting_in:
            return
        self._is_counting_in = False
        self.track_mixer.send("play", False)
        self.click_changed.emit()

    def _forget_count_in(self) -> None:
        """The mix stopped sounding or failed: the count will no longer end by itself."""
        if self._is_counting_in:
            self._is_counting_in = False
            self.click_changed.emit()

    def _on_counted_in(self) -> None:
        """The count ended: the mixer already sounds and the video starts with it (without restarting the mix)."""
        if not self._is_counting_in:
            return
        self._is_counting_in = False
        self._is_mix_started_by_count_in = True
        self._run(QT_TRANSLATE_NOOP("Player", "Could not play: {error}"), lambda: setattr(self.player, "pause", False))
        self.click_changed.emit()
