"""Calibración de la latencia de entrada a mano, con toques (COMP-06). Sin Qt.

La app da un clic regular y la persona toca junto con él (una tecla, una nota MIDI o un golpe al micrófono). Cada toque
se empareja con el clic más cercano y su desfase es la latencia de esa entrada más lo que la persona se adelantó o se
atrasó. Se descartan los primeros toques (todavía no agarró el pulso) y los desvíos atípicos, y la mediana del resto es
la latencia, en el mismo campo (`input_latency_ms`) que usa la calibración por loopback.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from statistics import median
from typing import Protocol

import numpy as np

from zapada.audio.latency_calibration import make_click
from zapada.errors import CodedError

SAMPLE_RATE = 48_000
BLOCK_FRAMES = 256
CLICK_PERIOD_SECONDS = 0.5
CLICK_COUNT = 14
LEAD_SECONDS = 1.0
TAIL_SECONDS = 0.5
# Los primeros toques se descartan: la persona todavía está agarrando el pulso.
DISCARD_FIRST_TAPS = 2
# Un toque es atípico si se aleja de la mediana más que esta cantidad de desvíos absolutos medianos, con un piso en
# milisegundos para que un grupo muy parejo no descarte todo.
OUTLIER_MAD_FACTOR = 3.0
MIN_OUTLIER_MS = 25.0
# Con menos toques válidos que estos la medición no es confiable.
MIN_TAPS = 5
# Más de media separación entre clics se confunde con el clic siguiente.
MAX_LATENCY_MS = CLICK_PERIOD_SECONDS * 1000.0 / 2
MILLISECONDS = 1000.0
# Golpe al micrófono: una muestra que supera este nivel y HIT_RATIO veces el ruido de fondo.
HIT_LEVEL = 0.05
HIT_RATIO = 6.0
HIT_REFRACTORY_SECONDS = 0.15
NOISE_SMOOTHING_BLOCKS = 8.0


class TapCalibrationError(CodedError):
    """La calibración con toques no pudo dar una latencia confiable."""


class ClickOutput(Protocol):
    def start(self) -> None: ...

    def stop(self) -> None: ...


OutputFactory = Callable[[Callable[[np.ndarray, float], None], int, int], ClickOutput]


def pair_taps(click_times: list[float], tap_times: list[float]) -> list[float]:
    """El desfase (s) de cada toque con el clic más cercano, en orden de toque."""
    if not click_times:
        return []
    clicks = np.asarray(click_times)
    return [float(tap - clicks[int(np.argmin(np.abs(clicks - tap)))]) for tap in tap_times]


def estimate_tap_latency_ms(click_times: list[float], tap_times: list[float]) -> float:
    """La latencia (ms) como la mediana de los desfases, sin los primeros toques ni los atípicos. Lanza
    `tap-latency-few-taps` si quedan pocos y `tap-latency-implausible` si el resultado es negativo (la persona tocó
    antes del clic: no hay latencia que descontar) o mayor que MAX_LATENCY_MS."""
    offsets_ms = [offset * MILLISECONDS for offset in pair_taps(click_times, tap_times)][DISCARD_FIRST_TAPS:]
    if len(offsets_ms) < MIN_TAPS:
        raise TapCalibrationError("tap-latency-few-taps", f"{len(offsets_ms)} taps after the first {DISCARD_FIRST_TAPS}")
    center = median(offsets_ms)
    spread = median(abs(offset - center) for offset in offsets_ms)
    limit = max(MIN_OUTLIER_MS, OUTLIER_MAD_FACTOR * spread)
    kept = [offset for offset in offsets_ms if abs(offset - center) <= limit]
    if len(kept) < MIN_TAPS:
        raise TapCalibrationError("tap-latency-few-taps", f"{len(kept)} regular taps")
    latency = median(kept)
    if not 0.0 <= latency <= MAX_LATENCY_MS:
        raise TapCalibrationError("tap-latency-implausible", f"{latency:.1f} ms")
    return latency


class TapMetronome:
    """El clic regular de la calibración. Toca CLICK_COUNT clics por la salida y anota en qué instante (reloj
    `time.monotonic`) sale cada uno por el parlante, el mismo reloj con que se sellan los toques."""

    def __init__(self, output_factory: OutputFactory, period_seconds: float = CLICK_PERIOD_SECONDS,
                 click_count: int = CLICK_COUNT) -> None:
        click = make_click(SAMPLE_RATE)
        self._starts = [round((LEAD_SECONDS + index * period_seconds) * SAMPLE_RATE) for index in range(click_count)]
        self._train = np.zeros(self._starts[-1] + len(click) + round(TAIL_SECONDS * SAMPLE_RATE), dtype=np.float32)
        for start in self._starts:
            self._train[start:start + len(click)] = click
        self._cursor = 0
        self.click_times: list[float] = []
        self._output = output_factory(self._render, SAMPLE_RATE, BLOCK_FRAMES)

    @property
    def is_finished(self) -> bool:
        return self._cursor >= len(self._train)

    def start(self) -> None:
        self._output.start()

    def stop(self) -> None:
        self._output.stop()

    def _render(self, output: np.ndarray, heard_at: float) -> None:
        """Llena un bloque estéreo; `heard_at` es cuándo suena su primera muestra."""
        output[:] = 0.0
        frames = len(output)
        block = self._train[self._cursor:self._cursor + frames]
        output[:len(block), :] = block[:, None]
        for index, start in enumerate(self._starts):
            if self._cursor <= start < self._cursor + frames and len(self.click_times) == index:
                self.click_times.append(heard_at + (start - self._cursor) / SAMPLE_RATE)
        self._cursor += frames


class MicrophoneHits:
    """Convierte los bloques del micrófono en toques: sella cada golpe con `clock` menos lo que el bloque lleva de
    antigüedad. Los bloques llegan del hilo de audio; `on_tap` se llama desde ese hilo."""

    def __init__(self, on_tap: Callable[[float], None], clock: Callable[[], float] = time.monotonic) -> None:
        self._on_tap = on_tap
        self._clock = clock
        self._noise = 0.0
        self._quiet_until = 0.0

    def on_block(self, block: np.ndarray, sample_rate: int) -> None:
        arrived = self._clock()
        threshold = max(HIT_LEVEL, self._noise * HIT_RATIO)
        over = np.flatnonzero(np.abs(block) >= threshold)
        if len(over) == 0 or arrived < self._quiet_until:
            level = float(np.sqrt(np.mean(np.square(block)))) if len(block) else 0.0
            self._noise += (level - self._noise) / NOISE_SMOOTHING_BLOCKS
            return
        self._quiet_until = arrived + HIT_REFRACTORY_SECONDS
        self._on_tap(arrived - (len(block) - int(over[0])) / sample_rate)
