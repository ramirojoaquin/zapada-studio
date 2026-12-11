"""The audio of each line of a section (Choir 1, Trumpet 2...) with a harmonic mask guided by its notes.

In each STFT frame of the section's audio, each sounding note contributes a harmonic comb over its pitch (HARMONICS
harmonics with weight 1/sqrt(n), each a bell of the greater width between MIN_WIDTH_BINS and WIDTH_SEMITONES); each
line takes the share of energy that belongs to it by its comb (Wiener mask) and what no line explains stays in the
remainder. The lines plus the remainder add up to the section's audio.

`conflict_share` measures, per line, the share of its energy that falls in bins another line also claims with at least
CONFLICT_RATIO of its weight: there the mask splits blindly. A line with more than CLEAN_CONFLICT_SHARE is not clean
(Play along replaces it with the section in MIDI). Measured in docs/app.md ("Sections: lines").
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
# What no line explains: a floor relative to the strongest comb of each frame.
RESIDUAL_FLOOR = 0.05
CONFLICT_RATIO = 0.5
# A line is clean if at most this share of its energy is in conflict with another.
CLEAN_CONFLICT_SHARE = 0.15


@dataclass(frozen=True)
class SeparatedLines:
    """The audio of each line (samples by channels, in the order of the lines), the remainder and each one's
    conflict."""

    lines: list[np.ndarray]
    residual: np.ndarray
    conflict_shares: list[float]


def harmonic_comb(frequencies: np.ndarray, pitch: float, sample_rate: int) -> np.ndarray:
    """The harmonic comb of a MIDI pitch over the STFT frequencies."""
    f0 = 440.0 * 2 ** ((pitch - 69) / 12)
    harmonics = np.arange(1, HARMONICS + 1, dtype=np.float64) * f0
    harmonics = harmonics[harmonics < sample_rate / 2][:, None]
    bin_hz = sample_rate / FFT_SIZE
    widths = np.maximum(MIN_WIDTH_BINS * bin_hz, harmonics * (2 ** (WIDTH_SEMITONES / 12) - 1))
    weights = 1 / np.sqrt(np.arange(1, len(harmonics) + 1))[:, None]
    return (weights * np.exp(-0.5 * ((frequencies[None, :] - harmonics) / widths) ** 2)).sum(axis=0)


def build_line_weights(notes: list[dict], lines: list[int], line_count: int, frame_count: int,
                       sample_rate: int) -> np.ndarray:
    """The weight (comb squared) of each line in each bin and frame: (lines, bins, frames)."""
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
    """Splits `audio` (samples, channels) among the lines (`lines[i]`, from 1 to line_count, is that of `notes[i]`)."""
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
