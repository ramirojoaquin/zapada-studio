"""Reloj de reproducción: interpola entre las lecturas de time-pos de mpv con un reloj monotónico."""
from __future__ import annotations

import time

SNAP_THRESHOLD_SECONDS = 0.25
CORRECTION_GAIN = 0.35


class PlaybackClock:
    """Estima la posición del video en cualquier instante, considerando la velocidad.

    mpv informa time-pos a la frecuencia de cuadros (25 por segundo); para dibujar a 60 por
    segundo se avanza con el reloj monotónico y cada lectura nueva corrige suavemente el
    desvío (o salta si es grande, por ejemplo tras un seek).
    """

    def __init__(self, duration: float = 0.0) -> None:
        self.duration = duration
        self._anchor_time = 0.0
        self._anchor_stamp = 0.0
        self._speed = 1.0
        self._is_playing = False

    def now(self, monotonic: float | None = None) -> float:
        stamp = time.monotonic() if monotonic is None else monotonic
        position = self._anchor_time
        if self._is_playing:
            position += (stamp - self._anchor_stamp) * self._speed
        return self._clamp(position)

    def _clamp(self, position: float) -> float:
        upper = self.duration if self.duration > 0 else position
        return min(max(position, 0.0), upper)

    def observe(self, observed_time: float, monotonic: float | None = None) -> None:
        """Incorpora una lectura de time-pos de mpv."""
        stamp = time.monotonic() if monotonic is None else monotonic
        difference = observed_time - self.now(stamp)
        if not self._is_playing or abs(difference) > SNAP_THRESHOLD_SECONDS:
            self._anchor_time = observed_time
        else:
            self._anchor_time = self.now(stamp) + difference * CORRECTION_GAIN
        self._anchor_stamp = stamp

    def jump(self, position: float, monotonic: float | None = None) -> None:
        """Salto explícito (seek del usuario): sin suavizado."""
        self._anchor_time = position
        self._anchor_stamp = time.monotonic() if monotonic is None else monotonic

    def set_playing(self, is_playing: bool, monotonic: float | None = None) -> None:
        stamp = time.monotonic() if monotonic is None else monotonic
        self._anchor_time = self.now(stamp)
        self._anchor_stamp = stamp
        self._is_playing = is_playing

    def set_speed(self, speed: float, monotonic: float | None = None) -> None:
        stamp = time.monotonic() if monotonic is None else monotonic
        self._anchor_time = self.now(stamp)
        self._anchor_stamp = stamp
        self._speed = speed

    @property
    def is_playing(self) -> bool:
        return self._is_playing

    @property
    def speed(self) -> float:
        return self._speed
