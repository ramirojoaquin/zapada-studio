"""Drum hits: an onset detector with its intensity over each DrumSep track. Without models.

Each DrumSep track (kick, snare, toms, hi_hat, ride, crash) is a single piece, so it is enough to find where each hit
starts and how strong it is:

1. Candidates per track: spectral flux peaks (librosa), with each one's amplitude peak and the shape of its spectrum
   (energy per band, without the level).
2. Filtering between pieces: the separation leaves in each track a lower echo of the other pieces. A candidate that
   falls together with a much stronger hit of another track is that echo if it is also weak for its own track, or if
   its spectrum resembles the other track's own hits more than those of its own. The hi-hat that sounds together with
   the kick has a hi-hat spectrum and stays.
3. Level gate: what remains far below the strong hits of its track, or below the absolute floor, is noise, and a track
   without strong hits does not have the piece. The tracks of percussion split by DrumSep also have a floor relative
   to the whole drums track (`parent_floor`): a track that is mostly the echo of the others is measured against the
   loud hits of the drums, not against its own.

Intensity comes from the amplitude peak relative to the strong hits of the same track. The toms are split between low,
mid and high by each hit's dominant frequency. The notes are General MIDI percussion (channel 10), those of
`instruments/data/percussion_pieces.toml`.
"""
from __future__ import annotations

import itertools
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import librosa
import numpy as np
import soundfile

from zapada.instruments import percussion

