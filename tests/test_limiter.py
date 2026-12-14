"""The output peak limiter: it holds the ceiling, it does nothing below it and it does not depend on the block size."""
from __future__ import annotations

import time

import numpy as np

from zapada.audio.limiter import PeakLimiter

SAMPLE_RATE = 48000


def stereo_sine(amplitude: float, seconds: float = 1.0, frequency: float = 220.0) -> np.ndarray:
    time_axis = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    wave = amplitude * np.sin(2 * np.pi * frequency * time_axis)
    return np.stack([wave, 0.7 * wave]).astype(np.float32)


def run_in_blocks(limiter: PeakLimiter, signal: np.ndarray, block_frames: int) -> np.ndarray:
    return np.concatenate([limiter.process(signal[:, start:start + block_frames])
                           for start in range(0, signal.shape[1], block_frames)], axis=1)


def test_loud_sine_never_passes_the_ceiling() -> None:
    limiter = PeakLimiter(SAMPLE_RATE)
    boosted = stereo_sine(10.0 ** (3.0 / 20.0))
    out = run_in_blocks(limiter, boosted, 512)
    assert np.abs(out).max() <= 10.0 ** (-1.0 / 20.0)
    assert int((np.abs(out) > 10.0 ** (-1.0 / 20.0)).sum()) == 0
    assert np.abs(out[:, SAMPLE_RATE // 2:]).max() > 0.85


def test_sudden_burst_after_silence_is_caught_by_the_lookahead() -> None:
    signal = np.zeros((2, SAMPLE_RATE), dtype=np.float32)
    signal[:, 20000:20400] = 3.0 * stereo_sine(1.0, seconds=400 / SAMPLE_RATE, frequency=1000.0)
    out = run_in_blocks(PeakLimiter(SAMPLE_RATE), signal, 512)
    assert np.abs(out).max() <= 10.0 ** (-1.0 / 20.0)


def test_signal_below_the_ceiling_comes_out_identical_but_delayed() -> None:
    limiter = PeakLimiter(SAMPLE_RATE)
    quiet = stereo_sine(10.0 ** (-12.0 / 20.0))
    out = run_in_blocks(limiter, quiet, 512)
    delay = limiter.delay_frames
    assert 0 < delay < SAMPLE_RATE * 0.005
    assert np.array_equal(out[:, delay:], quiet[:, :-delay])
    assert not out[:, :delay].any()


def test_gain_is_linked_between_channels() -> None:
    signal = np.zeros((2, 4800), dtype=np.float32)
    signal[0, :] = 2.0
    signal[1, :] = 0.1
    out = PeakLimiter(SAMPLE_RATE).process(signal)[:, -100:]
    assert np.allclose(out[1] / out[0], 0.05, rtol=1e-4)


def test_blocks_of_any_size_equal_one_block() -> None:
    boosted = stereo_sine(1.8, seconds=0.5)
    boosted[:, 5000:5200] *= 3.0
    whole = PeakLimiter(SAMPLE_RATE).process(boosted)
    for block_frames in (512, 1, 97, 5000):
        pieces = run_in_blocks(PeakLimiter(SAMPLE_RATE), boosted, block_frames)
        assert np.allclose(pieces, whole, atol=1e-6)


def test_blocks_longer_than_a_chunk_equal_one_block() -> None:
    boosted = stereo_sine(1.8, seconds=0.5)
    assert np.allclose(PeakLimiter(SAMPLE_RATE).process(boosted), run_in_blocks(PeakLimiter(SAMPLE_RATE), boosted, 512),
                       atol=1e-6)


def test_gain_comes_back_after_the_loud_part() -> None:
    signal = np.concatenate([stereo_sine(3.0, seconds=0.2), stereo_sine(0.25, seconds=1.0)], axis=1)
    out = run_in_blocks(PeakLimiter(SAMPLE_RATE), signal, 512)
    delay = PeakLimiter(SAMPLE_RATE).delay_frames
    assert np.allclose(out[:, -1000:], signal[:, -1000 - delay:-delay], atol=1e-6)


def test_flush_returns_the_audio_still_inside() -> None:
    limiter = PeakLimiter(SAMPLE_RATE)
    quiet = stereo_sine(0.1, seconds=0.1)
    out = np.concatenate([limiter.process(quiet), limiter.flush()], axis=1)
    assert out.shape[1] == quiet.shape[1] + limiter.delay_frames
    assert np.array_equal(out[:, limiter.delay_frames:], quiet)


def test_cost_per_callback_is_small(capsys) -> None:
    limiter = PeakLimiter(SAMPLE_RATE)
    block = stereo_sine(1.5, seconds=512 / SAMPLE_RATE)[:, :512].copy()
    for _ in range(200):
        limiter.process(block)
    durations = []
    for _ in range(2000):
        began = time.perf_counter()
        limiter.process(block)
        durations.append(time.perf_counter() - began)
    median_us = float(np.median(durations)) * 1e6
    p99_us = float(np.percentile(durations, 99)) * 1e6
    with capsys.disabled():
        print(f"\nlimiter, 512 frames: median {median_us:.0f} us, p99 {p99_us:.0f} us (block lasts 10667 us)")
    assert median_us < 1000


class LoudPipeline:
    """Stands in for a MixPipeline: a sine 3 dB above full scale, at the speed 1."""
    sample_rate = SAMPLE_RATE
    speed = 1.0

    def __init__(self) -> None:
        self._position = 0
        self._wave = stereo_sine(10.0 ** (3.0 / 20.0), seconds=2.0)

    def seek(self, frame: int) -> None:
        self._position = frame

    def read(self, frames: int) -> np.ndarray:
        block = self._wave[:, self._position:self._position + frames]
        self._position += block.shape[1]
        return block

    def media_frame(self) -> float:
        return float(self._position)


class MemoryTarget:
    def __init__(self) -> None:
        self.blocks: list[np.ndarray] = []

    def write(self, block: np.ndarray) -> None:
        self.blocks.append(block)


def test_offline_render_is_limited_and_keeps_its_length() -> None:
    from zapada.audio.mix_proxy import write_mix_range
    target = MemoryTarget()
    write_mix_range(LoudPipeline(), target, 0, 30000, lambda seconds: None)
    written = np.concatenate(target.blocks)
    assert written.shape == (30000, 2)
    assert np.abs(written).max() <= 10.0 ** (-1.0 / 20.0)
    assert np.abs(written).max() > 0.85
