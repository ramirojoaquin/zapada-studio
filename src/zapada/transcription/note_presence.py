"""Note presence threshold per track: a note only exists where its track really sounds.

The note engines find notes where the separated track does not sound: Basic Pitch normalizes each 2 s window, so in an
almost silent track it reads the noise and the separation artifacts as notes, and the karaoke model leaves in the
choirs a ghost of the lead voice. This is not fixed in the engine but by looking at the track, in 3 tests:

1. Active spans, with a threshold that follows the track (some passages are louder than others). Per frame, the
   threshold is the greater of the absolute floor (FLOOR_DBFS), the local noise floor plus FLOOR_MARGIN_DB and the local
   peak envelope minus PEAK_RANGE_DB. The local floor is the FLOOR_PERCENTILE percentile of the level in
   FLOOR_WINDOW_SECONDS; in a track that plays non-stop that percentile is already music, so the floor term does not
   exceed the envelope minus FLOOR_CAP_DB, and what tells noise from music is the note's tests (3). With hysteresis:
   the span opens at the threshold and closes HYSTERESIS_DB lower. Also the track cannot sit MIX_RANGE_DB or more below
   the mix (it is not heard there). Gaps of up to GAP_SECONDS are closed and spans shorter than the minimum of their
   family (MIN_SPAN_SECONDS) are discarded. A note has to overlap the spans by MIN_OVERLAP_SECONDS (or half its
   length).
2. Bleed (BLEED_SOURCES, with BLEED_BELOW_DB, and the curated units of Others against their mother track, with
   MOTHER_BLEED_BELOW_DB): if in the note's harmonic bands (the fundamental and its harmonics) the other track has that
   many dB or more of energy, the note is an echo of that track.
3. Noise and artifacts, per note, in its harmonic bands: the signal-to-noise ratio against the neighboring bins
   (MIN_HARMONIC_SNR_DB), the spectral flatness (artifacts are wideband: MAX_FLATNESS_DB) and the pitch stability (the
   share of the note's frames where its pitch stands out, MIN_STABLE_SHARE). The engine's confidence does not enter
   these tests: measured, it does not separate (Basic Pitch's notes in silence have more confidence than the real
   ones).
4. The engine's own thresholds (zapada.transcription.engine_levels): a note only the engine's permissive pass gives
   carries the level from which it is seen, so a higher sensitivity really asks the engine for more notes.

Score: each note is scored instead of discarded, so the person can move the threshold later without transcribing again
(zapada.transcription.note_choices). A test's score is the highest strictness level the note still passes, from
note_choices.MIN_LEVEL (much more permissive) to note_choices.MAX_LEVEL (much stricter); level 0 is exactly the cut
above. Each level shifts its test's numbers one step: the spans threshold and the range against the mix
ACTIVE_DB_PER_LEVEL, bleed BLEED_DB_PER_LEVEL, signal-to-noise SNR_DB_PER_LEVEL, flatness FLATNESS_DB_PER_LEVEL and
stability STABLE_SHARE_PER_LEVEL; the engine's score comes with the note. A note passes at a level if its 4 scores
(spans, bleed, noise and engine) reach that level.

All the numbers are here and come from the measurement in docs/app.md ("Presence threshold"), done on 2 works.
Without Qt or models: it runs in the root environment, inside the transcribe-track stage.
"""
from __future__ import annotations

import functools
import itertools
import threading
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

import librosa
import numpy as np

from zapada.transcription.engine_levels import event_level
from zapada.transcription.note_choices import DISCARDED_LEVEL, MAX_LEVEL, MIN_LEVEL, PresenceScores

T = TypeVar("T")

