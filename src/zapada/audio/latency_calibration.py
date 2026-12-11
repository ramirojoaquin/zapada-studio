"""Calibración de la latencia de entrada (COMP-06): cuánto tarda en volver por el micrófono un sonido que sale por los
parlantes. Se reproduce un tren de clics (barridos cortos), se graba a la vez y se busca cada clic en la grabación por
correlación cruzada con interpolación de la muestra; el resultado es la mediana de los retardos medidos.
"""
from __future__ import annotations

import math
from statistics import median

import numpy as np

from zapada.audio.audio_input import AudioInput
from zapada.audio.audio_output import SAMPLE_RATE
from zapada.errors import CodedError

CLICK_COUNT = 6
CLICK_SECONDS = 0.01
CLICK_START_HZ = 1_000.0
CLICK_END_HZ = 8_000.0
CLICK_AMPLITUDE = 0.8
CLICK_SPACING_SECONDS = 0.4
# Silencio antes del primer clic y después del último: deja lugar para el retardo que se mide.
LEAD_SECONDS = 0.3
TAIL_SECONDS = 0.7
# Retardo máximo que se busca (s; menor que el espacio entre clics, para no tomar el siguiente) y pico mínimo de la
# correlación, relativo al ruido, para dar un clic por oído.
MAX_DELAY_SECONDS = 0.3
MIN_PEAK_RATIO = 8.0
# Con menos clics oídos que estos la medición no es confiable.
MIN_HEARD_CLICKS = 3
MILLISECONDS = 1000.0


def make_click(sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Un barrido de 1 a 8 kHz de 10 ms con ventana Hann: de banda ancha, así su correlación tiene un pico angosto."""
    count = int(sample_rate * CLICK_SECONDS)
    time = np.arange(count) / sample_rate
    sweep_rate = (CLICK_END_HZ - CLICK_START_HZ) / CLICK_SECONDS
    phase = 2.0 * math.pi * (CLICK_START_HZ * time + 0.5 * sweep_rate * time ** 2)
    return (CLICK_AMPLITUDE * np.sin(phase) * np.hanning(count)).astype(np.float32)


def make_click_train(sample_rate: int = SAMPLE_RATE, spacing_seconds: float = CLICK_SPACING_SECONDS,
                     click_count: int = CLICK_COUNT, lead_seconds: float = LEAD_SECONDS,
                     tail_seconds: float = TAIL_SECONDS) -> tuple[np.ndarray, list[int]]:
    """The signal to play and the sample where each click starts (shared by the loopback and the tap calibrations)."""
    click = make_click(sample_rate)
    starts = [round((lead_seconds + index * spacing_seconds) * sample_rate) for index in range(click_count)]
    train = np.zeros(starts[-1] + len(click) + round(tail_seconds * sample_rate), dtype=np.float32)
    for start in starts:
        train[start:start + len(click)] = click
    return train, starts


def measure_click_delay(recorded: np.ndarray, click: np.ndarray, expected_start: int, sample_rate: int) -> float | None:
    """Retardo (muestras, fraccionario) del clic que se esperaba en `expected_start`, o None si no se oye."""
    window_end = min(len(recorded), expected_start + int(MAX_DELAY_SECONDS * sample_rate) + len(click))
    window = recorded[expected_start:window_end].astype(np.float64)
    if len(window) < len(click):
        return None
    correlation = np.correlate(window, click.astype(np.float64), mode="valid")
    magnitude = np.abs(correlation)
    peak = int(np.argmax(magnitude))
    noise = float(np.median(magnitude))
    if noise <= 0.0 or magnitude[peak] < MIN_PEAK_RATIO * noise:
        return None
    return peak + _parabolic_offset(correlation, peak)


def _parabolic_offset(correlation: np.ndarray, peak: int) -> float:
    if peak == 0 or peak == len(correlation) - 1:
        return 0.0
    left, center, right = (abs(float(correlation[peak + step])) for step in (-1, 0, 1))
    curvature = left - 2.0 * center + right
    return 0.0 if curvature == 0.0 else 0.5 * (left - right) / curvature


def measure_latency_ms(recorded: np.ndarray, sample_rate: int = SAMPLE_RATE) -> float:
    """Retardo de la entrada en milisegundos a partir de la grabación del tren de clics. Lanza CodedError
    `latency-not-heard` si el micrófono no captó los clics."""
    click = make_click(sample_rate)
    _, starts = make_click_train(sample_rate)
    delays = [delay for start in starts
              if (delay := measure_click_delay(recorded, click, start, sample_rate)) is not None]
    if len(delays) < MIN_HEARD_CLICKS:
        raise CodedError("latency-not-heard", f"{len(delays)} of {len(starts)} clicks heard")
    return median(delays) / sample_rate * MILLISECONDS


def calibrate_input_latency(audio_input: AudioInput) -> float:
    """Reproduce el tren de clics por la salida, lo graba por el dispositivo de entrada elegido y devuelve la latencia
    en milisegundos."""
    train, _ = make_click_train()
    recorded = audio_input.record_loopback(train, SAMPLE_RATE)
    return measure_latency_ms(recorded)
