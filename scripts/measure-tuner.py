"""Measures the tuner without a microphone: synthetic tones go through the same code path as the live input (the
latest window every reading interval into `PitchDetector.detect`, then `PitchTracker`).

  accuracy   error in cents of a single window and of the tracked needle, per waveform, frequency and noise
  latency    time from a pitch change (a whole tone up) until the shown note and needle are right
  cost       CPU seconds per second of audio, per reading and per painted needle frame
  jitter     peak-to-peak and standard deviation of the needle (cents) on a steady tone

Run: PYTHONPATH=src python scripts/measure-tuner.py [--quick]
"""
from __future__ import annotations

import argparse
import math
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

from zapada.audio import tuning

SAMPLE_RATE = 48_000
BLOCK_FRAMES = 1024
FREQUENCIES = (41.2, 82.41, 110.0, 440.0, 1318.5)
NOISE_DB = -30.0
TONE_PEAK = 0.3


def cents(frequency_hz: float, expected_hz: float) -> float:
    return 1200.0 * math.log2(frequency_hz / expected_hz)


def make_tone(kind: str, frequency_hz: float, seconds: float, noise: bool, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    time_axis = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    if kind == "sine":
        tone = np.sin(2 * np.pi * frequency_hz * time_axis)
    elif kind == "saw":
        tone = 2.0 * ((frequency_hz * time_axis) % 1.0) - 1.0
    else:
        tone = np.zeros_like(time_axis)
        for order in range(1, 9):
            decay = np.exp(-(1.5 + 0.8 * order) * time_axis)
            partial = frequency_hz * order * math.sqrt(1 + 0.0004 * order * order)
            weight = 0.06 if order == 1 and frequency_hz < 60 else 1.0 / order
            tone += weight * decay * np.sin(2 * np.pi * partial * time_axis + rng.uniform(0, 6.28))
    tone *= TONE_PEAK / np.max(np.abs(tone))
    if noise:
        tone += 10 ** (NOISE_DB / 20) * rng.standard_normal(len(tone))
    return tone.astype(np.float32)


def windows_of(signal: np.ndarray):
    size = int(tuning.ANALYSIS_SECONDS * SAMPLE_RATE)
    step = int(tuning.READING_INTERVAL_SECONDS * SAMPLE_RATE)
    for end in range(size, len(signal) + 1, step):
        yield end / SAMPLE_RATE, signal[end - size:end]


def run_stream(detector: tuning.PitchDetector, signal: np.ndarray, expected_hz: float):
    """Per reading: (time, measured frequency or None, needle frequency or None, shown note)."""
    tracker = tuning.PitchTracker(440.0)
    rows = []
    for moment, window in windows_of(signal):
        reading = detector.detect(window, SAMPLE_RATE)
        state = tracker.update(None if reading is None else reading.frequency_hz)
        rows.append((moment, None if reading is None else reading.frequency_hz,
                     None if state is None else state.frequency_hz,
                     None if state is None else state.midi_note))
    return rows


def accuracy(detector: tuning.PitchDetector) -> list[dict]:
    results = []
    for kind in ("sine", "saw", "pluck"):
        for noise in (False, True):
            for frequency in FREQUENCIES:
                if kind == "saw" and frequency * 3 > SAMPLE_RATE / 2:
                    continue
                signal = make_tone(kind, frequency, 1.6 if kind != "pluck" else 1.0, noise)
                rows = run_stream(detector, signal, frequency)
                tail = [row for row in rows if row[0] >= 0.5]
                single = [abs(cents(row[1], frequency)) for row in tail if row[1] is not None]
                needle = [abs(cents(row[2], frequency)) for row in tail if row[2] is not None]
                octave_errors = sum(1 for row in tail if row[1] is not None
                                    and abs(cents(row[1], frequency)) > 600)
                missing = sum(1 for row in tail if row[1] is None)
                results.append({"kind": kind, "noise": noise, "hz": frequency, "readings": len(tail),
                                "single_max": max(single, default=math.nan),
                                "needle_max": max(needle, default=math.nan),
                                "octave_errors": octave_errors, "missing": missing})
    return results


def latency(detector: tuning.PitchDetector) -> list[dict]:
    results = []
    for before_hz, after_hz in ((82.41, 92.5), (110.0, 123.47), (440.0, 493.88), (1318.5, 1480.0), (41.2, 46.25)):
        for kind in ("sine", "pluck"):
            first = make_tone(kind, before_hz, 1.0, False)
            second = make_tone(kind, after_hz, 1.2, False, seed=2)
            signal = np.concatenate([first, second])
            change = len(first) / SAMPLE_RATE
            rows = run_stream(detector, signal, after_hz)
            raw_at = next((row[0] for row in rows if row[0] >= change + 0.0 and row[1] is not None
                           and abs(cents(row[1], after_hz)) < 10), None)
            note_at = next((row[0] for row in rows if row[0] >= change and row[3] == tuning.nearest_note(after_hz)[0]
                            and row[2] is not None and abs(cents(row[2], after_hz)) < 10), None)
            results.append({"kind": kind, "from": before_hz, "to": after_hz,
                            "raw_ms": None if raw_at is None else (raw_at - change) * 1000,
                            "needle_ms": None if note_at is None else (note_at - change) * 1000})
    return results


def jitter(detector: tuning.PitchDetector) -> list[dict]:
    results = []
    for kind in ("sine", "pluck"):
        for noise in (False, True):
            for frequency in (82.41, 440.0):
                rows = run_stream(detector, make_tone(kind, frequency, 2.0, noise), frequency)
                needle = np.array([cents(row[2], frequency) for row in rows if row[0] >= 0.8 and row[2] is not None])
                results.append({"kind": kind, "noise": noise, "hz": frequency,
                                "peak_to_peak": float(np.ptp(needle)) if len(needle) else math.nan,
                                "std": float(np.std(needle)) if len(needle) else math.nan})
    return results


def cost(detector: tuning.PitchDetector) -> dict:
    """CPU of one reading on steady tones (high, bass and a low note) and on noise alone (the worst case: every stage
    fails and SwiftF0 decides)."""
    readings_per_second = 1.0 / tuning.READING_INTERVAL_SECONDS
    result = {}
    cases = {"440 Hz": make_tone("saw", 440.0, 3.0, True), "110 Hz": make_tone("saw", 110.0, 3.0, True),
             "41 Hz": make_tone("saw", 41.2, 3.0, True),
             "noise": (np.random.default_rng(3).standard_normal(SAMPLE_RATE * 3) * 0.05).astype(np.float32)}
    for name, signal in cases.items():
        windows = [window for _, window in windows_of(signal)]
        for window in windows[:5]:
            detector.detect(window, SAMPLE_RATE)
        start = time.process_time()
        for window in windows:
            detector.detect(window, SAMPLE_RATE)
        per_reading = (time.process_time() - start) / len(windows)
        result[f"cpu_per_reading_ms[{name}]"] = per_reading * 1000
        result[f"cpu_per_audio_second_pct[{name}]"] = per_reading * readings_per_second * 100
    result.update(draw_cost())
    return result


def draw_cost() -> dict:
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication

    from zapada.app.dialogs.tuner_dialog import NeedleMeter
    from zapada.app.ui import theme
    application = QApplication.instance() or QApplication([])
    theme.apply_theme(theme.DARK, application)
    meter = NeedleMeter()
    meter.resize(420, 90)
    image = QImage(420, 90, QImage.Format.Format_ARGB32)
    count = 400
    start = time.process_time()
    for index in range(count):
        meter.cents = (index % 100) - 50.0
        meter.render(image)
    return {"cpu_per_painted_frame_ms": (time.process_time() - start) / count * 1000}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true", help="skip nothing, kept for symmetry with other scripts")
    parser.parse_args()
    detector = tuning.PitchDetector()
    print("ACCURACY (cents, max over the readings after 0.5 s; needle = tracked state)")
    print(f"{'kind':6}{'noise':6}{'Hz':>8}{'single':>9}{'needle':>9}{'octave':>8}{'none':>6}")
    for row in accuracy(detector):
        print(f"{row['kind']:6}{row['noise']!s:6}{row['hz']:8.1f}{row['single_max']:9.2f}{row['needle_max']:9.2f}"
              f"{row['octave_errors']:8d}{row['missing']:6d}")
    print("\nLATENCY (ms from the change to a reading / the needle within 10 cents of the new pitch)")
    for row in latency(detector):
        raw = "never" if row["raw_ms"] is None else f"{row['raw_ms']:.0f}"
        needle = "never" if row["needle_ms"] is None else f"{row['needle_ms']:.0f}"
        print(f"{row['kind']:6}{row['from']:8.1f} -> {row['to']:8.1f}  reading {raw:>6}  needle {needle:>6}")
    print("\nJITTER of the needle on a steady tone (cents)")
    for row in jitter(detector):
        print(f"{row['kind']:6}{row['noise']!s:6}{row['hz']:8.1f}  p2p {row['peak_to_peak']:6.2f}  "
              f"std {row['std']:6.3f}")
    print("\nCOST")
    for key, value in cost(detector).items():
        print(f"{key}: {value:.3f}")


if __name__ == "__main__":
    main()