# DrumSep tracks and their lane in the pieces table (the track is called hi_hat; the lane, hihat).
LANE_BY_STEM = {"kick": "kick", "snare": "snare", "toms": "toms", "hi_hat": "hihat", "ride": "ride", "crash": "crash"}
HOP_LENGTH = 256
# Spectral flux peak picking (seconds): local maximum within ±30 ms, local mean in 100 ms before and after, and at least
# 40 ms between two hits of the same piece (32nd notes at 140 quarter notes per minute are 54 ms apart).
PEAK_MAX_SECONDS = 0.03
PEAK_AVERAGE_SECONDS = 0.10
MIN_GAP_SECONDS = 0.04
# Threshold over the normalized flux (1 = the track flux's 99th percentile).
ONSET_DELTA = 0.07
# A hit's peak and spectrum are measured from 10 ms before to 50 ms after the onset.
PEAK_BEFORE_SECONDS = 0.01
PEAK_AFTER_SECONDS = 0.05
# Spectrum shape: energy in 24 logarithmic bands from 40 Hz to 16 kHz, in dB, without the mean (without the level).
PROFILE_BANDS = 24
PROFILE_LOW_HZ = 40.0
PROFILE_HIGH_HZ = 16000.0
PROFILE_FFT = 4096
# Bleed: another track has a hit within ±25 ms and at least 6 dB stronger. It is an echo if it beats it by 15 dB and
# sits 12 dB below the strong hits of its track (by level), or if it beats it by 12 dB, sits 6 dB below and its spectrum
# resembles the other track's more (by timbre). Chosen on the reference drums with bleed from -30 to -18 dB.
BLEED_WINDOW_SECONDS = 0.025
BLEED_MARGIN_DB = 6.0
LEVEL_BLEED_MARGIN_DB = 15.0
LEVEL_BLEED_BELOW_DB = 12.0
SPECTRAL_BLEED_MARGIN_DB = 12.0
SPECTRAL_BLEED_BELOW_DB = 6.0
# A track's own hits (for its typical spectrum): those that do not coincide with a stronger one from another track,
# within 20 dB of the track's strongest (99th percentile). With fewer than 3 such, those within 12 dB.
LOUDEST_PERCENTILE = 99
OWN_HIT_RANGE_DB = 20.0
FALLBACK_OWN_RANGE_DB = 12.0
MIN_OWN_HITS = 3
# Gate: reference hits at the 90th percentile of the peaks; what sits 30 dB below, or with its peak below -60 dBFS, is
# noise. A track whose reference hits do not reach -40 dBFS does not have the piece (in a band work the empty crash left
# 215 echo hits with a reference at -47.7 dBFS; the real ride, -22.4).
REFERENCE_PERCENTILE = 90
GATE_DB = 30.0
FLOOR_DBFS = -60.0
SILENT_REFERENCE_DBFS = -40.0
# Intensity: the reference hit is worth 100 and each dB less subtracts 99/30 (at 30 dB below, 1). What is above reaches
# 127.
REFERENCE_VELOCITY = 100
VELOCITY_PER_DB = (REFERENCE_VELOCITY - 1) / GATE_DB
MAX_VELOCITY = 127
# Duration of a percussion note: until the track's next hit, at most 0.1 s.
HIT_SECONDS = 0.1
# Toms: the fundamental is searched between 50 and 500 Hz in the first 80 ms; each tom needs at least 2 hits. Two
# pitches within 0.15 octaves (almost 2 semitones) are the same drum (the reference measurement uses it).
TOM_LOW_HZ = 50.0
TOM_HIGH_HZ = 500.0
TOM_ANALYSIS_SECONDS = 0.08
TOM_GAP_OCTAVES = 0.15
TOM_MIN_GROUP_HITS = 2
MAX_TOMS = 3
# Toms: each hit's fundamental is the lowest spectrum peak within 10 dB of the strongest (a partial above often sounds
# louder than the fundamental, and the kick's echo sits more than 10 dB down). The toms are the peaks of the histogram
# of fundamentals (1/24 octave bins smoothed with a 1-bin bell); a peak with less than 15 % of the hits is an echo of
# another piece or a pitch error. Chosen on the reference (scripts/measure-drum-hits.py).
TOM_FUNDAMENTAL_DB = 10.0
TOM_FFT = 8192
TOM_HISTOGRAM_BIN_OCTAVES = 1 / 24
TOM_HISTOGRAM_SMOOTH_BINS = 1.0
TOM_MIN_GROUP_SHARE = 0.15
# Open or closed hi-hat: the band from 5 kHz, in 5 ms frames; the peak of the first 20 ms is compared with the level 150
# ms later (or 15 ms before the next hit, brought to 150 ms). On the reference (scripts/measure-drum-hits.py, 4 banks)
# the open one drops from 3.6 to 8.9 dB and the closed one 14.5 dB or more; the cut is at 10 dB, close to the open one,
# because in a real track the ride and crash echo lengthens what sounds after a closed one.
HAT_FFT = 1024
HAT_HOP = 220
HAT_BAND_LOW_HZ = 5000.0
HAT_PEAK_SECONDS = 0.02
HAT_SUSTAIN_SECONDS = 0.15
HAT_BEFORE_NEXT_SECONDS = 0.015
HAT_OPEN_MAX_DROP_DB = 10.0
HAT_CLOSED_NOTE = 42
HAT_OPEN_NOTE = 46
SILENCE_DBFS = -120.0
# Attack: the flux peak of a hit lags its start (the 2048-point frames reach the rise late): measured on synthetic
# Latin percussion split by DrumSep, 12 ms late on average. The start is where the level, in 1 ms frames smoothed over
# 3, rises most, from 30 ms before the flux peak to 5 ms after it (3 ms late on average, 11 ms mean error).
ATTACK_FRAME_SECONDS = 0.001
ATTACK_BEFORE_SECONDS = 0.03
ATTACK_AFTER_SECONDS = 0.005
ATTACK_SMOOTH_FRAMES = 3
# The rise of a hit is measured over this long after its start and before it.
ATTACK_RISE_SECONDS = 0.03


@dataclass(frozen=True)
class DrumHit:
    """A hit: onset in seconds, GM note and peak in dBFS."""

    start: float
    gm_note: int
    peak_dbfs: float


@dataclass
class Candidates:
    """Hit candidates of a track: onsets (s), peaks (dBFS) and spectrum shape (one row per candidate)."""

    onsets: np.ndarray
    levels: np.ndarray
    profiles: np.ndarray

    def subset(self, mask: np.ndarray) -> Candidates:
        return Candidates(self.onsets[mask], self.levels[mask], self.profiles[mask])


def read_mono(path: Path) -> tuple[np.ndarray, int]:
    samples, sample_rate = soundfile.read(str(path), dtype="float32", always_2d=True)
    return samples.mean(axis=1), sample_rate


