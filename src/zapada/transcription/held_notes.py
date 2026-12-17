"""Held notes an engine cut into pieces: rejoined when the track's audio shows no new attack at the cut.

Basic Pitch opens a new note wherever its onset output passes 0.5 inside a held note (a bow change, the bellows, the
vibrato, an echo), so a long note comes out as several notes of the same pitch glued end to start; YourMT3 does it
less often. Many of those junctions are real repeated notes (a new bow stroke, a re-tongued or re-bellowed note) and
must stay apart. The track's own audio tells them apart: a re-attack shows, within a few milliseconds of the junction,
a dip and a rise of the energy at the note's pitch (its fundamental and harmonics, from a constant-Q spectrum), a burst
of broadband spectral flux or a dip of the whole track's level (the bow change). Measured on frames of HOP samples
(5.8 ms), only around the junctions.

Two consecutive notes of the same pitch are joined when the second starts at most MAX_GAP_SECONDS after the first
ends and none of the 4 measures reaches its threshold (REATTACK_THRESHOLDS). The thresholds are strict on purpose:
when unsure the notes stay apart, so a real repetition is almost never lost (calibration in docs/app.md, "Held notes
cut in pieces", with `scripts/calibrate-held-notes.py`). The joined note keeps the first onset, the last end, the
greatest velocity and how many engine notes it came from (`pieces`, docs/formats.md).

Without Qt or models: it runs in the root environment, inside the transcribe-track stage, before the presence check.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from itertools import pairwise

import librosa
import numpy as np

from zapada.transcription.engine_levels import LEVEL_KEY, event_level
from zapada.transcription.note_presence import SPECTRUM_RATE
from zapada.transcription.notes_io import pieces_of

# Analysis: the mono samples of note_presence.read_mono (22.05 kHz), frames of 128 samples (5.8 ms).
SAMPLE_RATE = SPECTRUM_RATE
HOP = 128
FRAME_SECONDS = HOP / SAMPLE_RATE
FLUX_FFT_SIZE = 512
LEVEL_FRAME = 256
SILENCE_DB = -120.0
# Constant-Q spectrum, 1 bin per semitone from MIDI 24 (C1) up 8 octaves (the hop must be a multiple of 2^7).
CQT_LOWEST_PITCH = 24
CQT_BINS = 96
# The harmonics whose energy is the note's: fundamental, octave, twelfth and 2 octaves.
HARMONIC_SEMITONES = (0, 12, 19, 24)
# Junctions: same pitch, the second note starting at most this long after the first ends.
MAX_GAP_SECONDS = 0.06
# Where the attack is looked for around the second note's onset (the engines place it within about 2 of their frames),
# the side windows whose peaks the dip is measured against, the span of the rise and the flux's local reference.
SEARCH_BEFORE_SECONDS = 0.04
SEARCH_AFTER_SECONDS = 0.08
SIDE_SECONDS = 0.2
RISE_SECONDS = 0.017
FLUX_CONTEXT_SECONDS = 0.5
# The flux's local reference never goes below this (sum of the log-magnitude rises of a frame): in a passage that is
# almost silent, or a perfectly steady synthetic tone, the median is near 0 and any trace of flux would be a ratio.
# While an instrument plays, real tracks sit at 4 to 25.
FLUX_FLOOR = 2.0
# Analysis spans: the windows around nearby junctions are analyzed together, with a margin for the constant-Q filters
# (the lowest is about 0.26 s long), and no span grows past MAX_SPAN_SECONDS so memory stays bounded on long tracks.
WINDOW_SECONDS = SIDE_SECONDS + FLUX_CONTEXT_SECONDS
MARGIN_SECONDS = 1.0
MAX_SPAN_SECONDS = 60.0


@dataclass(frozen=True)
class JunctionMeasures:
    """What the audio says at a junction: the broadband flux peak over its local median, the rise and the dip (dB) of
    the energy at the note's pitch and the dip (dB) of the track's level."""

    flux_ratio: float
    pitch_rise_db: float
    pitch_dip_db: float
    level_dip_db: float


@dataclass(frozen=True)
class ReattackThresholds:
    """A junction is a re-attack when any measure reaches its threshold."""

    flux_ratio: float
    pitch_rise_db: float
    pitch_dip_db: float
    level_dip_db: float

    def is_reattack(self, measures: JunctionMeasures) -> bool:
        return (measures.flux_ratio >= self.flux_ratio or measures.pitch_rise_db >= self.pitch_rise_db
                or measures.pitch_dip_db >= self.pitch_dip_db or measures.level_dip_db >= self.level_dip_db)


REATTACK_THRESHOLDS = ReattackThresholds(flux_ratio=1.8, pitch_rise_db=5.0, pitch_dip_db=8.0, level_dip_db=5.0)


@dataclass(frozen=True)
class Junction:
    """Two consecutive notes of the same pitch (indexes into the note list) and where the second one starts."""

    first: int
    second: int
    pitch: int
    seconds: float
    first_start: float
    second_end: float


@dataclass(frozen=True)
class SpanAnalysis:
    """Per-frame measures of a piece of the track, from `first_frame` on: energy (dB) per constant-Q bin, positive
    spectral flux and level (dB)."""

    first_frame: int
    pitch_db: np.ndarray
    flux: np.ndarray
    level_db: np.ndarray

    def local(self, frame: int) -> int:
        return frame - self.first_frame

    @property
    def frame_count(self) -> int:
        return self.flux.shape[0]


def find_junctions(notes: list[dict]) -> list[Junction]:
    """The pairs of consecutive notes of the same pitch whose gap is at most MAX_GAP_SECONDS (an overlap counts)."""
    order = sorted(range(len(notes)), key=lambda index: (notes[index]["pitch"], notes[index]["start"]))
    junctions = []
    for first, second in pairwise(order):
        before, after = notes[first], notes[second]
        if (before["pitch"] == after["pitch"] and after["start"] > before["start"]
                and after["start"] - before["end"] <= MAX_GAP_SECONDS):
            junctions.append(Junction(first, second, int(after["pitch"]), float(after["start"]),
                                      float(before["start"]), float(after["end"])))
    return junctions


def frame_of(seconds: float) -> int:
    return round(seconds / FRAME_SECONDS)


def frames_in(seconds: float) -> int:
    return max(1, round(seconds / FRAME_SECONDS))


def to_db(power: np.ndarray) -> np.ndarray:
    return 10 * np.log10(np.maximum(power, 10 ** (SILENCE_DB / 10)))


def analyze_span(samples: np.ndarray, first_frame: int, last_frame: int) -> SpanAnalysis:
    """The measures of frames first_frame to last_frame (exclusive) of the track."""
    margin = int(MARGIN_SECONDS * SAMPLE_RATE)
    start_sample = first_frame * HOP
    piece_start = max(0, start_sample - margin)
    piece = samples[piece_start:min(len(samples), last_frame * HOP + margin)].astype(np.float32)
    offset = (start_sample - piece_start) // HOP
    count = last_frame - first_frame
    if len(piece) < FLUX_FFT_SIZE:
        piece = np.pad(piece, (0, FLUX_FFT_SIZE - len(piece)))
    constant_q = np.abs(librosa.cqt(piece, sr=SAMPLE_RATE, hop_length=HOP,
                                    fmin=float(librosa.midi_to_hz(CQT_LOWEST_PITCH)), n_bins=CQT_BINS,
                                    bins_per_octave=12))
    spectrum = np.log1p(100.0 * np.abs(librosa.stft(piece, n_fft=FLUX_FFT_SIZE, hop_length=HOP)))
    flux = np.concatenate(([0.0], np.maximum(np.diff(spectrum, axis=1), 0.0).sum(axis=0)))
    level = to_db(librosa.feature.rms(y=piece, frame_length=LEVEL_FRAME, hop_length=HOP)[0] ** 2)

    def window(values: np.ndarray) -> np.ndarray:
        values = values[..., offset:offset + count]
        missing = count - values.shape[-1]
        if missing <= 0:
            return values
        pad = [(0, 0)] * (values.ndim - 1) + [(0, missing)]
        return np.pad(values, pad, mode="edge" if values.shape[-1] else "constant")

    return SpanAnalysis(first_frame, window(to_db(constant_q ** 2)), window(flux), window(level))


def plan_spans(junctions: list[Junction], frame_total: int) -> list[tuple[int, int]]:
    """Frame ranges that cover the window of every junction, nearby ones together, none longer than MAX_SPAN_SECONDS
    unless a single window is."""
    reach = frames_in(WINDOW_SECONDS)
    longest = frames_in(MAX_SPAN_SECONDS)
    spans: list[list[int]] = []
    for frame in sorted(frame_of(junction.seconds) for junction in junctions):
        first, last = max(0, frame - reach), min(frame_total, frame + reach + 1)
        if spans and first <= spans[-1][1] and last - spans[-1][0] <= longest:
            spans[-1][1] = max(spans[-1][1], last)
        else:
            spans.append([first, last])
    return [(first, last) for first, last in spans]


def pitch_energy(analysis: SpanAnalysis, pitch: int, frames: slice) -> np.ndarray:
    """Energy (dB) of the note's harmonics in those frames; the bins outside the spectrum do not count."""
    rows = [pitch + semitones - CQT_LOWEST_PITCH for semitones in HARMONIC_SEMITONES]
    rows = [row for row in rows if 0 <= row < CQT_BINS] or [min(max(pitch - CQT_LOWEST_PITCH, 0), CQT_BINS - 1)]
    return to_db((10 ** (analysis.pitch_db[rows, frames] / 10)).sum(axis=0))


