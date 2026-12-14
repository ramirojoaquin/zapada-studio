"""Signalsmith Stretch in streaming (zapada.audio.stretch): pitch accuracy, duration at each speed, latency
compensation, clean block boundaries and restart on a jump."""
from __future__ import annotations

import numpy as np
import pytest

from zapada.audio.stretch import StreamingStretcher

RATE = 44100
BLOCK = 1024


def sine(frequency: float, seconds: float, channels: int = 2) -> np.ndarray:
    time = np.arange(int(RATE * seconds)) / RATE
    tone = (0.5 * np.sin(2 * np.pi * frequency * time)).astype(np.float32)
    return np.tile(tone, (channels, 1))


def stretch_all(signal: np.ndarray, speed: float = 1.0, semitones: float = 0.0, block: int = BLOCK) -> np.ndarray:
    stretcher = StreamingStretcher(RATE, signal.shape[0], speed, semitones)
    try:
        return run(stretcher, signal, block)
    finally:
        stretcher.close()


def run(stretcher: StreamingStretcher, signal: np.ndarray, block: int = BLOCK) -> np.ndarray:
    outputs, position = [], 0
    while position < signal.shape[1]:
        size = stretcher.wanted_input(block)
        chunk = signal[:, position:position + size]
        position += chunk.shape[1]
        stretcher.feed(chunk, is_final=position >= signal.shape[1])
        outputs.append(stretcher.retrieve(stretcher.available_frames()))
    return np.concatenate(outputs, axis=1)


def dominant_frequency(signal: np.ndarray) -> float:
    """Frequency of the spectral peak, refined by parabolic interpolation over a long Hann window."""
    windowed = signal * np.hanning(signal.size)
    spectrum = np.abs(np.fft.rfft(windowed, 8 * signal.size))
    peak = int(np.argmax(spectrum))
    left, center, right = np.log(spectrum[peak - 1:peak + 2])
    offset = 0.5 * (left - right) / (left - 2 * center + right)
    return (peak + offset) * RATE / (8 * signal.size)


def cents(measured: float, expected: float) -> float:
    return 1200 * np.log2(measured / expected)


@pytest.mark.parametrize("semitones", [-2.0, 0.5, 3.0, -0.25])
def test_transposition_is_accurate_within_a_few_cents(semitones):
    out = stretch_all(sine(440.0, 3.0), semitones=semitones)
    steady = out[0, RATE // 2:RATE // 2 + RATE]
    assert abs(cents(dominant_frequency(steady), 440.0 * 2 ** (semitones / 12))) < 5


@pytest.mark.parametrize("speed", [0.5, 0.75, 1.0, 1.25])
def test_the_output_lasts_the_input_divided_by_the_speed(speed):
    signal = sine(330.0, 2.0)
    out = stretch_all(signal, speed=speed)
    assert abs(out.shape[1] - signal.shape[1] / speed) <= 2
    steady = out[0, out.shape[1] // 4:out.shape[1] // 4 + RATE // 2]
    assert abs(cents(dominant_frequency(steady), 330.0)) < 5


def test_the_latency_is_compensated_so_an_impulse_comes_out_where_it_went_in():
    signal = np.zeros((2, RATE), dtype=np.float32)
    impulse = RATE // 2
    signal[:, impulse:impulse + 64] = np.hanning(64).astype(np.float32)
    out = stretch_all(signal)
    peak = int(np.argmax(np.abs(out[0])))
    assert abs(peak - impulse) < 0.002 * RATE


def test_block_boundaries_bring_no_nan_or_clicks():
    signal = sine(220.0, 3.0)
    out = stretch_all(signal, speed=0.8, semitones=-1.0, block=257)
    assert np.isfinite(out).all()
    steady = out[0, RATE // 4:-RATE // 4]
    # A sine at 0.5 amplitude moves at most 2*pi*f/RATE*0.5 per sample; a click jumps far beyond it.
    largest_step = np.abs(np.diff(steady)).max()
    assert largest_step < 4 * 2 * np.pi * 220.0 / RATE * 0.5
    assert np.abs(out).max() < 1.0


def test_a_restart_aligns_the_output_with_the_new_position():
    stretcher = StreamingStretcher(RATE, 2)
    try:
        run(stretcher, sine(440.0, 1.0))
        stretcher.restart()
        assert stretcher.is_priming() and stretcher.available_frames() == 0
        signal = np.zeros((2, RATE), dtype=np.float32)
        signal[:, RATE // 4:RATE // 4 + 64] = np.hanning(64).astype(np.float32)
        out = run(stretcher, signal)
    finally:
        stretcher.close()
    assert abs(out.shape[1] - RATE) <= 2
    assert abs(int(np.argmax(np.abs(out[0]))) - RATE // 4) < 0.002 * RATE
    assert np.abs(out[:, :RATE // 8]).max() < 1e-3


def test_speed_and_pitch_change_live_without_restarting():
    stretcher = StreamingStretcher(RATE, 2)
    try:
        first = run(stretcher, sine(440.0, 0.5))
        stretcher.set_speed(0.5)
        stretcher.set_semitones(12.0)
        assert not stretcher.is_priming()
        signal = sine(440.0, 1.0)
        outputs = []
        for start in range(0, signal.shape[1], BLOCK):
            stretcher.feed(signal[:, start:start + BLOCK])
            outputs.append(stretcher.retrieve(stretcher.available_frames()))
        second = np.concatenate(outputs, axis=1)
    finally:
        stretcher.close()
    assert first.shape[1] > 0
    assert abs(second.shape[1] - 2 * signal.shape[1]) < 4
    steady = second[0, RATE // 2:RATE]
    assert abs(cents(dominant_frequency(steady), 880.0)) < 5


def test_closing_releases_the_instance(open_stretcher_count):
    before = open_stretcher_count()
    stretcher = StreamingStretcher(RATE, 1)
    assert open_stretcher_count() == before + 1
    stretcher.close()
    stretcher.close()
    assert open_stretcher_count() == before