def detect_onsets(samples: np.ndarray, sample_rate: int) -> np.ndarray:
    """Hit onsets in seconds: spectral flux peaks, normalized by its 99th percentile."""
    envelope = librosa.onset.onset_strength(y=samples, sr=sample_rate, hop_length=HOP_LENGTH)
    scale = float(np.percentile(envelope, 99)) if envelope.size else 0.0
    if scale <= 0:
        return np.zeros(0)
    frames_per_second = sample_rate / HOP_LENGTH
    peak_frames = max(1, round(PEAK_MAX_SECONDS * frames_per_second))
    average_frames = max(1, round(PEAK_AVERAGE_SECONDS * frames_per_second))
    frames = librosa.util.peak_pick(envelope / scale, pre_max=peak_frames, post_max=peak_frames,
                                    pre_avg=average_frames, post_avg=average_frames, delta=ONSET_DELTA,
                                    wait=max(1, round(MIN_GAP_SECONDS * frames_per_second)))
    return librosa.frames_to_time(frames, sr=sample_rate, hop_length=HOP_LENGTH)


def hit_window(samples: np.ndarray, sample_rate: int, onset: float, next_onset: float | None = None) -> np.ndarray:
    """A hit's samples; it ends before the track's next hit so as not to measure its peak."""
    first = max(0, int((onset - PEAK_BEFORE_SECONDS) * sample_rate))
    end = onset + PEAK_AFTER_SECONDS
    if next_onset is not None:
        end = max(onset, min(end, next_onset - PEAK_BEFORE_SECONDS))
    return samples[first:min(len(samples), int(end * sample_rate))]


def band_edges(sample_rate: int) -> np.ndarray:
    """Edges of the profile bands, in bins of an FFT of PROFILE_FFT points."""
    high = min(PROFILE_HIGH_HZ, sample_rate / 2)
    edges_hz = np.geomspace(PROFILE_LOW_HZ, high, PROFILE_BANDS + 1)
    return np.round(edges_hz * PROFILE_FFT / sample_rate).astype(int)


def spectral_profile(window: np.ndarray, edges: np.ndarray) -> np.ndarray:
    """Energy per band in dB without the mean: it says which piece sounds, not how loud."""
    if window.size == 0:
        return np.zeros(PROFILE_BANDS)
    power = np.abs(np.fft.rfft(window * np.hanning(window.size), n=PROFILE_FFT)) ** 2
    bands = np.array([power[low:max(high, low + 1)].sum() for low, high in itertools.pairwise(edges)])
    decibels = 10 * np.log10(bands + 1e-12)
    return decibels - decibels.mean()


def find_candidates(samples: np.ndarray, sample_rate: int) -> Candidates:
    """Hit onsets of a track with their peak in dBFS and their spectral profile, without filtering anything."""
    onsets = detect_onsets(samples, sample_rate)
    edges = band_edges(sample_rate)
    levels, profiles = [], []
    for index, onset in enumerate(onsets):
        window = hit_window(samples, sample_rate, onset, onsets[index + 1] if index + 1 < len(onsets) else None)
        peak = float(np.max(np.abs(window))) if window.size else 0.0
        levels.append(20 * np.log10(peak) if peak > 0 else SILENCE_DBFS)
        profiles.append(spectral_profile(window, edges))
    return Candidates(np.asarray(onsets, dtype=float), np.array(levels, dtype=float),
                      np.array(profiles, dtype=float).reshape(len(onsets), PROFILE_BANDS))


def louder_neighbors(candidates: dict[str, Candidates], stem: str) -> list[tuple[str | None, float]]:
    """Per candidate of `stem`, the other track with the strongest hit within ±BLEED_WINDOW_SECONDS and by how many dB
    it beats it; if none beats it by BLEED_MARGIN_DB or more, (None, 0)."""
    own = candidates[stem]
    neighbors: list[tuple[str | None, float]] = []
    for onset, level in zip(own.onsets, own.levels, strict=True):
        best_stem, best_margin = None, 0.0
        for other, found in candidates.items():
            if other == stem or found.onsets.size == 0:
                continue
            near = np.abs(found.onsets - onset) <= BLEED_WINDOW_SECONDS
            if near.any() and found.levels[near].max() - level > best_margin:
                best_stem, best_margin = other, float(found.levels[near].max() - level)
        neighbors.append((best_stem, best_margin) if best_margin >= BLEED_MARGIN_DB else (None, 0.0))
    return neighbors


