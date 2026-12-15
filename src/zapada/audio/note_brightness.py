"""Brightness of the notes of a track: where the energy of the harmonics of each note sits, the timbre measure the
saxophone suggestion adds to the register (zapada.instruments.woodwind, docs/instruments.md).

The brightness of a note is its harmonic centroid: the mean harmonic number (1 is the fundamental) weighted by the power
of the first HARMONIC_COUNT harmonics, read at the transcribed pitch. A saxophone sounds rich low in its range and close
to a sine at the top, so the same pitch reads darker on a smaller saxophone than on a bigger one.

Only a few regions of the file are read (the longest notes, NOTE_WINDOW_SECONDS from their middle), so measuring a
whole track costs a few milliseconds. Without Qt.
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import soundfile

logger = logging.getLogger(__name__)

HARMONIC_COUNT = 12
# Width of each harmonic band, a fraction of its frequency: wide enough for vibrato and an off-pitch transcription.
HARMONIC_TOLERANCE = 0.03
FRAME_SIZE = 4096
HOP_SIZE = 2048
NOTE_WINDOW_SECONDS = 0.4  # read from the middle of each note, away from the attack and the release
MIN_NOTE_SECONDS = 0.15  # shorter notes have too few frames for a stable spectrum
MAX_MEASURED_NOTES = 32  # the longest notes are enough to know the timbre of a track
SILENCE_POWER = 1e-10


def harmonic_centroid(samples: np.ndarray, sample_rate: int, midi: int) -> float:
    """The harmonic centroid of a mono region holding one note of pitch `midi` (NaN if the region is shorter than a
    frame or silent at its harmonics)."""
    samples = np.asarray(samples, dtype=np.float64)
    if len(samples) < FRAME_SIZE:
        return float("nan")
    window = np.hanning(FRAME_SIZE)
    frames = np.lib.stride_tricks.sliding_window_view(samples, FRAME_SIZE)[::HOP_SIZE]
    power = (np.abs(np.fft.rfft(frames * window, axis=1)) ** 2).mean(axis=0)
    frequencies = np.fft.rfftfreq(FRAME_SIZE, 1.0 / sample_rate)
    fundamental = 440.0 * 2.0 ** ((midi - 69) / 12.0)
    harmonic_powers = np.zeros(HARMONIC_COUNT)
    for number in range(1, HARMONIC_COUNT + 1):
        center = number * fundamental
        if center * (1 + HARMONIC_TOLERANCE) >= sample_rate / 2:
            break
        band = (frequencies > center * (1 - HARMONIC_TOLERANCE)) & (frequencies < center * (1 + HARMONIC_TOLERANCE))
        if band.any():
            harmonic_powers[number - 1] = power[band].max()
    total = harmonic_powers.sum()
    if total <= SILENCE_POWER:
        return float("nan")
    return float((harmonic_powers * np.arange(1, HARMONIC_COUNT + 1)).sum() / total)


def measure_note_brightness(audio_file: Path, starts: np.ndarray, ends: np.ndarray,
                            pitches: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The pitches and harmonic centroids of the longest notes (at most MAX_MEASURED_NOTES of at least
    MIN_NOTE_SECONDS) read from the track `audio_file`; notes that could not be measured are left out. Raises OSError
    or soundfile.LibsndfileError if the file cannot be read."""
    starts = np.asarray(starts, dtype=np.float64)
    ends = np.asarray(ends, dtype=np.float64)
    pitches = np.asarray(pitches, dtype=np.int32)
    durations = ends - starts
    candidates = np.flatnonzero(durations >= MIN_NOTE_SECONDS)
    chosen = candidates[np.argsort(-durations[candidates], kind="stable")[:MAX_MEASURED_NOTES]]
    measured_pitches = []
    centroids = []
    with soundfile.SoundFile(audio_file) as track:
        sample_rate = track.samplerate
        for note in sorted(chosen.tolist(), key=lambda note: starts[note]):
            middle = (starts[note] + ends[note]) / 2
            length = min(durations[note], NOTE_WINDOW_SECONDS)
            first = max(0, int((middle - length / 2) * sample_rate))
            track.seek(min(first, track.frames))
            region = track.read(int(length * sample_rate), dtype="float32", always_2d=True).mean(axis=1)
            centroid = harmonic_centroid(region, sample_rate, int(pitches[note]))
            if np.isfinite(centroid):
                measured_pitches.append(int(pitches[note]))
                centroids.append(centroid)
    return np.asarray(measured_pitches, dtype=np.int32), np.asarray(centroids, dtype=np.float64)


def read_note_brightness(audio_file: Path | None, starts: np.ndarray, ends: np.ndarray,
                         pitches: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    """measure_note_brightness for the track of a part, or None if it has no audio file or it cannot be read (logged:
    the suggestion then goes by register only)."""
    if audio_file is None or not audio_file.is_file():
        return None
    try:
        measured = measure_note_brightness(audio_file, starts, ends, pitches)
    except (OSError, soundfile.LibsndfileError) as error:
        logger.warning("Could not read the timbre of %s, the suggestion goes by register: %s", audio_file, error)
        return None
    return measured if len(measured[0]) else None
