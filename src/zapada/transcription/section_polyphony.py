"""Cuántas voces a la vez tiene una pista (TRN-06): si una cabeza curada de cuerdas frotadas es un solista o una
sección.

Se mide sobre la salida "nota" de Basic Pitch (probabilidad por cuadro y semitono, 88 semitonos desde el la 0). En
cada cuadro donde la pista suena (a menos de ACTIVE_BELOW_PEAK_DB de su cuadro más fuerte y con alguna altura sobre
PEAK_THRESHOLD) se cuentan las alturas que son un máximo local sobre ese umbral, de la más fuerte a la más débil,
sin contar las que caen a 1 semitono de otra ya contada ni un armónico arriba de una más fuerte (los semitonos de
zapada.transcription.basic_pitch_notes). La polifonía es la parte de esos cuadros con 2 voces o más.

Medido en las pistas sueltas de URMP (docs/app.md, "Secciones de cuerdas"): los 62 instrumentos solos dan de 0,00 a
0,30 (el segundo violín de K515, con dobles cuerdas) y las 13 sumas de 2 a 5 instrumentos dan de 0,56 a 0,91. Con
SECTION_POLYPHONY a mitad de camino, la pista es una sección y va a Basic Pitch con varias voces; si no, es una
línea sola y sigue en SwiftF0.

En una sección de cuerdas frotadas Basic Pitch también escribe, más suaves, los armónicos altos de las notas (la 12.ª,
las 2 octavas, la 17.ª y la 19.ª: un fa6 y un do7 sobre un fa4), que el visor del violín tomaba como la melodía. De las
notas de una sección se quitan las que caen uno de esos intervalos arriba de otra más fuerte que suena a la vez
(`drop_high_overtones`); la octava queda, porque en una sección es un doblaje real (medido en docs/app.md).

Solo usa numpy: lo importa el motor de altura (extra `pitch`) y lo prueba la app.
"""
from __future__ import annotations

from bisect import bisect_left

import numpy as np

from zapada.transcription.basic_pitch_notes import OVERTONE_SEMITONES

PEAK_THRESHOLD = 0.3
ACTIVE_BELOW_PEAK_DB = 35.0
SECTION_POLYPHONY = 0.45
# Menos cuadros activos que esto (0,6 s a 86 cuadros por segundo) no alcanzan para medir: la pista cuenta como solista.
MIN_ACTIVE_FRAMES = 50
# Los armónicos que se quitan de una sección: todos los de zapada.transcription.basic_pitch_notes menos la octava.
HIGH_OVERTONE_SEMITONES = OVERTONE_SEMITONES - {12}


def frame_voices(frame: np.ndarray) -> int:
    """Las voces de un cuadro: máximos locales sobre PEAK_THRESHOLD que no son vecinos ni armónicos de uno más
    fuerte."""
    padded = np.concatenate(([-1.0], frame, [-1.0]))
    is_peak = (frame >= PEAK_THRESHOLD) & (frame >= padded[:-2]) & (frame >= padded[2:])
    kept: list[int] = []
    for pitch in sorted(np.flatnonzero(is_peak), key=lambda index: -frame[index]):
        if any(abs(pitch - other) <= 1 or pitch - other in OVERTONE_SEMITONES for other in kept):
            continue
        kept.append(int(pitch))
    return len(kept)


def measure_polyphony(note: np.ndarray, frame_db: np.ndarray) -> float:
    """La parte de los cuadros activos con 2 voces o más (0 si hay menos de MIN_ACTIVE_FRAMES activos).

    `note` es la salida "nota" de Basic Pitch (cuadros por 88 semitonos) y `frame_db` el nivel de cada cuadro en dB."""
    frames = min(len(note), len(frame_db))
    if frames == 0:
        return 0.0
    note, frame_db = note[:frames], frame_db[:frames]
    active = (frame_db > frame_db.max() - ACTIVE_BELOW_PEAK_DB) & (note.max(axis=1) >= PEAK_THRESHOLD)
    if active.sum() < MIN_ACTIVE_FRAMES:
        return 0.0
    voices = np.array([frame_voices(frame) for frame in note[active]])
    return round(float((voices >= 2).mean()), 3)


def frame_levels(audio: np.ndarray, hop: float, frames: int) -> np.ndarray:
    """El nivel RMS en dB de cada cuadro del modelo (2 saltos de audio desde su inicio)."""
    width = round(2 * hop)
    levels = np.empty(frames, dtype=np.float64)
    for index in range(frames):
        start = int(index * hop)
        chunk = audio[start:start + width]
        levels[index] = np.sqrt(np.mean(np.square(chunk))) if len(chunk) else 0.0
    return 20 * np.log10(levels + 1e-6)


def is_section(polyphony: float) -> bool:
    return polyphony >= SECTION_POLYPHONY


def drop_high_overtones(events: list[dict]) -> list[dict]:
    """Los eventos (`pitch`, `start`, `end`, `amplitude`) sin los que caen un armónico alto (HIGH_OVERTONE_SEMITONES)
    arriba de otro más fuerte que suena a la vez. Mantiene el orden."""
    ordered = sorted(events, key=lambda event: event["start"])
    starts = [event["start"] for event in ordered]

    def is_overtone(event: dict) -> bool:
        return any(event["pitch"] - other["pitch"] in HIGH_OVERTONE_SEMITONES and other["amplitude"]
                   > event["amplitude"]
                   and other["end"] > event["start"] for other in ordered[:bisect_left(starts, event["end"])])

    return [event for event in events if not is_overtone(event)]