def own_template(found: Candidates, neighbors: list[tuple[str | None, float]]) -> np.ndarray | None:
    """Typical spectrum of a track's own hits (median of their profiles), or None if it has no hits."""
    if found.onsets.size == 0:
        return None
    loudest = float(np.percentile(found.levels, LOUDEST_PERCENTILE))
    is_alone = np.array([neighbor is None for neighbor, _ in neighbors])
    own = is_alone & (found.levels >= loudest - OWN_HIT_RANGE_DB)
    if own.sum() < MIN_OWN_HITS:
        own = found.levels >= loudest - FALLBACK_OWN_RANGE_DB
    return np.median(found.profiles[own], axis=0)


def profile_distance(profile: np.ndarray, template: np.ndarray) -> float:
    return float(np.sqrt(np.mean((profile - template) ** 2)))


def suppress_bleed(candidates: dict[str, Candidates]) -> dict[str, Candidates]:
    """Removes from each track the candidates that are an echo of another piece. A candidate that falls together with a
    stronger hit of another track is an echo if it beats it by LEVEL_BLEED_MARGIN_DB and sits LEVEL_BLEED_BELOW_DB below
    the strong hits of its track, or if it beats it by SPECTRAL_BLEED_MARGIN_DB, sits SPECTRAL_BLEED_BELOW_DB below
    and its spectrum is closer to the other track's typical one than to its own."""
    neighbors = {stem: louder_neighbors(candidates, stem) for stem in candidates}
    templates = {stem: own_template(found, neighbors[stem]) for stem, found in candidates.items()}
    kept = {}
    for stem, found in candidates.items():
        is_bleed = np.zeros(found.onsets.size, dtype=bool)
        loudest = float(np.percentile(found.levels, LOUDEST_PERCENTILE)) if found.levels.size else 0.0
        for index, (neighbor, margin) in enumerate(neighbors[stem]):
            if neighbor is None:
                continue
            below = loudest - found.levels[index]
            if margin >= LEVEL_BLEED_MARGIN_DB and below >= LEVEL_BLEED_BELOW_DB:
                is_bleed[index] = True
            elif margin >= SPECTRAL_BLEED_MARGIN_DB and below >= SPECTRAL_BLEED_BELOW_DB:
                profile = found.profiles[index]
                is_bleed[index] = (profile_distance(profile, templates[neighbor])
                                   < profile_distance(profile, templates[stem]))
        kept[stem] = found.subset(~is_bleed)
    return kept


def gate_hits(found: Candidates, floor_dbfs: float = FLOOR_DBFS) -> tuple[Candidates, float]:
    """Keeps the hits within GATE_DB of the reference one and above the floor (never below FLOOR_DBFS); returns the
    hits and the reference."""
    if found.onsets.size == 0:
        return found, 0.0
    reference = float(np.percentile(found.levels, REFERENCE_PERCENTILE))
    if reference < SILENT_REFERENCE_DBFS:
        return found.subset(np.zeros(found.onsets.size, dtype=bool)), reference
    floor = max(floor_dbfs, FLOOR_DBFS)
    return found.subset((found.levels >= reference - GATE_DB) & (found.levels >= floor)), reference


def parent_floor(samples: np.ndarray, sample_rate: int) -> float:
    """The floor of the tracks split from this one: GATE_DB below its reference hits (never below FLOOR_DBFS). A hit
    of a child track that quiet against the loud hits of the whole drums is an echo, however loud it is against the
    rest of its own track."""
    levels = find_candidates(samples, sample_rate).levels
    if not levels.size:
        return FLOOR_DBFS
    return max(FLOOR_DBFS, float(np.percentile(levels, REFERENCE_PERCENTILE)) - GATE_DB)


