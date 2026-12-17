"""Automatic engine choice per track: each engine's notes are scored against the track's own audio, without reference
notes, and the best one is the track's automatic engine (docs/app.md, "Automatic engine choice").

The family table (track_notes.engine_candidates) says which engines run on a track; this module says which of them
wrote the notes that best match what the track sounds like. From the track alone it builds a reference:

- the active frames, with the presence threshold's own rule (zapada.transcription.note_presence: where the track
  sounds, against its level and the mix's);
- the pitch: in a monophonic track, the f0 of pYIN (librosa), an algorithm none of the engines uses, kept where it is
  voiced and salient in a constant-Q spectrum (CQT) of the track; in a polyphonic one, the peaks of that CQT;
- the onsets, from the spectral flux.

Against it, each engine's notes (those seen at the default sensitivity, as the person first sees them) get 5 measures:

- coverage: share of the salient pitch the notes cover with the right pitch (within PITCH_TOLERANCE semitones);
- pitch precision: share of the notes' frames, where the track has a pitch, with the right one;
- onset F1: precision (each note start is justified: an onset in the audio, a rise of energy at its pitch, a change
  of the f0 or a rest before it) and recall (each onset of the audio has a note starting there);
- spectral support: share of the notes whose pitch stands out in the CQT;
- silence: share of the notes' frames where the track does not sound, subtracted.

The score is their weighted sum (WEIGHTS, calibrated on annotated tracks by scripts/calibrate-engine-choice.py) and
the chooser takes the best one; the family's prior (the first engine of its table) wins only when it is within
TIE_MARGIN of the best.

Without Qt or models (librosa and numpy): it runs inside the transcribe-track stage.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass

import librosa
import numpy as np

from zapada.transcription.note_presence import (
    DEFAULT_MIN_SPAN_SECONDS,
    HOP,
    MIN_SPAN_SECONDS,
    SPECTRUM_RATE,
    find_active_frames,
    levels_from_samples,
)


@dataclass(frozen=True)
class ScoreWeights:
    """How much each measure weighs in an engine's score; the silence share is subtracted. The spectral support
    catches an engine an octave off (SwiftF0 on the flute), the coverage one that leaves out stretches of the melody
    (YourMT3 on a separated violin) and the pitch precision one that follows the other instruments' echo."""

    coverage: float
    pitch_precision: float
    onset_f1: float
    spectral_support: float
    silence: float


# The weights in force, calibrated by scripts/calibrate-engine-choice.py on 338 annotated tracks (URMP clean and with
# the rest of its piece 15 dB below, vocadito), checked on the separated URMP tracks that hold one part alone; see
# docs/app.md, "Automatic engine choice". The onsets and the silence are measured and stored but weigh 0: on those
# tracks neither told the better engine apart (the presence check already drops the notes in silence before scoring).
WEIGHTS = ScoreWeights(coverage=0.25, pitch_precision=0.15, onset_f1=0.0, spectral_support=0.6, silence=0.0)
# Scores closer than this to the best one are a tie, which the family's prior engine wins (calibrated with WEIGHTS
# among 0, 0.01, 0.02 and 0.03).
TIE_MARGIN = 0.03
# The CQT: semitone bins from C1 to C8.
CQT_LOW_PITCH = 24
CQT_BINS = 84
# pYIN: search band around the sheet's range, pitch resolution (in semitones; a note only needs the nearest
# semitone) and the voicing probability from which a frame has a pitch.
PYIN_MARGIN_SEMITONES = 1
PYIN_FRAME_LENGTH = 2048
PYIN_RESOLUTION = 0.25
VOICED_PROBABILITY = 0.5
LOWEST_PYIN_PITCH = 28
HIGHEST_PYIN_PITCH = 100
# A frame's pitch is salient if its CQT bin is within SALIENT_DB of the frame's strongest bin (monophonic), and a CQT
# peak is part of the polyphonic reference within PEAK_DB of it.
SALIENT_DB = 10.0
PEAK_DB = 20.0
# A note's pitch matches the f0 within this many semitones.
PITCH_TOLERANCE = 0.75
# A note has spectral support if the median of its CQT bin is within SUPPORT_DB of the frame's strongest bin.
SUPPORT_DB = 15.0
# Onsets: a note start and an audio onset match within ONSET_FRAMES frames (46 ms); a start is also justified by a
# rise of RISE_DB at its pitch within the next RISE_FRAMES frames, by an f0 change of PITCH_TOLERANCE across it, or by
# a rest of REST_SECONDS before it.
ONSET_FRAMES = 2
RISE_DB = 15.0
RISE_FRAMES = 3
F0_CONTEXT_FRAMES = 3
REST_SECONDS = 0.1
FRAME_SECONDS = HOP / SPECTRUM_RATE


