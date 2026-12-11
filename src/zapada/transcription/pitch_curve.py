"""Continuous pitch curve of a voice (TRN-05) from Basic Pitch's contour (docs/formats.md, `pitch_curve`).

The contour is a frames x 264 bands matrix, 3 per semitone, with the probability that each pitch sounds in each frame.
Band 1 (not 0) is the piano's lowest A (MIDI 21): measured with pure tones from 110 to 880 Hz, which without that shift
came out 0.35 semitones high. Per frame, the pitch is the average of the bands neighboring the maximum weighted by
their probability (so it comes out with decimals, in fractions of a semitone); a frame whose maximum does not reach the
threshold has no voice. The curve is saved with a fixed step, taking the frame nearest to each point.

It only uses numpy: the pitch engine (extra `pitch`) imports it too.
"""
from __future__ import annotations

import numpy as np

LOWEST_MIDI = 21
LOWEST_MIDI_BIN = 1
BINS_PER_SEMITONE = 3
# Minimum probability of the contour's maximum to say there is voice in a frame.
VOICED_THRESHOLD = 0.3
# Bands on each side of the maximum that enter the average (2 bands = 2/3 of a semitone).
NEIGHBOR_BINS = 2
# Curve step: 2 Basic Pitch frames (256 samples at 22050 Hz each), about 23 ms.
CURVE_STEP_SECONDS = round(2 * 256 / 22050, 4)
DECIMALS = 2


def frame_pitches(contour: np.ndarray, threshold: float = VOICED_THRESHOLD) -> np.ndarray:
    """MIDI pitch with decimals per frame, NaN where there is no voice."""
    if contour.size == 0:
        return np.zeros(0)
    peaks = np.argmax(contour, axis=1)
    pitches = np.full(contour.shape[0], np.nan)
    for frame, peak in enumerate(peaks):
        if contour[frame, peak] < threshold:
            continue
        low, high = max(0, peak - NEIGHBOR_BINS), min(contour.shape[1], peak + NEIGHBOR_BINS + 1)
        weights = contour[frame, low:high]
        center = float(np.sum(np.arange(low, high) * weights) / np.sum(weights))
        pitches[frame] = LOWEST_MIDI + (center - LOWEST_MIDI_BIN) / BINS_PER_SEMITONE
    return pitches


def build_pitch_curve(contour: np.ndarray, frame_times: np.ndarray, step: float = CURVE_STEP_SECONDS,
                      threshold: float = VOICED_THRESHOLD) -> dict:
    """The `pitch_curve` curve: {start, step, midi}; `frame_times` is each frame's time in seconds."""
    pitches = frame_pitches(contour, threshold)
    if pitches.size == 0:
        return {"start": 0.0, "step": step, "midi": []}
    points = np.arange(0.0, float(frame_times[-1]) + step / 2, step)
    nearest = np.clip(np.searchsorted(frame_times, points), 0, len(frame_times) - 1)
    previous = np.clip(nearest - 1, 0, len(frame_times) - 1)
    is_previous_closer = np.abs(frame_times[previous] - points) < np.abs(frame_times[nearest] - points)
    chosen = np.where(is_previous_closer, previous, nearest)
    values = pitches[chosen]
    return {"start": 0.0, "step": step,
            "midi": [None if np.isnan(value) else round(float(value), DECIMALS) for value in values]}


def limit_curve(curve: dict, low: int | None, high: int | None) -> dict:
    """The same curve without the points outside the sheet's range (half a semitone of tolerance for tuning)."""
    if low is None and high is None:
        return curve
    floor = -np.inf if low is None else low - 0.5
    ceiling = np.inf if high is None else high + 0.5
    midi = [value if value is not None and floor <= value <= ceiling else None for value in curve["midi"]]
    return {**curve, "midi": midi}
