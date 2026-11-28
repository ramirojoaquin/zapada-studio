"""Reloj de reproducción: interpola entre las lecturas de time-pos de mpv con un reloj monotónico."""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

SNAP_THRESHOLD_SECONDS = 0.25
CORRECTION_GAIN = 0.35


@dataclass(frozen=True, slots=True)
class ClockState:
    """Ancla del reloj: la posición `anchor_time` valía en el instante monotónico `anchor_stamp`. Es inmutable y se
    reemplaza entera, así el hilo de audio del piano en vivo la lee sin candados y nunca ve una mezcla de dos."""

    anchor_time: float = 0.0
    anchor_stamp: float = 0.0
    speed: float = 1.0
    is_playing: bool = False

    def position(self, monotonic: float) -> float:
        """Posición sin recortar a la duración en el instante `monotonic`."""
        if not self.is_playing:
            return self.anchor_time
        return self.anchor_time + (monotonic - self.anchor_stamp) * self.speed


class PlaybackClock:
    """Estima la posición del video en cualquier instante, considerando la velocidad.

    mpv informa time-pos a la frecuencia de cuadros (25 por segundo); para dibujar a 60 por
    segundo se avanza con el reloj monotónico y cada lectura nueva corrige suavemente el
    desvío (o salta si es grande, por ejemplo tras un seek).
    """

    def __init__(self, duration: float = 0.0) -> None:
        self._duration = duration
        self._state = ClockState()
        # Recibe cada estado nuevo y la duración (el piano en vivo se los pasa a su proceso).
        self.listener: Callable[[ClockState, float], None] | None = None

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
        """Incorpora una lectura de time-pos de mpv."""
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
        """Salto explícito (seek del usuario): sin suavizado."""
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