@dataclass(frozen=True)
class TrackReference:
    """What the track itself says, frame by frame (HOP samples at SPECTRUM_RATE): where it sounds (`active`), its
    pitch (`f0` in MIDI with decimals, NaN without one, monophonic only), the reference cells (`truth`, a pitch per
    row from CQT_LOW_PITCH), the CQT in dB, the strongest bin of each frame, the frames with a pitch (`voiced`) and the
    onsets (frame indexes)."""

    active: np.ndarray
    f0: np.ndarray | None
    voiced: np.ndarray
    truth: np.ndarray
    cqt_db: np.ndarray
    frame_peak: np.ndarray
    onsets: np.ndarray

    @property
    def frame_count(self) -> int:
        return len(self.active)

    @property
    def is_monophonic(self) -> bool:
        return self.f0 is not None


@dataclass(frozen=True)
class EngineScore:
    """An engine's measures against the track (0 to 1) and its score."""

    score: float
    coverage: float
    pitch_precision: float
    onset_precision: float
    onset_recall: float
    spectral_support: float
    silence: float
    notes: int

    def to_dict(self) -> dict:
        return {key: (round(value, 3) if isinstance(value, float) else value) for key, value in asdict(self).items()}


def fit_frames(values: np.ndarray, count: int) -> np.ndarray:
    """`values` (last axis frames) cut or padded with zeros to `count` frames."""
    if values.shape[-1] >= count:
        return values[..., :count]
    padding = [(0, 0)] * (values.ndim - 1) + [(0, count - values.shape[-1])]
    return np.pad(values, padding)


def pyin_band(range_low: int | None, range_high: int | None) -> tuple[int, int]:
    """The pYIN search band in MIDI: the sheet's range with a margin, within what pYIN reads well at this rate."""
    low = LOWEST_PYIN_PITCH if range_low is None else max(LOWEST_PYIN_PITCH, range_low - PYIN_MARGIN_SEMITONES)
    high = HIGHEST_PYIN_PITCH if range_high is None else min(HIGHEST_PYIN_PITCH, range_high + PYIN_MARGIN_SEMITONES)
    return low, max(low + 1, high)


