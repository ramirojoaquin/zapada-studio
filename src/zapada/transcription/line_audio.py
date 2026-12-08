"""El audio de cada línea de una sección (Coro 1, Trompeta 2...) con una máscara armónica guiada por sus notas.

En cada cuadro de la STFT del audio de la sección, cada nota que suena aporta un peine de armónicos sobre su altura
(HARMONICS armónicos con peso 1/raíz(n), cada uno una campana del ancho mayor entre MIN_WIDTH_BINS y WIDTH_SEMITONES);
cada línea se lleva la parte de la energía que le toca por su peine (máscara de Wiener) y lo que no explica ninguna
queda en el resto. Las líneas más el resto suman el audio de la sección.

`conflict_share` mide, por línea, la parte de su energía que cae en bins que otra línea también reclama con al menos
CONFLICT_RATIO de su peso: ahí la máscara reparte a ciegas. Una línea con más de CLEAN_CONFLICT_SHARE no es limpia
(Yo toco la reemplaza con la sección en MIDI). Medido en docs/app.md ("Secciones: líneas").
"""
from __future__ import annotations

from dataclasses import dataclass

import librosa
import numpy as np

FFT_SIZE = 4096
HOP = 512
HARMONICS = 24
MIN_WIDTH_BINS = 1.5
WIDTH_SEMITONES = 0.25
# Lo que no explica ninguna línea: un piso relativo al peine más fuerte de cada cuadro.
RESIDUAL_FLOOR = 0.05
CONFLICT_RATIO = 0.5
# Una línea es limpia si a lo sumo esta parte de su energía está en conflicto con otra.
CLEAN_CONFLICT_SHARE = 0.15


@dataclass(frozen=True)
class SeparatedLines:
    """El audio de cada línea (muestras por canales, en el orden de las líneas), el resto y el conflicto de cada una."""

    lines: list[np.ndarray]
    residual: np.ndarray
    conflict_shares: list[float]


def harmonic_comb(frequencies: np.ndarray, pitch: float, sample_rate: int) -> np.ndarray:
    """El peine de armónicos de una altura MIDI sobre las frecuencias de la STFT."""
    f0 = 440.0 * 2 ** ((pitch - 69) / 12)
    harmonics = np.arange(1, HARMONICS + 1, dtype=np.float64) * f0
    harmonics = harmonics[harmonics < sample_rate / 2][:, None]
    bin_hz = sample_rate / FFT_SIZE
    widths = np.maximum(MIN_WIDTH_BINS * bin_hz, harmonics * (2 ** (WIDTH_SEMITONES / 12) - 1))
    weights = 1 / np.sqrt(np.arange(1, len(harmonics) + 1))[:, None]
    return (weights * np.exp(-0.5 * ((frequencies[None, :] - harmonics) / widths) ** 2)).sum(axis=0)


def build_line_weights(notes: list[dict], lines: list[int], line_count: int, frame_count: int,
                       sample_rate: int) -> np.ndarray:
    """El peso (peine al cuadrado) de cada línea en cada bin y cuadro: (líneas, bins, cuadros)."""
    frequencies = np.fft.rfftfreq(FFT_SIZE, 1 / sample_rate)
    weights = np.zeros((line_count, len(frequencies), frame_count), dtype=np.float32)
    combs: dict[int, np.ndarray] = {}
    for note, line in zip(notes, lines, strict=True):
        first = max(0, int(note["start"] * sample_rate / HOP))
        last = min(frame_count, int(np.ceil(note["end"] * sample_rate / HOP)))
        if last <= first:
            continue
        if note["pitch"] not in combs:
            combs[note["pitch"]] = (harmonic_comb(frequencies, note["pitch"], sample_rate) ** 2).astype(np.float32)
        weights[line - 1, :, first:last] += combs[note["pitch"]][:, None]
    return weights


def separate_lines(audio: np.ndarray, sample_rate: int, notes: list[dict], lines: list[int],
                   line_count: int) -> SeparatedLines:
    """Reparte `audio` (muestras, canales) entre las líneas (`lines[i]`, de 1 a line_count, es la de `notes[i]`)."""
    frame_count = 1 + len(audio) // HOP
    weights = build_line_weights(notes, lines, line_count, frame_count, sample_rate)
    floor = RESIDUAL_FLOOR * weights.max(axis=(0, 1)) + 1e-9
    total = weights.sum(axis=0) + floor
    conflict = np.zeros(line_count)
    energy = np.zeros(line_count)
    outputs = np.zeros((line_count + 1, *audio.shape), dtype=np.float32)
    for channel in range(audio.shape[1]):
        spectrum = librosa.stft(audio[:, channel], n_fft=FFT_SIZE, hop_length=HOP)[:, :frame_count]
        power = np.abs(spectrum) ** 2
        for line in range(line_count + 1):
            mask = (weights[line] if line < line_count else np.broadcast_to(floor, total.shape)) / total
            outputs[line, :, channel] = librosa.istft(spectrum * mask, hop_length=HOP, n_fft=FFT_SIZE,
                                                      length=len(audio))
            if line == line_count:
                continue
            line_power = power * mask ** 2
            others = np.delete(weights, line, axis=0).max(axis=0) if line_count > 1 else np.zeros_like(mask)
            energy[line] += line_power.sum()
            conflict[line] += line_power[others >= CONFLICT_RATIO * weights[line]].sum()
    shares = [round(float(conflict[line] / energy[line]), 3) if energy[line] > 0 else 0.0
              for line in range(line_count)]
    return SeparatedLines(list(outputs[:line_count]), outputs[line_count], shares)


def is_clean_line(conflict_share: float) -> bool:
    return conflict_share <= CLEAN_CONFLICT_SHARE
