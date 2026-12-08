"""Curva de altura continua de una voz (TRN-05) a partir del contorno de Basic Pitch (docs/formats.md, `pitch_curve`).

El contorno es una matriz cuadros x 264 bandas, 3 por semitono, con la probabilidad de que cada altura suene en cada
cuadro. La banda 1 (no la 0) es el La más grave del piano (MIDI 21): medido con tonos puros de 110 a 880 Hz, que sin
ese corrimiento salían 0,35 semitonos arriba. Por cuadro, la altura es el promedio de las bandas vecinas al
máximo pesado por su probabilidad (así sale con decimales, en fracciones de semitono); un cuadro cuyo máximo no llega
al umbral no tiene voz. La curva se guarda con paso fijo, tomando el cuadro más cercano a cada punto.

Solo usa numpy: lo importa también el motor de altura (extra `pitch`).
"""
from __future__ import annotations

import numpy as np

LOWEST_MIDI = 21
LOWEST_MIDI_BIN = 1
BINS_PER_SEMITONE = 3
# Probabilidad mínima del máximo del contorno para decir que hay voz en un cuadro.
VOICED_THRESHOLD = 0.3
# Bandas a cada lado del máximo que entran en el promedio (2 bandas = 2/3 de semitono).
NEIGHBOR_BINS = 2
# Paso de la curva: 2 cuadros de Basic Pitch (256 muestras a 22050 Hz cada uno), unos 23 ms.
CURVE_STEP_SECONDS = round(2 * 256 / 22050, 4)
DECIMALS = 2


def frame_pitches(contour: np.ndarray, threshold: float = VOICED_THRESHOLD) -> np.ndarray:
    """Altura MIDI con decimales por cuadro, NaN donde no hay voz."""
    if contour.size == 0:
        return np.zeros(0)
    peaks = np.argmax(contour, axis=1)
    pitches = np.full(contour.shape[0], np.nan)
    for frame, peak in enumerate(peaks):
        if contour[frame, peak] < threshold:
            continue
        low, high = max(0, peak - NEIGHBOR_BINS), min(contour.shape[1], peak + NEIGHBOR_BINS + 1)
        weights = contour[frame, low:high]
        center = float(np.sum(np.arange(low, high) * weights) / np.sum(weights))
        pitches[frame] = LOWEST_MIDI + (center - LOWEST_MIDI_BIN) / BINS_PER_SEMITONE
    return pitches


def build_pitch_curve(contour: np.ndarray, frame_times: np.ndarray, step: float = CURVE_STEP_SECONDS,
                      threshold: float = VOICED_THRESHOLD) -> dict:
    """La curva de `pitch_curve`: {start, step, midi}; `frame_times` es el tiempo en segundos de cada cuadro."""
    pitches = frame_pitches(contour, threshold)
    if pitches.size == 0:
        return {"start": 0.0, "step": step, "midi": []}
    points = np.arange(0.0, float(frame_times[-1]) + step / 2, step)
    nearest = np.clip(np.searchsorted(frame_times, points), 0, len(frame_times) - 1)
    previous = np.clip(nearest - 1, 0, len(frame_times) - 1)
    is_previous_closer = np.abs(frame_times[previous] - points) < np.abs(frame_times[nearest] - points)
    chosen = np.where(is_previous_closer, previous, nearest)
    values = pitches[chosen]
    return {"start": 0.0, "step": step,
            "midi": [None if np.isnan(value) else round(float(value), DECIMALS) for value in values]}


def limit_curve(curve: dict, low: int | None, high: int | None) -> dict:
    """La misma curva sin los puntos fuera del rango de la ficha (medio semitono de tolerancia por la afinación)."""
    if low is None and high is None:
        return curve
    floor = -np.inf if low is None else low - 0.5
    ceiling = np.inf if high is None else high + 0.5
    midi = [value if value is not None and floor <= value <= ceiling else None for value in curve["midi"]]
    return {**curve, "midi": midi}
