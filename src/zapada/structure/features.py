"""Per-bar audio features for the structure: chroma and timbre (MFCC) and the bar grid.

The bars come from the score's tempo map (`score/<source>.tempo.json`, built by Beat This!) if the work has one;
otherwise from the app's own beat tracking with bars of 4 beats and, without a reliable beat, from fixed bars of
`FALLBACK_BAR_SECONDS`.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from pathlib import Path

import librosa
import numpy as np

SAMPLE_RATE = 11025
HOP_LENGTH = 512
MFCC_COUNT = 13
BEATS_PER_BAR = 4
MIN_BEATS = 16
FALLBACK_BAR_SECONDS = 2.0
# Weight of the timbre against the chroma in each bar's feature (the chroma is the harmony; the timbre separates, for
# example, a verse with voice and guitar from a chorus with the whole band).
TIMBRE_WEIGHT = 0.6
# A beat track is reliable if its interval varies less than this (deviation over mean) and it starts and ends close to
# the extremes.
MAX_INTERVAL_VARIATION = 0.12
MAX_EDGE_GAP_SECONDS = 6.0


@dataclass(frozen=True)
class BarFeatures:
    """Bars (start times, with the end of the song as the last) and a normalized feature per bar."""

    bar_times: np.ndarray
    features: np.ndarray
    energy: np.ndarray
    is_tempo_map: bool

    @property
    def bar_count(self) -> int:
        return len(self.bar_times) - 1


def read_audio(audio_file: Path) -> tuple[np.ndarray, float]:
    """Mono audio at SAMPLE_RATE and its duration in seconds."""
    samples, _ = librosa.load(str(audio_file), sr=SAMPLE_RATE, mono=True)
    return samples, len(samples) / SAMPLE_RATE


def is_beat_grid_reliable(beat_times: np.ndarray, duration: float) -> bool:
    """Whether beat tracking is good enough to build bars: enough beats, spread over the whole song and with an even
    interval (without an audible beat the tracker invents scattered stretches)."""
    if len(beat_times) < MIN_BEATS:
        return False
    intervals = np.diff(beat_times)
    is_regular = float(intervals.std() / intervals.mean()) <= MAX_INTERVAL_VARIATION
    is_covering = beat_times[0] <= MAX_EDGE_GAP_SECONDS and duration - beat_times[-1] <= MAX_EDGE_GAP_SECONDS
    return is_regular and is_covering


def estimate_bar_times(samples: np.ndarray, duration: float) -> np.ndarray:
    """Bar starts from the app's own beat tracking: bars of 4 beats with the offset that sounds strongest; without a
    reliable beat, fixed bars."""
    onset = librosa.onset.onset_strength(y=samples, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
    _, beat_frames = librosa.beat.beat_track(onset_envelope=onset, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
    beat_times = librosa.frames_to_time(beat_frames, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
    if not is_beat_grid_reliable(beat_times, duration):
        return np.arange(0.0, duration, FALLBACK_BAR_SECONDS)
    strengths = onset[np.minimum(beat_frames, len(onset) - 1)]
    phase = int(np.argmax([strengths[offset::BEATS_PER_BAR].sum() for offset in range(BEATS_PER_BAR)]))
    return beat_times[phase::BEATS_PER_BAR]


def close_bar_grid(bar_times: np.ndarray, duration: float) -> np.ndarray:
    """The grid that covers the whole song: it starts at 0 and ends at `duration`, with the bars inside it."""
    inside = bar_times[(bar_times > 0.5) & (bar_times < duration - 0.5)]
    return np.concatenate([[0.0], inside, [duration]])


def compute_bar_features(samples: np.ndarray, duration: float, measure_times: np.ndarray) -> BarFeatures:
    """Chroma and MFCC averaged per bar, normalized; an empty `measure_times` uses the app's own beat tracking."""
    is_tempo_map = len(measure_times) >= 4
    raw_times = measure_times if is_tempo_map else estimate_bar_times(samples, duration)
    bar_times = close_bar_grid(np.asarray(raw_times, dtype=np.float64), duration)
    chroma = librosa.feature.chroma_cqt(y=samples, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
    mfcc = librosa.feature.mfcc(y=samples, sr=SAMPLE_RATE, n_mfcc=MFCC_COUNT, hop_length=HOP_LENGTH)
    rms = librosa.feature.rms(y=samples, hop_length=HOP_LENGTH)[0]
    frame_count = chroma.shape[1]
    frames = np.minimum(librosa.time_to_frames(bar_times, sr=SAMPLE_RATE, hop_length=HOP_LENGTH), frame_count)
    bar_chroma, bar_timbre, bar_energy = [], [], []
    for first, last in itertools.pairwise(frames):
        last = max(last, first + 1)
        bar_chroma.append(chroma[:, first:last].mean(axis=1))
        bar_timbre.append(mfcc[1:, first:last].mean(axis=1))
        bar_energy.append(float(rms[first:last].mean()) if first < len(rms) else 0.0)
    chroma_matrix = normalize_rows(np.array(bar_chroma))
    timbre = np.array(bar_timbre)
    timbre = (timbre - timbre.mean(axis=0)) / (timbre.std(axis=0) + 1e-9)
    features = np.concatenate([chroma_matrix, TIMBRE_WEIGHT * normalize_rows(timbre)], axis=1)
    return BarFeatures(bar_times, normalize_rows(features), np.array(bar_energy), is_tempo_map)


def normalize_rows(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix / np.maximum(norms, 1e-9)
