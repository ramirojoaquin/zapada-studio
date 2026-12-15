"""Playback clock: interpolates between mpv's time-pos readings with a monotonic clock."""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

SNAP_THRESHOLD_SECONDS = 0.25
CORRECTION_GAIN = 0.35


@dataclass(frozen=True, slots=True)
class ClockState:
    """Clock anchor: the position `anchor_time` was worth at the monotonic instant `anchor_stamp`. It is immutable and
    is replaced whole, so the live piano's audio thread reads it without locks and never sees a mix of two."""

    anchor_time: float = 0.0
    anchor_stamp: float = 0.0
    speed: float = 1.0
    is_playing: bool = False

    def position(self, monotonic: float) -> float:
        """Position without clipping to the duration at the instant `monotonic`."""
        if not self.is_playing:
            return self.anchor_time
        return self.anchor_time + (monotonic - self.anchor_stamp) * self.speed


class PlaybackClock:
    """Estimates the video's position at any instant, taking the speed into account.

    mpv reports time-pos at the frame rate (25 per second); to draw at 60 per second it advances with the monotonic
    clock and each new reading smoothly corrects the drift (or jumps if it is large, for example after a seek).
    """

    def __init__(self, duration: float = 0.0) -> None:
        self._duration = duration
        self._state = ClockState()
        # Receives each new state and the duration (the live piano passes them to its process).
        self.listener: Callable[[ClockState, float], None] | None = None
        # More receivers of the same state (the live voices' process), besides the live piano's `listener`.
        self.observers: list[Callable[[ClockState, float], None]] = []

    @property
    def duration(self) -> float:
        return self._duration

    @duration.setter
    def duration(self, duration: float) -> None:
        self._duration = duration
        self._notify()

    def _notify(self) -> None:
        if self.listener is not None:
            self.listener(self._state, self._duration)
        for observer in self.observers:
            observer(self._state, self._duration)

    def state(self) -> ClockState:
        return self._state

    def now(self, monotonic: float | None = None) -> float:
        stamp = time.monotonic() if monotonic is None else monotonic
        return self.clamp(self._state.position(stamp))

    def clamp(self, position: float) -> float:
        upper = self.duration if self.duration > 0 else position
        return min(max(position, 0.0), upper)

    def _replace(self, anchor_time: float, stamp: float, speed: float, is_playing: bool) -> None:
        self._state = ClockState(anchor_time, stamp, speed, is_playing)
        self._notify()

    def observe(self, observed_time: float, monotonic: float | None = None) -> None:
        """Takes in a time-pos reading from mpv."""
        stamp = time.monotonic() if monotonic is None else monotonic
        state = self._state
        current = self.now(stamp)
        difference = observed_time - current
        if not state.is_playing or abs(difference) > SNAP_THRESHOLD_SECONDS:
            anchor = observed_time
        else:
            anchor = current + difference * CORRECTION_GAIN
        self._replace(anchor, stamp, state.speed, state.is_playing)

    def jump(self, position: float, monotonic: float | None = None) -> None:
        """Explicit jump (the user's seek): without smoothing."""
        state = self._state
        self._replace(position, time.monotonic() if monotonic is None else monotonic, state.speed, state.is_playing)

    def set_playing(self, is_playing: bool, monotonic: float | None = None) -> None:
        stamp = time.monotonic() if monotonic is None else monotonic
        self._replace(self.now(stamp), stamp, self._state.speed, is_playing)

    def set_speed(self, speed: float, monotonic: float | None = None) -> None:
        stamp = time.monotonic() if monotonic is None else monotonic
        self._replace(self.now(stamp), stamp, speed, self._state.is_playing)

    @property
    def is_playing(self) -> bool:
        return self._state.is_playing

    @property
    def speed(self) -> float:
        return self._state.speed