# Analysis: mono at 22.05 kHz, frames of 512 samples (23 ms), spectrum of 4096 (5.4 Hz per bin).
SPECTRUM_RATE = 22050
HOP = 512
FFT_SIZE = 4096
FRAME_SECONDS = HOP / SPECTRUM_RATE
SILENCE_DBFS = -120.0
# 1. Tramos activos.
FLOOR_DBFS = -60.0
FLOOR_WINDOW_SECONDS = 10.0
FLOOR_PERCENTILE = 10
FLOOR_MARGIN_DB = 10.0
FLOOR_CAP_DB = 25.0
PEAK_WINDOW_SECONDS = 8.0
PEAK_RANGE_DB = 35.0
HYSTERESIS_DB = 6.0
MIX_RANGE_DB = 30.0
GAP_SECONDS = 0.25
MIN_OVERLAP_SECONDS = 0.05
# Minimum active span per sheet family: plucked and percussive can last less than blown or sung.
MIN_SPAN_SECONDS = {"voice": 0.12, "bowed": 0.12, "brass": 0.12, "woodwind": 0.12}
DEFAULT_MIN_SPAN_SECONDS = 0.08
# 2. Bleed: the bleeding track and the track the echo comes from (the karaoke model leaves the lead voice in the
# choirs); the curated units of Others are compared with their mother track (it contains them, so they never pass it).
BLEED_SOURCES = {"backing_vocals": "lead_vocals"}
BLEED_BELOW_DB = 15.0
MOTHER_BLEED_BELOW_DB = 20.0
# 3. The note's tests.
HARMONICS = 8
BAND_CENTS = 50.0
NEIGHBOR_SEMITONES = 2.0
MIN_NEIGHBOR_BINS = 3
MIN_HARMONIC_SNR_DB = 3.0
MAX_FLATNESS_DB = -3.0
MIN_STABLE_SHARE = 0.4
# Score: how much each test shifts per strictness level (stricter raises the threshold and narrows the margins).
ACTIVE_DB_PER_LEVEL = 1.5
BLEED_DB_PER_LEVEL = 1.0
SNR_DB_PER_LEVEL = 0.5
FLATNESS_DB_PER_LEVEL = 0.5
STABLE_SHARE_PER_LEVEL = 0.04


@dataclass(frozen=True)
class TrackAudio:
    """RMS level in dBFS per frame and power spectrum (bins by frames) of a track, from second 0."""

    levels: np.ndarray
    power: np.ndarray

    def frame(self, seconds: float) -> int:
        return int(seconds / FRAME_SECONDS)

    def frames_of(self, start: float, end: float) -> slice:
        first = min(max(0, self.frame(start)), len(self.levels))
        return slice(first, min(len(self.levels), max(first + 1, self.frame(end) + 1)))


@dataclass(frozen=True)
class NoteSpectrum:
    """What a note's harmonic bands say: their ratio to the neighboring bins, the spectrum flatness, the share of frames
    where its pitch stands out and the energy of those bands (to compare with another track)."""

    snr_db: float
    flatness_db: float
    stable_share: float
    band_power: float


def levels_from_samples(mono: np.ndarray) -> np.ndarray:
    """RMS in dBFS per frame of HOP samples; the last incomplete frame does not count."""
    count = len(mono) // HOP
    frames = mono[:count * HOP].astype(np.float64).reshape(count, HOP)
    power = np.square(frames, out=frames).mean(axis=1)
    return (10 * np.log10(np.maximum(power, 10 ** (SILENCE_DBFS / 10)))).astype(np.float32)


def analyze_samples(mono: np.ndarray) -> TrackAudio:
    """Level and spectrum of some mono samples at SPECTRUM_RATE, on the same frame grid."""
    levels = levels_from_samples(mono)
    spectrum = librosa.stft(mono.astype(np.float32), n_fft=FFT_SIZE, hop_length=HOP, center=True)
    magnitude = np.abs(spectrum[:, :len(levels)])
    return TrackAudio(levels, np.square(magnitude, out=magnitude))


def read_mono(path: Path) -> np.ndarray:
    samples, _ = librosa.load(str(path), sr=SPECTRUM_RATE, mono=True, res_type="soxr_hq")
    return samples


def read_track_audio(path: Path) -> TrackAudio:
    return analyze_samples(read_mono(path))


def read_levels(path: Path) -> np.ndarray:
    """Only the level (the mix), without spectrum."""
    return levels_from_samples(read_mono(path))