def analyze_track(samples: np.ndarray, mix_levels: np.ndarray | None, family: str, is_monophonic: bool,
                  range_low: int | None = None, range_high: int | None = None) -> TrackReference:
    """The reference of a track: `samples` mono at SPECTRUM_RATE, the mix's level (note_presence.read_levels, None
    without a mix), the sheet's family (for the minimum active span) and range (the pYIN band)."""
    levels = levels_from_samples(samples)
    count = len(levels)
    active = find_active_frames(levels, mix_levels, MIN_SPAN_SECONDS.get(family, DEFAULT_MIN_SPAN_SECONDS))
    audio = samples.astype(np.float32)
    magnitude = np.abs(librosa.cqt(audio, sr=SPECTRUM_RATE, hop_length=HOP,
                                   fmin=librosa.midi_to_hz(CQT_LOW_PITCH), n_bins=CQT_BINS))
    cqt_db = fit_frames(librosa.amplitude_to_db(magnitude, ref=np.max).astype(np.float32), count)
    frame_peak = cqt_db.max(axis=0) if count else np.zeros(0, np.float32)
    flux = librosa.onset.onset_strength(y=audio, sr=SPECTRUM_RATE, hop_length=HOP, lag=2, max_size=3)
    flux = fit_frames(np.nan_to_num(flux), count)
    onsets = librosa.onset.onset_detect(onset_envelope=flux, sr=SPECTRUM_RATE, hop_length=HOP, units="frames")
    onsets = onsets[(onsets < count)]
    if is_monophonic:
        low, high = pyin_band(range_low, range_high)
        f0_hz, _, probability = librosa.pyin(audio, fmin=librosa.midi_to_hz(low), fmax=librosa.midi_to_hz(high),
                                             sr=SPECTRUM_RATE, frame_length=PYIN_FRAME_LENGTH, hop_length=HOP,
                                             resolution=PYIN_RESOLUTION)
        f0_hz, probability = fit_frames(np.nan_to_num(f0_hz), count), fit_frames(probability, count)
        f0 = np.where(f0_hz > 0, librosa.hz_to_midi(np.maximum(f0_hz, 1e-6)), np.nan)
        voiced = active & (probability >= VOICED_PROBABILITY) & np.isfinite(f0)
        truth = monophonic_truth(f0, voiced, cqt_db, frame_peak)
        onsets = onsets[voiced[onsets]]
        return TrackReference(active, f0, voiced, truth, cqt_db, frame_peak, onsets)
    truth = polyphonic_truth(cqt_db, frame_peak, active)
    return TrackReference(active, None, active.copy(), truth, cqt_db, frame_peak, onsets[active[onsets]])


def pitch_rows(pitches: np.ndarray) -> np.ndarray:
    """CQT rows of some MIDI pitches (rounded), clipped to the CQT."""
    return np.clip(np.round(pitches - CQT_LOW_PITCH).astype(int), 0, CQT_BINS - 1)


def monophonic_truth(f0: np.ndarray, voiced: np.ndarray, cqt_db: np.ndarray, frame_peak: np.ndarray) -> np.ndarray:
    """The cells (pitch row by frame) of the voiced frames whose f0 is salient in the CQT."""
    truth = np.zeros(cqt_db.shape, bool)
    frames = np.flatnonzero(voiced)
    rows = pitch_rows(f0[frames])
    is_salient = cqt_db[rows, frames] >= frame_peak[frames] - SALIENT_DB
    truth[rows[is_salient], frames[is_salient]] = True
    return truth


def polyphonic_truth(cqt_db: np.ndarray, frame_peak: np.ndarray, active: np.ndarray) -> np.ndarray:
    """The CQT peaks (local maxima across pitch) within PEAK_DB of the frame's strongest bin, in the active frames."""
    above = np.full((1, cqt_db.shape[1]), -np.inf, np.float32)
    padded = np.vstack((above, cqt_db, above))
    is_peak = (cqt_db >= padded[:-2]) & (cqt_db >= padded[2:])
    return is_peak & (cqt_db >= frame_peak - PEAK_DB) & active


def note_frames(note: dict, count: int) -> tuple[int, int]:
    first = min(count, max(0, int(note["start"] / FRAME_SECONDS)))
    return first, min(count, max(first + 1, int(np.ceil(note["end"] / FRAME_SECONDS))))