def dip_db(values: np.ndarray, center: int, low: int, high: int, search: tuple[int, int], side: int) -> float:
    """How far `values` falls within `search` frames before and after `center` below the lower of its peaks before
    and after that (up to `side` frames away and within the notes' bounds low to high)."""
    first, last = max(low, center - search[0]), min(high, center + search[1] + 1)
    around = values[first:last]
    before = values[max(low, center - side):max(low + 1, first)]
    after = values[min(high - 1, last):min(high, center + side + 1)]
    if not len(around) or not len(before) or not len(after):
        return 0.0
    return float(min(before.max(), after.max()) - around.min())


def measure_junction(analysis: SpanAnalysis, junction: Junction) -> JunctionMeasures:
    """The 4 measures of a junction from the analysis of the span that contains it."""
    search = (frames_in(SEARCH_BEFORE_SECONDS), frames_in(SEARCH_AFTER_SECONDS))
    side, rise, context = frames_in(SIDE_SECONDS), frames_in(RISE_SECONDS), frames_in(FLUX_CONTEXT_SECONDS)
    center = analysis.local(frame_of(junction.seconds))
    # Only the frames the measures look at: up to `side` (plus the rise) around the junction.
    first = max(0, center - side - rise)
    last = min(analysis.frame_count, center + side + rise + 1)
    energy = pitch_energy(analysis, junction.pitch, slice(first, last))
    level = analysis.level_db[first:last]
    local_center = center - first
    low = max(0, analysis.local(frame_of(junction.first_start)) - first)
    high = min(last - first, analysis.local(frame_of(junction.second_end)) + 1 - first)
    rise_from = max(rise, local_center - search[0])
    rise_to = min(len(energy) - rise, local_center + search[1] + 1)
    steps = (energy[rise_from + rise:rise_to + rise] - energy[rise_from - rise:rise_to - rise]
             if rise_to > rise_from else np.zeros(0))
    flux = analysis.flux
    local_flux = flux[max(0, center - context):center + context + 1]
    peak = flux[max(0, center - search[0]):center + search[1] + 1]
    reference = max(FLUX_FLOOR, float(np.median(local_flux)) if len(local_flux) else 0.0)
    flux_ratio = float(peak.max() / reference) if len(peak) else 0.0
    return JunctionMeasures(flux_ratio=flux_ratio, pitch_rise_db=float(steps.max()) if len(steps) else 0.0,
                            pitch_dip_db=dip_db(energy, local_center, low, high, search, side),
                            level_dip_db=dip_db(level, local_center, low, high, search, side))