class SharedReads:
    """What several parts of a transcribe-tracks job read from the same file (the mix's level, the track the choirs or
    the curated units bring echo from), read once per process and file version even when the parts ask at the same
    time from their threads (zapada.transcription.tracks_transcription). It keeps what it read until the process ends,
    so only those small or shared reads go through it, never each part's own track."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._reads: dict[tuple[Callable, str, int, int], Future] = {}

    def read(self, path: Path, reader: Callable[[Path], T]) -> T:
        status = path.stat()
        key = (reader, str(path.resolve()), status.st_mtime_ns, status.st_size)
        with self._lock:
            pending = self._reads.get(key)
            is_reader = pending is None
            if pending is None:
                pending = self._reads[key] = Future()
        if is_reader:
            try:
                pending.set_result(reader(path))
            except Exception as error:
                # Whoever waits for it gets the same error, and the next one tries to read it again.
                with self._lock:
                    del self._reads[key]
                pending.set_exception(error)
        return pending.result()


def frames_for(seconds: float) -> int:
    return max(1, round(seconds / FRAME_SECONDS))


def frame_thresholds(levels: np.ndarray) -> np.ndarray:
    """The opening threshold of each frame (see the module docstring, test 1)."""
    # scipy.ndimage takes about 190 ms to import and the app only needs it when analyzing a track, not at startup.
    from scipy.ndimage import maximum_filter1d, percentile_filter

    floor = percentile_filter(levels, FLOOR_PERCENTILE, size=frames_for(FLOOR_WINDOW_SECONDS), mode="nearest")
    peak = maximum_filter1d(levels, size=frames_for(PEAK_WINDOW_SECONDS), mode="nearest")
    floor_term = np.minimum(floor + FLOOR_MARGIN_DB, peak - FLOOR_CAP_DB)
    return np.maximum(FLOOR_DBFS, np.maximum(floor_term, peak - PEAK_RANGE_DB))


def apply_hysteresis(levels: np.ndarray, opening: np.ndarray) -> np.ndarray:
    """Which frames are open: a span opens at its threshold and closes when the level falls HYSTERESIS_DB below it;
    in between, each frame keeps the state of the one before (closed at the start)."""
    is_above = levels >= opening
    is_below = ~(levels >= opening - HYSTERESIS_DB)
    decided = np.where(is_above | is_below, np.arange(len(levels)), -1)
    last_decided = np.maximum.accumulate(decided) if len(levels) else decided
    return (last_decided >= 0) & is_above[np.maximum(last_decided, 0)]


def find_active_frames(levels: np.ndarray, mix_levels: np.ndarray | None = None,
                       min_span_seconds: float = DEFAULT_MIN_SPAN_SECONDS, offset_db: float = 0.0,
                       thresholds: np.ndarray | None = None) -> np.ndarray:
    """Which frames sound: local threshold with hysteresis, the mix, short gaps closed and short spans out. `offset_db`
    raises the threshold and narrows the range against the mix (the score per level; 0 is the usual cut).
    `thresholds` are those of `frame_thresholds(levels)`, when they are already computed."""
    opening = (frame_thresholds(levels) if thresholds is None else thresholds) + offset_db
    active = apply_hysteresis(levels, opening)
    if mix_levels is not None:
        mix = np.full(len(levels), SILENCE_DBFS, dtype=np.float32)
        shared = min(len(levels), len(mix_levels))
        mix[:shared] = mix_levels[:shared]
        active &= levels > mix - (MIX_RANGE_DB - offset_db)
    active = close_gaps(active, frames_for(GAP_SECONDS))
    return drop_short_spans(active, frames_for(min_span_seconds))


def frame_spans(mask: np.ndarray) -> list[tuple[int, int]]:
    """The spans of frames that are True, as (first, one after the last)."""
    edges = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    return list(zip(np.flatnonzero(edges == 1).tolist(), np.flatnonzero(edges == -1).tolist(), strict=False))


def close_gaps(mask: np.ndarray, max_gap_frames: int) -> np.ndarray:
    """Fills the gaps of up to max_gap_frames frames between two active spans."""
    result = mask.copy()
    spans = frame_spans(mask)
    for (_, previous_end), (next_start, _) in itertools.pairwise(spans):
        if next_start - previous_end <= max_gap_frames:
            result[previous_end:next_start] = True
    return result


def drop_short_spans(mask: np.ndarray, min_frames: int) -> np.ndarray:
    result = mask.copy()
    for start, end in frame_spans(mask):
        if end - start < min_frames:
            result[start:end] = False
    return result


def active_seconds_over(active: np.ndarray, start: float, end: float) -> float:
    """Seconds of [start, end) that fall in active frames."""
    first = max(0, int(start / FRAME_SECONDS))
    last = min(len(active), int(np.ceil(end / FRAME_SECONDS)))
    indices = np.flatnonzero(active[first:last]) + first
    if len(indices) == 0:
        return 0.0
    overlaps = np.maximum(0.0, np.minimum(end, (indices + 1) * FRAME_SECONDS)
                          - np.maximum(start, indices * FRAME_SECONDS))
    # Added one after the other (cumsum), in the order of the frames: the same sum as adding them in a loop.
    return float(np.cumsum(overlaps)[-1])


def is_note_present(note: dict, active: np.ndarray) -> bool:
    needed = min(MIN_OVERLAP_SECONDS, (note["end"] - note["start"]) / 2)
    return active_seconds_over(active, note["start"], note["end"]) >= needed


def pitch_frequency(pitch: int) -> float:
    return 440.0 * 2 ** ((pitch - 69) / 12)


@functools.cache
def harmonic_bins(pitch: int) -> tuple[tuple[np.ndarray, np.ndarray], ...]:
    """Per harmonic below Nyquist: the bins of its band (BAND_CENTS around) and the neighboring bins (up to
    NEIGHBOR_SEMITONES on each side, without the band), at least MIN_NEIGHBOR_BINS per side."""
    bin_hz = SPECTRUM_RATE / FFT_SIZE
    last_bin = FFT_SIZE // 2
    result = []
    for harmonic in range(1, HARMONICS + 1):
        center = pitch_frequency(pitch) * harmonic / bin_hz
        if center >= last_bin - MIN_NEIGHBOR_BINS:
            break
        half_band = max(1.0, center * (2 ** (BAND_CENTS / 1200) - 1))
        half_neighbors = max(half_band + MIN_NEIGHBOR_BINS, center * (2 ** (NEIGHBOR_SEMITONES / 12) - 1))
        band_low, band_high = int(np.floor(center - half_band)), int(np.ceil(center + half_band))
        low, high = max(0, int(np.floor(center - half_neighbors))), min(last_bin, int(np.ceil(center + half_neighbors)))
        band = np.arange(max(0, band_low), min(last_bin, band_high) + 1)
        neighbors = np.concatenate((np.arange(low, max(low, band_low)), np.arange(min(high, band_high) + 1, high + 1)))
        result.append((band, neighbors))
    return tuple(result)


def band_ratio_db(power: np.ndarray, bins: tuple[tuple[np.ndarray, np.ndarray], ...]) -> np.ndarray:
    """Per frame (columns of `power`): the mean power of the bands against the median of their neighbors, in dB."""
    band = sum(power[band_bins].mean(axis=0) for band_bins, _ in bins)
    neighbors = sum(np.median(power[neighbor_bins], axis=0) for _, neighbor_bins in bins)
    return 10 * np.log10(np.maximum(band, 1e-20) / np.maximum(neighbors, 1e-20))


def note_spectrum(note: dict, track: TrackAudio) -> NoteSpectrum | None:
    """The note's harmonic bands in the track; None if the note falls outside the audio or has no harmonics."""
    frames = track.frames_of(note["start"], note["end"])
    bins = harmonic_bins(note["pitch"])
    power = track.power[:, frames]
    if not bins or power.shape[1] == 0:
        return None
    mean_power = power.mean(axis=1, keepdims=True)
    snr = float(band_ratio_db(mean_power, bins)[0])
    stable = float((band_ratio_db(power, bins) >= MIN_HARMONIC_SNR_DB).mean())
    low, high = bins[0][1].min(), bins[-1][1].max()
    region = np.maximum(mean_power[low:high + 1, 0].astype(np.float64), 1e-20)
    flatness = float(10 * np.log10(np.exp(np.log(region).mean()) / region.mean()))
    band_power = float(sum(mean_power[band_bins, 0].sum() for band_bins, _ in bins))
    return NoteSpectrum(snr, flatness, stable, band_power)


