"""Umbral de presencia de las notas por pista (TRN-07): una nota solo existe donde su pista suena de verdad.

Los motores de notas encuentran notas donde la pista separada no suena: Basic Pitch normaliza cada ventana de 2 s,
así que en una pista casi muda lee el ruido y el eco de las otras como notas, y el modelo karaoke deja en los coros un
fantasma de la voz principal. Esto no se arregla en el motor sino mirando la pista: un detector de actividad por
energía da los tramos donde suena, y una nota fuera de ellos no se escribe.

- Nivel: RMS en dBFS por cuadros de FRAME_SECONDS (los canales juntos), leído en bloques.
- Activa: un cuadro abre un tramo si supera el piso absoluto (FLOOR_DBFS) y queda a menos de RANGE_DB de la
  referencia de la propia pista (el percentil REFERENCE_PERCENTILE de sus cuadros sobre el piso); el tramo sigue
  abierto hasta que el nivel cae HYSTERESIS_DB más abajo. Además la pista no puede quedar a MIX_RANGE_DB o más por
  debajo de la mezcla en ese cuadro (ahí no se oye). Los huecos de menos de GAP_SECONDS se cierran y los tramos de
  menos de MIN_SPAN_SECONDS se descartan.
- Una nota queda si se superpone con los tramos activos al menos MIN_OVERLAP_SECONDS (o la mitad de la nota, si es
  más corta).
- Sangrado (BLEED_SOURCES): una nota del coro que coincide en tiempo con una de la voz principal de la misma altura
  o a una o más octavas (Basic Pitch suele leer el eco una octava arriba) y suena BLEED_BELOW_DB o más por debajo de
  ella es el eco del modelo karaoke y se descarta.

Los números salen de la medición de docs/app.md ("Umbral de presencia"). Sin Qt ni modelos: corre en el entorno raíz,
dentro de la etapa transcribe-track.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile

FRAME_SECONDS = 0.05
BLOCK_SECONDS = 10
SILENCE_DBFS = -120.0
FLOOR_DBFS = -60.0
RANGE_DB = 30.0
REFERENCE_PERCENTILE = 95.0
HYSTERESIS_DB = 6.0
MIX_RANGE_DB = 30.0
GAP_SECONDS = 0.25
MIN_SPAN_SECONDS = 0.1
MIN_OVERLAP_SECONDS = 0.05
BLEED_BELOW_DB = 15.0
OCTAVE = 12
# Pista que sangra y la pista de la que trae el eco (el modelo karaoke deja la voz principal en los coros).
BLEED_SOURCES = {"backing_vocals": "lead_vocals"}


@dataclass(frozen=True)
class LevelEnvelope:
    """Nivel RMS en dBFS de una pista, un valor por cuadro de `frame_seconds` desde el segundo 0."""

    levels: np.ndarray
    frame_seconds: float = FRAME_SECONDS

    def frame(self, seconds: float) -> int:
        return int(seconds / self.frame_seconds)

    def level_over(self, start: float, end: float) -> float:
        """El nivel más alto de los cuadros que toca [start, end); fuera de la pista es silencio."""
        first = max(0, self.frame(start))
        last = max(first + 1, self.frame(end) + 1)
        chunk = self.levels[first:last]
        return float(chunk.max()) if len(chunk) else SILENCE_DBFS


@dataclass(frozen=True)
class PresenceResult:
    """Las notas que quedan y cuántas se descartaron por silencio y por sangrado."""

    notes: list[dict]
    dropped_silent: int
    dropped_bleed: int


def levels_from_samples(samples: np.ndarray, sample_rate: int, frame_seconds: float = FRAME_SECONDS) -> np.ndarray:
    """RMS en dBFS por cuadro de unas muestras (mono o con canales en la segunda dimensión); el último cuadro
    incompleto no cuenta."""
    mono = samples if samples.ndim == 1 else samples.mean(axis=1)
    hop = max(1, int(round(sample_rate * frame_seconds)))
    count = len(mono) // hop
    power = (mono[:count * hop].astype(np.float64).reshape(count, hop) ** 2).mean(axis=1)
    floor = 10 ** (SILENCE_DBFS / 10)
    return (10 * np.log10(np.maximum(power, floor))).astype(np.float32)


def read_level_envelope(path: Path, frame_seconds: float = FRAME_SECONDS) -> LevelEnvelope:
    """El nivel de un archivo de audio, leído en bloques de BLOCK_SECONDS (múltiplos exactos del cuadro)."""
    with soundfile.SoundFile(str(path)) as sound:
        hop = max(1, int(round(sound.samplerate * frame_seconds)))
        block_frames = hop * max(1, int(BLOCK_SECONDS / frame_seconds))
        chunks = [levels_from_samples(block, sound.samplerate, frame_seconds)
                  for block in sound.blocks(blocksize=block_frames, dtype="float32", always_2d=True)]
    levels = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
    return LevelEnvelope(levels, frame_seconds)


def reference_level(envelope: LevelEnvelope) -> float | None:
    """El nivel de referencia de la pista: el percentil REFERENCE_PERCENTILE de sus cuadros sobre el piso; None si
    ninguno lo supera (la pista no suena)."""
    loud = envelope.levels[envelope.levels > FLOOR_DBFS]
    return float(np.percentile(loud, REFERENCE_PERCENTILE)) if len(loud) else None


def find_active_frames(envelope: LevelEnvelope, mix: LevelEnvelope | None = None) -> np.ndarray:
    """Qué cuadros suenan (ver el docstring del módulo): umbral absoluto y relativo con histéresis, la mezcla, y
    después huecos cortos cerrados y tramos cortos descartados."""
    levels = envelope.levels
    reference = reference_level(envelope)
    if reference is None:
        return np.zeros(len(levels), dtype=bool)
    opening = max(FLOOR_DBFS, reference - RANGE_DB)
    closing = opening - HYSTERESIS_DB
    active = np.zeros(len(levels), dtype=bool)
    is_open = False
    for index, level in enumerate(levels):
        is_open = level >= opening if not is_open else level >= closing
        active[index] = is_open
    if mix is not None:
        mix_levels = np.full(len(levels), SILENCE_DBFS, dtype=np.float32)
        shared = min(len(levels), len(mix.levels))
        mix_levels[:shared] = mix.levels[:shared]
        active &= levels > mix_levels - MIX_RANGE_DB
    active = close_gaps(active, round(GAP_SECONDS / envelope.frame_seconds))
    return drop_short_spans(active, round(MIN_SPAN_SECONDS / envelope.frame_seconds))


def frame_spans(mask: np.ndarray) -> list[tuple[int, int]]:
    """Los tramos de cuadros en True, como (primero, uno después del último)."""
    edges = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    return list(zip(np.flatnonzero(edges == 1).tolist(), np.flatnonzero(edges == -1).tolist()))


def close_gaps(mask: np.ndarray, max_gap_frames: int) -> np.ndarray:
    """Llena los huecos de hasta max_gap_frames cuadros entre dos tramos activos."""
    result = mask.copy()
    spans = frame_spans(mask)
    for (_, previous_end), (next_start, _) in zip(spans, spans[1:]):
        if next_start - previous_end <= max_gap_frames:
            result[previous_end:next_start] = True
    return result


def drop_short_spans(mask: np.ndarray, min_frames: int) -> np.ndarray:
    result = mask.copy()
    for start, end in frame_spans(mask):
        if end - start < min_frames:
            result[start:end] = False
    return result


def active_seconds_over(active: np.ndarray, frame_seconds: float, start: float, end: float) -> float:
    """Segundos de [start, end) que caen en cuadros activos."""
    first = max(0, int(start / frame_seconds))
    last = min(len(active), int(np.ceil(end / frame_seconds)))
    total = 0.0
    for index in np.flatnonzero(active[first:last]) + first:
        total += max(0.0, min(end, (index + 1) * frame_seconds) - max(start, index * frame_seconds))
    return total


def is_note_present(note: dict, active: np.ndarray, frame_seconds: float) -> bool:
    length = note["end"] - note["start"]
    needed = min(MIN_OVERLAP_SECONDS, length / 2)
    return active_seconds_over(active, frame_seconds, note["start"], note["end"]) >= needed


def is_bleed(note: dict, envelope: LevelEnvelope, source_notes: list[dict], source: LevelEnvelope) -> bool:
    """La nota coincide en tiempo con una de la pista madre de la misma altura o a octavas, y suena BLEED_BELOW_DB o
    más por debajo de ella."""
    for other in source_notes:
        if (other["pitch"] - note["pitch"]) % OCTAVE or other["start"] >= note["end"] or note["start"] >= other["end"]:
            continue
        start, end = max(note["start"], other["start"]), min(note["end"], other["end"])
        if envelope.level_over(start, end) <= source.level_over(start, end) - BLEED_BELOW_DB:
            return True
    return False


def gate_notes(notes: list[dict], envelope: LevelEnvelope, mix: LevelEnvelope | None = None,
               bleed_notes: list[dict] | None = None, bleed_envelope: LevelEnvelope | None = None) -> PresenceResult:
    """Las notas que caen donde la pista suena y no son eco de la pista madre (`bleed_notes` y su nivel)."""
    active = find_active_frames(envelope, mix)
    present = [note for note in notes if is_note_present(note, active, envelope.frame_seconds)]
    if bleed_notes is None or bleed_envelope is None:
        return PresenceResult(present, len(notes) - len(present), 0)
    kept = [note for note in present if not is_bleed(note, envelope, bleed_notes, bleed_envelope)]
    return PresenceResult(kept, len(notes) - len(present), len(present) - len(kept))