def attack_levels(samples: np.ndarray, sample_rate: int) -> tuple[np.ndarray, float]:
    """The level of a track in dB per ATTACK_FRAME_SECONDS frame, and the frames per second."""
    hop = max(1, round(ATTACK_FRAME_SECONDS * sample_rate))
    count = len(samples) // hop
    power = np.square(samples[:count * hop].reshape(count, hop), dtype=np.float64).mean(axis=1)
    return 10 * np.log10(power + 1e-12), sample_rate / hop


def attack_starts(samples: np.ndarray, sample_rate: int, onsets: np.ndarray) -> np.ndarray:
    """Where each hit (its flux peak in `onsets`, seconds, sorted) starts: the frame of `attack_levels` where the
    level, smoothed over ATTACK_SMOOTH_FRAMES, rises most, from ATTACK_BEFORE_SECONDS before the peak to
    ATTACK_AFTER_SECONDS after it, always after the previous hit's."""
    onsets = np.asarray(onsets, dtype=float)
    level, frames_per_second = attack_levels(samples, sample_rate)
    if len(level) < ATTACK_SMOOTH_FRAMES or not onsets.size:
        return onsets
    level = np.convolve(level, np.ones(ATTACK_SMOOTH_FRAMES) / ATTACK_SMOOTH_FRAMES, mode="same")
    rise = np.diff(level, prepend=level[0])
    starts = onsets.copy()
    earliest = 1
    for index, onset in enumerate(onsets):
        first = max(earliest, int((onset - ATTACK_BEFORE_SECONDS) * frames_per_second))
        last = min(len(level) - 1, int((onset + ATTACK_AFTER_SECONDS) * frames_per_second))
        if last <= first:
            continue
        frame = first + int(np.argmax(rise[first:last + 1]))
        starts[index] = frame / frames_per_second
        # The smoothing spreads a rise over its neighbors: the next hit's rise is looked for past them.
        earliest = frame + ATTACK_SMOOTH_FRAMES
    return starts


def attack_rises(samples: np.ndarray, sample_rate: int, starts: np.ndarray) -> np.ndarray:
    """How many dB each hit (its start, `attack_starts`) rises: the loudest frame of its first ATTACK_RISE_SECONDS
    against the level just before it (the 20th percentile of the ATTACK_RISE_SECONDS before, so a dip does not count
    as the floor)."""
    level, frames_per_second = attack_levels(samples, sample_rate)
    span = max(1, round(ATTACK_RISE_SECONDS * frames_per_second))
    rises = np.zeros(len(starts))
    for index, start in enumerate(starts):
        frame = int(start * frames_per_second)
        before, after = level[max(0, frame - span):frame], level[frame:frame + span]
        if before.size and after.size:
            rises[index] = float(after.max() - np.percentile(before, 20))
    return rises


def velocity_for(level_dbfs: float, reference_dbfs: float) -> int:
    """MIDI intensity of a hit according to its peak relative to the track's reference hit."""
    velocity = REFERENCE_VELOCITY + (level_dbfs - reference_dbfs) * VELOCITY_PER_DB
    return int(min(MAX_VELOCITY, max(1, round(velocity))))


def tom_fundamental(samples: np.ndarray, sample_rate: int, onset: float) -> float:
    """Fundamental of a tom hit in Hz: the lowest peak between TOM_LOW_HZ and TOM_HIGH_HZ within TOM_FUNDAMENTAL_DB of
    the strongest, in the first TOM_ANALYSIS_SECONDS (0 if there is none)."""
    first = max(0, int(onset * sample_rate))
    window = samples[first:first + int(TOM_ANALYSIS_SECONDS * sample_rate)]
    if window.size < 64:
        return 0.0
    size = max(TOM_FFT, window.size)
    spectrum = np.abs(np.fft.rfft(window * np.hanning(window.size), n=size))
    frequencies = np.fft.rfftfreq(size, 1 / sample_rate)
    band = np.flatnonzero((frequencies >= TOM_LOW_HZ) & (frequencies <= TOM_HIGH_HZ))
    magnitudes = spectrum[band]
    if magnitudes.max() <= 0:
        return 0.0
    is_peak = np.r_[False, (magnitudes[1:-1] >= magnitudes[:-2]) & (magnitudes[1:-1] >= magnitudes[2:]), False]
    is_peak[np.argmax(magnitudes)] = True
    strong = np.flatnonzero(is_peak & (magnitudes >= magnitudes.max() * 10 ** (-TOM_FUNDAMENTAL_DB / 20)))
    return float(frequencies[band[strong[0]]])


