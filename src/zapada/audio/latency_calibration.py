"""Input latency calibration: how long a sound that goes out through the speakers takes to come back through
the microphone. A train of clicks (short sweeps) is played, recorded at the same time and each click is searched for
in the recording by cross-correlation with sample interpolation; the result is the median of the measured delays.
"""
from __future__ import annotations

import math
from statistics import median

import numpy as np

from zapada.audio.audio_input import AudioInput
from zapada.audio.audio_output import SAMPLE_RATE
from zapada.audio.output_devices import OutputSettings
from zapada.errors import CodedError

CLICK_COUNT = 6
CLICK_SECONDS = 0.01
CLICK_START_HZ = 1_000.0
CLICK_END_HZ = 8_000.0
CLICK_AMPLITUDE = 0.8
CLICK_SPACING_SECONDS = 0.4
# Silence before the first click and after the last: it leaves room for the delay being measured.
LEAD_SECONDS = 0.3
TAIL_SECONDS = 0.7
# Maximum delay searched for (s; less than the spacing between clicks, so as not to take the next one) and minimum
# correlation peak, relative to the noise, to count a click as heard.
MAX_DELAY_SECONDS = 0.3
MIN_PEAK_RATIO = 8.0
# With fewer clicks heard than this the measurement is not reliable.
MIN_HEARD_CLICKS = 3
MILLISECONDS = 1000.0


def make_click(sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """A 1 to 8 kHz sweep of 10 ms with a Hann window: wideband, so its correlation has a narrow peak."""
    count = int(sample_rate * CLICK_SECONDS)
    time = np.arange(count) / sample_rate
    sweep_rate = (CLICK_END_HZ - CLICK_START_HZ) / CLICK_SECONDS
    phase = 2.0 * math.pi * (CLICK_START_HZ * time + 0.5 * sweep_rate * time ** 2)
    return (CLICK_AMPLITUDE * np.sin(phase) * np.hanning(count)).astype(np.float32)


def make_click_train(sample_rate: int = SAMPLE_RATE, spacing_seconds: float = CLICK_SPACING_SECONDS,
                     click_count: int = CLICK_COUNT, lead_seconds: float = LEAD_SECONDS,
                     tail_seconds: float = TAIL_SECONDS) -> tuple[np.ndarray, list[int]]:
    """The signal to play and the sample where each click starts (shared by the loopback and the tap calibrations)."""
    click = make_click(sample_rate)
    starts = [round((lead_seconds + index * spacing_seconds) * sample_rate) for index in range(click_count)]
    train = np.zeros(starts[-1] + len(click) + round(tail_seconds * sample_rate), dtype=np.float32)
    for start in starts:
        train[start:start + len(click)] = click
    return train, starts


def measure_click_delay(recorded: np.ndarray, click: np.ndarray, expected_start: int, sample_rate: int) -> float | None:
    """Delay (samples, fractional) of the click expected at `expected_start`, or None if it is not heard."""
    window_end = min(len(recorded), expected_start + int(MAX_DELAY_SECONDS * sample_rate) + len(click))
    window = recorded[expected_start:window_end].astype(np.float64)
    if len(window) < len(click):
        return None
    correlation = np.correlate(window, click.astype(np.float64), mode="valid")
    magnitude = np.abs(correlation)
    peak = int(np.argmax(magnitude))
    noise = float(np.median(magnitude))
    if noise <= 0.0 or magnitude[peak] < MIN_PEAK_RATIO * noise:
        return None
    return peak + _parabolic_offset(correlation, peak)


def _parabolic_offset(correlation: np.ndarray, peak: int) -> float:
    if peak == 0 or peak == len(correlation) - 1:
        return 0.0
    left, center, right = (abs(float(correlation[peak + step])) for step in (-1, 0, 1))
    curvature = left - 2.0 * center + right
    return 0.0 if curvature == 0.0 else 0.5 * (left - right) / curvature


def measure_latency_ms(recorded: np.ndarray, sample_rate: int = SAMPLE_RATE) -> float:
    """Input delay in milliseconds from the recording of the click train. Raises CodedError `latency-not-heard` if the
    microphone did not pick up the clicks."""
    click = make_click(sample_rate)
    _, starts = make_click_train(sample_rate)
    delays = [delay for start in starts
              if (delay := measure_click_delay(recorded, click, start, sample_rate)) is not None]
    if len(delays) < MIN_HEARD_CLICKS:
        raise CodedError("latency-not-heard", f"{len(delays)} of {len(starts)} clicks heard")
    return median(delays) / sample_rate * MILLISECONDS


def calibrate_input_latency(audio_input: AudioInput, output: OutputSettings | None = None) -> float:
    """Plays the click train through the output (the one chosen in Settings > Audio), records it through the chosen
    input device and returns the latency in milliseconds."""
    train, _ = make_click_train()
    recorded = audio_input.record_loopback(train, SAMPLE_RATE, output)
    return measure_latency_ms(recorded)
