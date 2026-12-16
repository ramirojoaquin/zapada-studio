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
# Frames of each block of the masks (2049 bins by 128 frames, 1 MB per array): each block's arrays stay in the CPU cache
# and their memory is reused.
BLOCK_FRAMES = 128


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


@dataclass(frozen=True)
class LineCombs:
    """The comb (squared) each note adds to its line, with the frames it covers, in the order of the notes."""

    lines: np.ndarray
    firsts: np.ndarray
    lasts: np.ndarray
    combs: list[np.ndarray]
    line_count: int

    def block_weights(self, block: slice) -> np.ndarray:
        """The weight (comb squared) of each line in each bin of the frames of `block`: (lines, bins, frames). The
        notes are added in their order, so a frame weighs the same in any block that contains it."""
        weights = np.zeros((self.line_count, self.bins, block.stop - block.start), dtype=np.float32)
        for index in self._notes_in(block):
            self._add_note(weights[self.lines[index]], index, block)
        return weights

    def line_block_weights(self, line: int, block: slice) -> np.ndarray:
        """The same for a single line (0 the first): (bins, frames)."""
        weights = np.zeros((self.bins, block.stop - block.start), dtype=np.float32)
        for index in self._notes_in(block, line):
            self._add_note(weights, index, block)
        return weights

    @property
    def bins(self) -> int:
        return FFT_SIZE // 2 + 1

    def _notes_in(self, block: slice, line: int | None = None) -> np.ndarray:
        covers = (self.firsts < block.stop) & (self.lasts > block.start)
        return np.flatnonzero(covers if line is None else covers & (self.lines == line))

    def _add_note(self, weights: np.ndarray, index: int, block: slice) -> None:
        first, last = max(self.firsts[index], block.start), min(self.lasts[index], block.stop)
        weights[:, first - block.start:last - block.start] += self.combs[index][:, None]


def build_line_combs(notes: list[dict], lines: list[int], line_count: int, frame_count: int,
                     sample_rate: int) -> LineCombs:
    """The comb of each note that covers some frame, computed once per pitch."""
    frequencies = np.fft.rfftfreq(FFT_SIZE, 1 / sample_rate)
    by_pitch: dict[int, np.ndarray] = {}
    note_lines, firsts, lasts, combs = [], [], [], []
    for note, line in zip(notes, lines, strict=True):
        first = max(0, int(note["start"] * sample_rate / HOP))
        last = min(frame_count, int(np.ceil(note["end"] * sample_rate / HOP)))
        if last <= first:
            continue
        if note["pitch"] not in by_pitch:
            by_pitch[note["pitch"]] = (harmonic_comb(frequencies, note["pitch"], sample_rate) ** 2).astype(np.float32)
        note_lines.append(line - 1)
        firsts.append(first)
        lasts.append(last)
        combs.append(by_pitch[note["pitch"]])
    return LineCombs(np.array(note_lines, dtype=np.int64), np.array(firsts, dtype=np.int64),
                     np.array(lasts, dtype=np.int64), combs, line_count)


def frame_blocks(frame_count: int) -> list[slice]:
    return [slice(start, min(frame_count, start + BLOCK_FRAMES)) for start in range(0, frame_count, BLOCK_FRAMES)]


def separate_lines(audio: np.ndarray, sample_rate: int, notes: list[dict], lines: list[int],
                   line_count: int) -> SeparatedLines:
    """Splits `audio` (samples, channels) among the lines (`lines[i]`, from 1 to line_count, is that of `notes[i]`).

    The masks are computed by blocks of BLOCK_FRAMES frames, from the notes' combs: no matrix of the whole song is
    allocated per operation (docs/app.md, "Sections: lines", resources)."""
    frame_count = 1 + len(audio) // HOP
    combs = build_line_combs(notes, lines, line_count, frame_count, sample_rate)
    spectrum = librosa.stft(np.ascontiguousarray(audio.T), n_fft=FFT_SIZE, hop_length=HOP)[..., :frame_count]
    blocks = frame_blocks(frame_count)
    floor = np.empty(frame_count, dtype=np.float32)
    total = np.empty(spectrum.shape[1:], dtype=np.float32)
    conflict = np.zeros(line_count)
    energy = np.zeros(line_count)
    for block in blocks:
        weights = combs.block_weights(block)
        floor[block] = RESIDUAL_FLOOR * weights.max(axis=(0, 1)) + 1e-9
        total[:, block] = weights.sum(axis=0) + floor[block]
        power = np.abs(spectrum[..., block]) ** 2
        for line in range(line_count):
            mask = weights[line] / total[:, block]
            line_power = power * mask ** 2
            others = np.delete(weights, line, axis=0).max(axis=0) if line_count > 1 else np.zeros_like(mask)
            energy[line] += line_power.sum(dtype=np.float64)
            conflict[line] += line_power[:, others >= CONFLICT_RATIO * weights[line]].sum(dtype=np.float64)
    outputs = np.zeros((line_count + 1, *audio.shape), dtype=np.float32)
    masked = np.empty(spectrum.shape, dtype=spectrum.dtype)
    for line in range(line_count + 1):
        for block in blocks:
            weights = combs.line_block_weights(line, block) if line < line_count else floor[block]
            np.multiply(spectrum[..., block], weights / total[:, block], out=masked[..., block])
        outputs[line] = librosa.istft(masked, hop_length=HOP, n_fft=FFT_SIZE, length=len(audio)).T
    shares = [round(float(conflict[line] / energy[line]), 3) if energy[line] > 0 else 0.0
              for line in range(line_count)]
    return SeparatedLines(list(outputs[:line_count]), outputs[line_count], shares)


def is_clean_line(conflict_share: float) -> bool:
    return conflict_share <= CLEAN_CONFLICT_SHARE