def high_band_envelope(samples: np.ndarray, sample_rate: int) -> tuple[np.ndarray, float]:
    """Level in dB per frame of the hi-hat's high band (from HAT_BAND_LOW_HZ) and frames per second."""
    spectrum = np.abs(librosa.stft(samples, n_fft=HAT_FFT, hop_length=HAT_HOP, center=True)) ** 2
    frequencies = librosa.fft_frequencies(sr=sample_rate, n_fft=HAT_FFT)
    energy = spectrum[frequencies >= HAT_BAND_LOW_HZ].sum(axis=0)
    return 10 * np.log10(energy + 1e-12), sample_rate / HAT_HOP


def hat_sustain_db(envelope: np.ndarray, frames_per_second: float, onset: float, next_onset: float | None) -> float:
    """How many dB a hi-hat hit's high band drops from its peak (first HAT_PEAK_SECONDS) until HAT_SUSTAIN_SECONDS
    later, or until shortly before the next hit if it arrives earlier. The closed one dies out quickly (drops a lot);
    the open one keeps sounding (drops little)."""
    first = round(onset * frames_per_second)
    peak_end = first + max(1, round(HAT_PEAK_SECONDS * frames_per_second))
    if first >= len(envelope):
        return 0.0
    peak = float(envelope[first:peak_end].max())
    measured = onset + HAT_SUSTAIN_SECONDS
    if next_onset is not None:
        measured = min(measured, next_onset - HAT_BEFORE_NEXT_SECONDS)
    elapsed = max(measured - onset, HAT_PEAK_SECONDS)
    frame = min(len(envelope) - 1, round((onset + elapsed) * frames_per_second))
    drop = peak - float(envelope[max(peak_end, frame - 1):frame + 2].mean()) if frame >= peak_end else 0.0
    # A hit measured early (the next one arrives soon) drops less: the drop is brought to HAT_SUSTAIN_SECONDS.
    return drop * HAT_SUSTAIN_SECONDS / elapsed


def is_open_hat(sustain_drop_db: float) -> bool:
    return sustain_drop_db < HAT_OPEN_MAX_DROP_DB


def group_toms(frequencies: list[float]) -> list[int]:
    """Tom index of each hit (0 the lowest). The toms are the peaks of the histogram of fundamentals (in octaves,
    smoothed): up to MAX_TOMS peaks, each with at least TOM_MIN_GROUP_SHARE of the hits around it (and
    TOM_MIN_GROUP_HITS); each hit goes to the nearest peak. A small peak is an echo of another piece or a pitch error,
    and its hits go to the nearest tom."""
    if not frequencies:
        return []
    octaves = np.log2(np.maximum(np.array(frequencies), 1.0))
    low = octaves.min() - 4 * TOM_HISTOGRAM_BIN_OCTAVES
    counts = np.bincount(((octaves - low) / TOM_HISTOGRAM_BIN_OCTAVES).astype(int),
                         minlength=int((octaves.max() - low) / TOM_HISTOGRAM_BIN_OCTAVES) + 5).astype(float)
    offsets = np.arange(-3, 4)
    kernel = np.exp(-0.5 * (offsets / TOM_HISTOGRAM_SMOOTH_BINS) ** 2)
    density = np.convolve(counts, kernel / kernel.sum(), mode="same")
    is_peak = (density >= np.r_[0.0, density[:-1]]) & (density > np.r_[density[1:], 0.0])
    centers = low + (np.flatnonzero(is_peak) + 0.5) * TOM_HISTOGRAM_BIN_OCTAVES
    minimum = max(TOM_MIN_GROUP_HITS, TOM_MIN_GROUP_SHARE * len(octaves))
    kept = list(centers)
    while len(kept) > 1:
        nearest = np.argmin(np.abs(octaves[:, None] - np.array(kept)[None, :]), axis=1)
        sizes = np.bincount(nearest, minlength=len(kept))
        if sizes.min() >= minimum and len(kept) <= MAX_TOMS:
            break
        kept.pop(int(np.argmin(sizes)))
    nearest = np.argmin(np.abs(octaves[:, None] - np.array(sorted(kept))[None, :]), axis=1)
    return nearest.tolist()


