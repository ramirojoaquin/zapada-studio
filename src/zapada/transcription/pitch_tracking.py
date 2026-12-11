"""Notas y curva de altura de un seguidor de tono (SwiftF0, TRN-02) a partir de sus cuadros.

El seguidor da por cuadro una altura (Hz), una confianza (0 a 1, con voz desde 0,5) y un nivel (dB); la segmentación
de SwiftF0 (`segment_notes`) parte esos cuadros en notas con inicio, final y altura. Acá se pasa eso a los eventos
crudos del motor (`pitch`, `start`, `end`, `amplitude`, los mismos que da Basic Pitch) y a la curva de `pitch_curve`
de las voces (docs/formats.md). También la banda de búsqueda: el rango de la ficha con medio semitono de margen.

Solo usa numpy: lo importa el motor de altura (extra `pitch`) y lo prueba la app.
"""
from __future__ import annotations

import numpy as np

# Margen de la banda de búsqueda a cada lado del rango de la ficha: medio semitono (una nota desafinada entra).
RANGE_MARGIN_SEMITONES = 0.5
# Confianza desde la que un cuadro tiene voz: la calibración de SwiftF0.
VOICED_CONFIDENCE = 0.5
# Confianza desde la que un cuadro entra en una nota al segmentar. SwiftF0 la calibra en 0,5 (VOICED_CONFIDENCE), pero
# en una pista separada y suave la altura sale bien con confianza de 0,3 a 0,6 (el violonchelo de una obra de
# rock a -38 dBFS) y la segmentación la descarta: ver docs/app.md, "Cobertura de las notas".
NOTE_VOICING_THRESHOLD = 0.3
# La intensidad de una nota sale de su cuadro más fuerte comparado con el más fuerte de la pista: 40 dB por debajo
# (o más) es la intensidad mínima, como en la escala habitual de velocity MIDI.
DYNAMIC_RANGE_DB = 40.0
MIN_AMPLITUDE = 1 / 127
CONFIDENCE_EPSILON = 1e-4
DECIMALS = 2
# Pico al que se lleva la pista antes de SwiftF0. La confianza del modelo depende del nivel de entrada (no la
# compuerta de silencio, que no cambia nada): una unidad curada de Otros llega baja (los Vientos de una obra de funk,
# pico de -20 dBFS) y cada 3 o 4 dB de ganancia suman cuadros con voz sin perder precisión. Con el pico en -1 dBFS
# toda pista entra al mismo nivel: ver docs/app.md, "Vientos y violín de una obra de funk".
INPUT_PEAK = 10 ** (-1 / 20)


def midi_to_hz(midi: float) -> float:
    return 440.0 * 2.0 ** ((midi - 69.0) / 12.0)


def hz_to_midi(hz: np.ndarray | float) -> np.ndarray:
    return 69.0 + 12.0 * np.log2(np.asarray(hz, dtype=np.float64) / 440.0)


def search_band(low: int | None, high: int | None, model_low_hz: float, model_high_hz: float) -> tuple[float, float]:
    """La banda en Hz donde se busca la altura: el rango de la ficha (MIDI) con el margen, dentro del del modelo."""
    floor = model_low_hz if low is None else max(model_low_hz, midi_to_hz(low - RANGE_MARGIN_SEMITONES))
    ceiling = model_high_hz if high is None else min(model_high_hz, midi_to_hz(high + RANGE_MARGIN_SEMITONES))
    return floor, ceiling


def normalize_peak(audio: np.ndarray, peak: float = INPUT_PEAK) -> np.ndarray:
    """La pista con su pico en `peak`. Una pista muda (pico 0) queda igual: no hay nada que llevar arriba."""
    loudest = float(np.max(np.abs(audio))) if len(audio) else 0.0
    if loudest <= 0.0:
        return audio
    return (audio * (peak / loudest)).astype(audio.dtype)


def shift_voicing(confidence: np.ndarray, threshold: float = NOTE_VOICING_THRESHOLD) -> np.ndarray:
    """La confianza corrida para que `threshold` quede en 0,5, donde la segmentación de SwiftF0 decide si un cuadro
    tiene voz: se resta el logit del umbral al de cada cuadro. Un cuadro sin confianza (0) sigue en 0."""
    clipped = np.clip(np.asarray(confidence, dtype=np.float64), CONFIDENCE_EPSILON, 1 - CONFIDENCE_EPSILON)
    logit = np.log(clipped / (1 - clipped)) - np.log(threshold / (1 - threshold))
    return np.where(np.asarray(confidence) > 0, 1 / (1 + np.exp(-logit)), 0.0)


def notes_to_events(notes: list[tuple[float, float, float]], timestamps: np.ndarray,
                    loudness_db: np.ndarray) -> list[dict]:
    """Notas (inicio, final, altura en Hz) a eventos con la altura MIDI más cercana y la amplitud de su nivel."""
    if not notes:
        return []
    peaks = []
    for start, end, _ in notes:
        inside = (timestamps >= start) & (timestamps < end)
        peaks.append(float(np.max(loudness_db[inside])) if np.any(inside) else -np.inf)
    loudest = max(peaks)
    events = []
    for (start, end, pitch_hz), peak in zip(notes, peaks, strict=True):
        amplitude = 1.0 + (peak - loudest) / DYNAMIC_RANGE_DB if np.isfinite(peak) else MIN_AMPLITUDE
        events.append({"pitch": int(np.floor(hz_to_midi(pitch_hz) + 0.5)), "start": round(float(start), 4),
                       "end": round(float(end), 4),
                       "amplitude": round(float(np.clip(amplitude, MIN_AMPLITUDE, 1.0)), 4)})
    return events


def build_frame_curve(timestamps: np.ndarray, pitch_hz: np.ndarray, confidence: np.ndarray, frame_period: float,
                      threshold: float = VOICED_CONFIDENCE) -> dict:
    """La curva de `pitch_curve` con un punto por cuadro (`step` es el período de cuadro del seguidor): la altura
    MIDI con decimales, `None` sin voz."""
    step = round(float(frame_period), 4)
    if len(timestamps) == 0:
        return {"start": 0.0, "step": step, "midi": []}
    is_voiced = (confidence >= threshold) & np.isfinite(pitch_hz) & (pitch_hz > 0)
    midi = np.full(len(timestamps), np.nan)
    midi[is_voiced] = hz_to_midi(pitch_hz[is_voiced])
    return {"start": round(float(timestamps[0]), 4), "step": step,
            "midi": [None if np.isnan(value) else round(float(value), DECIMALS) for value in midi]}