def band_power_of(note: dict, track: TrackAudio) -> float:
    frames = track.frames_of(note["start"], note["end"])
    power = track.power[:, frames]
    if power.shape[1] == 0:
        return 0.0
    mean_power = power.mean(axis=1)
    return float(sum(mean_power[band_bins].sum() for band_bins, _ in harmonic_bins(note["pitch"])))


def level_from_margin(margin: float, step: float) -> int:
    """The highest level that passes a test "value >= cut + level * step", given margin = value - cut. A value that is
    not a number (NaN) fails no comparison, as in the presence threshold's cut: it passes at every level."""
    if np.isnan(margin):
        return MAX_LEVEL
    return int(np.clip(np.floor(margin / step), DISCARDED_LEVEL, MAX_LEVEL))


def bleed_level(note: dict, spectrum: NoteSpectrum | None, source: TrackAudio | None, below_db: float) -> int:
    """The highest level at which the note is not an echo of the other track: it is an echo if in its harmonic bands
    the other track sounds `below_db` (minus BLEED_DB_PER_LEVEL per level) or more above. Without another track or
    without spectrum, it does not apply."""
    if spectrum is None or source is None:
        return MAX_LEVEL
    source_power = band_power_of(note, source)
    if source_power <= 0:
        return MAX_LEVEL
    margin = (10 * np.log10(max(spectrum.band_power, 1e-20) / source_power) + below_db) / BLEED_DB_PER_LEVEL
    # It passes while the margin is positive (at the exact cut it is already an echo): the level is the integer before
    # the margin.
    return int(np.clip(np.ceil(margin) - 1, DISCARDED_LEVEL, MAX_LEVEL))