def tom_notes(group_count: int) -> list[int]:
    """GM notes of the toms from low to high according to how many were found (the pieces of the table's toms lane)."""
    notes = sorted(piece.gm_note for piece in percussion.load_pieces() if piece.lane == "toms")
    if group_count >= len(notes):
        return notes
    if group_count == 1:
        return [notes[len(notes) // 2]]
    return [notes[0], notes[-1]]


def name_hits(samples: np.ndarray, sample_rate: int, stem: str, found: Candidates) -> list[DrumHit]:
    """GM note of each hit of a track; the toms, by their fundamental, and the hi-hat, open or closed."""
    lane = LANE_BY_STEM[stem]
    if lane == "toms":
        groups = group_toms([tom_fundamental(samples, sample_rate, onset) for onset in found.onsets])
        notes = tom_notes(max(groups, default=0) + 1)
        gm_notes = [notes[group] for group in groups]
    elif lane == "hihat":
        envelope, frames_per_second = high_band_envelope(samples, sample_rate)
        following = [*found.onsets[1:], None]
        gm_notes = [HAT_OPEN_NOTE if is_open_hat(hat_sustain_db(envelope, frames_per_second, onset, next_onset))
                    else HAT_CLOSED_NOTE for onset, next_onset in zip(found.onsets, following, strict=False)]
    else:
        gm_notes = [percussion.default_piece_for_lane(lane).gm_note] * found.onsets.size
    return [DrumHit(round(float(onset), 4), note, float(level))
            for onset, note, level in zip(found.onsets, gm_notes, found.levels, strict=True)]


def detect_track_hits(stems: dict[str, tuple[np.ndarray, int]],
                      on_stem_read: Callable[[int, int], None] | None = None,
                      floor_dbfs: float = FLOOR_DBFS) -> dict[str, tuple[Candidates, float]]:
    """The hits of each DrumSep track (name to mono samples and frequency), without the echo of the other tracks and
    above `floor_dbfs`, not named yet: per track its hits and its reference level in dBFS (for the intensity).
    `on_stem_read(done, total)` reports each analyzed track (what takes longest)."""
    candidates = {}
    for stem, (samples, sample_rate) in stems.items():
        candidates[stem] = find_candidates(samples, sample_rate)
        if on_stem_read is not None:
            on_stem_read(len(candidates), len(stems))
    return {stem: gate_hits(found, floor_dbfs) for stem, found in suppress_bleed(candidates).items()}


def detect_kit_hits(stems: dict[str, tuple[np.ndarray, int]],
                    on_stem_read: Callable[[int, int], None] | None = None) -> dict[str, tuple[list[DrumHit], float]]:
    """Hits of each piece of a drum kit (`detect_track_hits`), named by the piece: per track its hits and its reference
    level in dBFS."""
    unknown = sorted(set(stems) - set(LANE_BY_STEM))
    if unknown:
        raise ValueError(f"unknown drum tracks: {unknown}")
    return {stem: (name_hits(*stems[stem], stem, gated), reference)
            for stem, (gated, reference) in detect_track_hits(stems, on_stem_read).items()}


def hits_to_notes(hits: list[DrumHit], reference_dbfs: float) -> list[dict]:
    """notes.json notes for a track's hits: each lasts until the next hit, at most HIT_SECONDS."""
    ordered = sorted(hits, key=lambda hit: hit.start)
    notes = []
    for index, hit in enumerate(ordered):
        following = ordered[index + 1].start if index + 1 < len(ordered) else hit.start + HIT_SECONDS
        notes.append({"pitch": hit.gm_note, "start": hit.start,
                      "end": round(min(hit.start + HIT_SECONDS, following), 4),
                      "velocity": velocity_for(hit.peak_dbfs, reference_dbfs), "hand": None})
    return notes