def measure_junctions(junctions: list[Junction], samples: np.ndarray) -> list[JunctionMeasures]:
    """The measures of every junction over the track's mono samples at SAMPLE_RATE, analyzing only around them."""
    frame_total = max(1, len(samples) // HOP)
    spans = plan_spans(junctions, frame_total)
    span_starts = [first for first, _ in spans]
    analyses: dict[int, SpanAnalysis] = {}
    measures = []
    for junction in junctions:
        index = max(0, bisect_right(span_starts, frame_of(junction.seconds)) - 1)
        if index not in analyses:
            analyses[index] = analyze_span(samples, *spans[index])
        measures.append(measure_junction(analyses[index], junction))
    return measures


def join_notes(notes: list[dict], joined_pairs: list[tuple[int, int]]) -> list[dict]:
    """The notes with each pair (first, second) joined into the first: its onset, the last end, the greatest velocity
    and engine level (zapada.transcription.engine_levels) and the sum of their pieces. Chains join in order; the
    joined note stays in the first one's place."""
    absorbed_into: dict[int, int] = {}
    result = {index: dict(note) for index, note in enumerate(notes)}
    for first, second in sorted(joined_pairs, key=lambda pair: notes[pair[0]]["start"]):
        target = absorbed_into.get(first, first)
        joined, piece = result[target], result.pop(second)
        velocities = [value for value in (joined.get("velocity"), piece.get("velocity")) if value is not None]
        joined["end"] = max(joined["end"], piece["end"])
        joined["velocity"] = max(velocities) if velocities else None
        joined["pieces"] = pieces_of(joined) + pieces_of(piece)
        if LEVEL_KEY in joined or LEVEL_KEY in piece:
            # A held note is as sure as its surest piece (a piece only the permissive pass gave joins a usual one).
            joined[LEVEL_KEY] = max(event_level(joined), event_level(piece))
        absorbed_into[second] = target
    return [result[index] for index in sorted(result)]


def join_held_notes(notes: list[dict], samples: np.ndarray,
                    thresholds: ReattackThresholds = REATTACK_THRESHOLDS) -> list[dict]:
    """The notes with the pieces of each held note joined (see the module docstring), in the engine's order.
    `samples`: the track's mono audio at SAMPLE_RATE (note_presence.read_mono)."""
    junctions = find_junctions(notes)
    if not junctions:
        return notes
    measures = measure_junctions(junctions, samples)
    pairs = [(junction.first, junction.second) for junction, measure in zip(junctions, measures, strict=True)
             if not thresholds.is_reattack(measure)]
    return join_notes(notes, pairs) if pairs else notes
