"""Notes and pitch curve of a pitch tracker (SwiftF0) from its frames.

The tracker gives per frame a pitch (Hz), a confidence (0 to 1, with voice from 0.5) and a level (dB); SwiftF0's
segmentation (`segment_notes`) splits those frames into notes with onset, end and pitch. Here that is turned into the
engine's raw events (`pitch`, `start`, `end`, `amplitude`, the same ones Basic Pitch gives) and into the voices'
`pitch_curve` curve (docs/formats.md). Also the search band: the sheet's range with half a semitone of margin.

It only uses numpy: the pitch engine (extra `pitch`) imports it and the app tests it.
"""
from __future__ import annotations

import numpy as np

# Margin of the search band on each side of the sheet's range: half a semitone (an out-of-tune note gets in).
RANGE_MARGIN_SEMITONES = 0.5
# Confidence from which a frame has voice: SwiftF0's calibration.
VOICED_CONFIDENCE = 0.5
# Confidence from which a frame enters a note when segmenting. SwiftF0 calibrates it at 0.5 (VOICED_CONFIDENCE), but
# in a separated, soft track the pitch comes out fine with a confidence of 0.3 to 0.6 (the cello of a rock work at -38
# dBFS) and the segmentation discards it: see docs/app.md, "Note coverage".
NOTE_VOICING_THRESHOLD = 0.3
# The permissive thresholds, from the least to the most permissive, which let the sensitivity reach the engine
# (zapada.transcription.engine_levels): a note that only appears at one of them is seen from the level of the first
# one that gives it (-4, -7 and the maximum, -10).
PERMISSIVE_VOICING_THRESHOLDS = (0.25, 0.2, 0.15)
# A note's intensity comes from its strongest frame compared with the track's strongest: 40 dB below (or more) is the
# minimum intensity, as on the usual MIDI velocity scale.
DYNAMIC_RANGE_DB = 40.0
MIN_AMPLITUDE = 1 / 127
CONFIDENCE_EPSILON = 1e-4
DECIMALS = 2
# Peak the track is brought to before SwiftF0. The model's confidence depends on the input level (not the silence gate,
# which changes nothing): a curated unit of Others arrives low (the Winds of a funk work, peak at -20 dBFS) and every 3
# or 4 dB of gain adds frames with voice without losing precision. With the peak at -1 dBFS every track enters at the
# same level: see docs/app.md, "Winds and violin of a funk work".
INPUT_PEAK = 10 ** (-1 / 20)


def midi_to_hz(midi: float) -> float:
    return 440.0 * 2.0 ** ((midi - 69.0) / 12.0)


def hz_to_midi(hz: np.ndarray | float) -> np.ndarray:
    return 69.0 + 12.0 * np.log2(np.asarray(hz, dtype=np.float64) / 440.0)


def search_band(low: int | None, high: int | None, model_low_hz: float, model_high_hz: float) -> tuple[float, float]:
    """The band in Hz where the pitch is searched: the sheet's range (MIDI) with the margin, within the model's."""
    floor = model_low_hz if low is None else max(model_low_hz, midi_to_hz(low - RANGE_MARGIN_SEMITONES))
    ceiling = model_high_hz if high is None else min(model_high_hz, midi_to_hz(high + RANGE_MARGIN_SEMITONES))
    return floor, ceiling


def normalize_peak(audio: np.ndarray, peak: float = INPUT_PEAK) -> np.ndarray:
    """The track with its peak at `peak`. A silent track (peak 0) stays the same: there is nothing to bring up."""
    loudest = float(np.max(np.abs(audio))) if len(audio) else 0.0
    if loudest <= 0.0:
        return audio
    return (audio * (peak / loudest)).astype(audio.dtype)


def shift_voicing(confidence: np.ndarray, threshold: float = NOTE_VOICING_THRESHOLD) -> np.ndarray:
    """The confidence shifted so `threshold` ends up at 0.5, where SwiftF0's segmentation decides whether a frame has
    voice: the threshold's logit is subtracted from each frame's. A frame without confidence (0) stays at 0."""
    clipped = np.clip(np.asarray(confidence, dtype=np.float64), CONFIDENCE_EPSILON, 1 - CONFIDENCE_EPSILON)
    logit = np.log(clipped / (1 - clipped)) - np.log(threshold / (1 - threshold))
    return np.where(np.asarray(confidence) > 0, 1 / (1 + np.exp(-logit)), 0.0)


def notes_to_events(notes: list[tuple[float, float, float]], timestamps: np.ndarray,
                    loudness_db: np.ndarray) -> list[dict]:
    """Notes (onset, end, pitch in Hz) to events with the nearest MIDI pitch and the amplitude of their level."""
    if not notes:
        return []
    peaks = []
    for start, end, _ in notes:
        inside = (timestamps >= start) & (timestamps < end)
        peaks.append(float(np.max(loudness_db[inside])) if np.any(inside) else -np.inf)
    loudest = max(peaks)
    events = []
    for (start, end, pitch_hz), peak in zip(notes, peaks, strict=True):
        amplitude = 1.0 + (peak - loudest) / DYNAMIC_RANGE_DB if np.isfinite(peak) else MIN_AMPLITUDE
        events.append({"pitch": int(np.floor(hz_to_midi(pitch_hz) + 0.5)), "start": round(float(start), 4),
                       "end": round(float(end), 4),
                       "amplitude": round(float(np.clip(amplitude, MIN_AMPLITUDE, 1.0)), 4)})
    return events


def build_frame_curve(timestamps: np.ndarray, pitch_hz: np.ndarray, confidence: np.ndarray, frame_period: float,
                      threshold: float = VOICED_CONFIDENCE) -> dict:
    """The `pitch_curve` curve with one point per frame (`step` is the tracker's frame period): the MIDI pitch with
    decimals, `None` without voice."""
    step = round(float(frame_period), 4)
    if len(timestamps) == 0:
        return {"start": 0.0, "step": step, "midi": []}
    is_voiced = (confidence >= threshold) & np.isfinite(pitch_hz) & (pitch_hz > 0)
    midi = np.full(len(timestamps), np.nan)
    midi[is_voiced] = hz_to_midi(pitch_hz[is_voiced])
    return {"start": round(float(timestamps[0]), 4), "step": step,
            "midi": [None if np.isnan(value) else round(float(value), DECIMALS) for value in midi]}