def score_engine(notes: Sequence[dict], reference: TrackReference,
                 weights: ScoreWeights = WEIGHTS) -> EngineScore:
    """The measures and score of an engine's notes (`pitch`, `start`, `end`) against the track's reference."""
    count = reference.frame_count
    covered = np.zeros(count, bool)
    right_pitch = np.zeros(count, bool)
    cells = np.zeros(reference.truth.shape, bool)
    supported = 0
    for note in notes:
        first, last = note_frames(note, count)
        if first >= last:
            continue
        covered[first:last] = True
        row = int(pitch_rows(np.array([note["pitch"]]))[0])
        cells[row, first:last] = True
        if reference.is_monophonic:
            distance = np.abs(reference.f0[first:last] - note["pitch"])
            right_pitch[first:last] |= np.nan_to_num(distance, nan=np.inf) <= PITCH_TOLERANCE
        if np.median(reference.cqt_db[row, first:last] - reference.frame_peak[first:last]) >= -SUPPORT_DB:
            supported += 1
    if reference.is_monophonic:
        salient = reference.truth.any(axis=0)
        coverage = ratio((right_pitch & salient).sum(), salient.sum())
        pitch_precision = ratio((right_pitch & covered & reference.voiced).sum(), (covered & reference.voiced).sum())
    else:
        coverage = ratio((cells & reference.truth).sum(), reference.truth.sum())
        pitch_precision = ratio((cells & reference.truth).sum(), (cells & reference.active).sum())
    onset_precision, onset_recall = onset_measures(notes, reference)
    onset_f1 = ratio(2 * onset_precision * onset_recall, onset_precision + onset_recall)
    spectral_support = ratio(supported, len(notes))
    silence = ratio((covered & ~reference.active).sum(), covered.sum())
    score = (weights.coverage * coverage + weights.pitch_precision * pitch_precision + weights.onset_f1 * onset_f1
             + weights.spectral_support * spectral_support - weights.silence * silence)
    return EngineScore(float(score), coverage, pitch_precision, onset_precision, onset_recall, spectral_support,
                       silence, len(notes))


def ratio(part: float, whole: float) -> float:
    return float(part / whole) if whole > 0 else 0.0


def onset_measures(notes: Sequence[dict], reference: TrackReference) -> tuple[float, float]:
    """Onset precision (the share of note starts the audio justifies) and recall (the share of the audio's onsets
    with a note starting there)."""
    count = reference.frame_count
    ordered = sorted(notes, key=lambda note: note["start"])
    starts = np.array([min(count - 1, int(note["start"] / FRAME_SECONDS)) for note in ordered], dtype=int)
    if count == 0 or len(starts) == 0:
        return 0.0, 0.0
    near_onset = np.zeros(count, bool)
    for offset in range(-ONSET_FRAMES, ONSET_FRAMES + 1):
        near_onset[np.clip(reference.onsets + offset, 0, count - 1)] = True
    rise = np.zeros_like(reference.cqt_db)
    rise[:, 2:] = reference.cqt_db[:, 2:] - reference.cqt_db[:, :-2]
    justified, previous_end = 0, -np.inf
    for note, start in zip(ordered, starts, strict=True):
        row = int(pitch_rows(np.array([note["pitch"]]))[0])
        justified += bool(note["start"] - previous_end > REST_SECONDS or near_onset[start]
                          or rise[row, max(0, start - 1):start + RISE_FRAMES].max(initial=-np.inf) > RISE_DB
                          or has_pitch_change(reference, start))
        previous_end = max(previous_end, note["end"])
    found = sum(1 for onset in reference.onsets if np.abs(starts - onset).min() <= ONSET_FRAMES)
    return ratio(justified, len(ordered)), ratio(found, len(reference.onsets))


def has_pitch_change(reference: TrackReference, start: int) -> bool:
    """Whether the f0 changes by PITCH_TOLERANCE or more across a frame (monophonic only)."""
    if not reference.is_monophonic or start <= F0_CONTEXT_FRAMES:
        return False
    before = reference.f0[start - F0_CONTEXT_FRAMES:start - 1]
    after = reference.f0[start + 1:start + 1 + F0_CONTEXT_FRAMES]
    if not (np.isfinite(before).any() and np.isfinite(after).any()):
        return False
    return bool(abs(np.nanmedian(before) - np.nanmedian(after)) >= PITCH_TOLERANCE)


def choose_engine(scores: dict[str, float], prior: Sequence[str], margin: float = TIE_MARGIN) -> str:
    """The engine with the best score; among those within `margin` of it, the first of `prior` (the family's order).
    ValueError without scores."""
    if not scores:
        raise ValueError("no engine to choose from")
    best = max(scores.values())
    tied = [engine for engine, score in scores.items() if score >= best - margin]
    ranked = sorted(tied, key=lambda engine: (prior.index(engine) if engine in prior else len(prior), -scores[engine]))
    return ranked[0]