def noise_level(spectrum: NoteSpectrum | None) -> int:
    """The highest level at which the note has its own pitch: its harmonics stand out, the spectrum is not flat and
    the pitch holds. Without spectrum, none."""
    if spectrum is None:
        return DISCARDED_LEVEL
    return min(level_from_margin(spectrum.snr_db - MIN_HARMONIC_SNR_DB, SNR_DB_PER_LEVEL),
               level_from_margin(MAX_FLATNESS_DB - spectrum.flatness_db, FLATNESS_DB_PER_LEVEL),
               level_from_margin(spectrum.stable_share - MIN_STABLE_SHARE, STABLE_SHARE_PER_LEVEL))


def silent_levels(notes: list[dict], track: TrackAudio, mix_levels: np.ndarray | None, family: str) -> list[int]:
    """Per note, the highest level at which it falls in the active spans. A level's spans contain those of the next
    level, so it walks from 0 upward (if it passes) or downward (if not) to the edge."""
    min_span = MIN_SPAN_SECONDS.get(family, DEFAULT_MIN_SPAN_SECONDS)
    thresholds = frame_thresholds(track.levels)
    masks: dict[int, np.ndarray] = {}

    def is_present(note: dict, level: int) -> bool:
        if level not in masks:
            masks[level] = find_active_frames(track.levels, mix_levels, min_span, level * ACTIVE_DB_PER_LEVEL,
                                              thresholds)
        return is_note_present(note, masks[level])

    result = []
    for note in notes:
        if is_present(note, 0):
            level = 0
            while level < MAX_LEVEL and is_present(note, level + 1):
                level += 1
        else:
            level = -1
            while level >= MIN_LEVEL and not is_present(note, level):
                level -= 1
        result.append(level)
    return result


def score_notes(notes: list[dict], track: TrackAudio, mix_levels: np.ndarray | None = None,
                source: TrackAudio | None = None, bleed_below_db: float = BLEED_BELOW_DB,
                family: str = "") -> list[PresenceScores]:
    """The 4 scores of each note (spans, bleed against `source` at `bleed_below_db`, noise and the engine's level, the
    note's `level`). `family` is the sheet's (track_notes.transcription_family), for the minimum span."""
    silent = silent_levels(notes, track, mix_levels, family)
    scores = []
    for note, silent_score in zip(notes, silent, strict=True):
        spectrum = note_spectrum(note, track)
        scores.append(PresenceScores(silent_score, bleed_level(note, spectrum, source, bleed_below_db),
                                     noise_level(spectrum), event_level(note)))
    return scores
