"""Output peak limiter of the mixer: a lookahead brickwall limiter that is transparent below its ceiling.

Without Qt or a device. The live output (`MixOutput`) and the offline renders (`write_mix_range`: audio export, video
export and Optimize proxy) use this single implementation, so they sound the same.

How it works, per block and vectorized (no loop over samples):
1. The peak of the two channels together (the gain is stereo-linked, so the image does not move) gives the gain
   reduction each sample needs to stay at the ceiling.
2. A peak envelope with exponential release (`RELEASE_SECONDS`) holds that reduction and lets it go slowly. It is
   computed as `a^n * cummax(r / a^n)`, which is the recursion `max(r[n], e[n-1] * a)` without a Python loop.
3. A sliding maximum and then a moving average, both as long as the lookahead, turn the instant attack into a smooth
   ramp that reaches the full reduction exactly at the peak sample, which the audio reaches `delay_frames` later.
Below the ceiling the reduction is exactly 0, so the signal comes out bit-identical, delayed by `delay_frames`
(about 2 ms). The state (delayed audio and the two envelopes' history) crosses block boundaries, so processing in
blocks of any size equals processing in one."""
from __future__ import annotations

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

CEILING_DB = -1.0
LOOKAHEAD_SECONDS = 0.002
RELEASE_SECONDS = 0.075
# The ceiling the maths aims at is a hair lower, so float32 rounding never lands above the nominal one.
CEILING_MARGIN = 1.0 - 1e-6
# Longest stretch processed at once: it bounds the growth of 1 / a^n in the release envelope.
CHUNK_FRAMES = 4096
SILENT_REDUCTION = 1e-6


class PeakLimiter:
    def __init__(self, sample_rate: int, channels: int = 2, ceiling_db: float = CEILING_DB) -> None:
        self.ceiling = 10.0 ** (ceiling_db / 20.0) * CEILING_MARGIN
        self._window = max(2, round(LOOKAHEAD_SECONDS * sample_rate))
        self.delay_frames = self._window - 1
        self.delay_seconds = self.delay_frames / sample_rate
        self._release = float(np.exp(-1.0 / (RELEASE_SECONDS * sample_rate)))
        self._release_powers = self._release ** np.arange(CHUNK_FRAMES)
        self._channels = channels
        self.reset()

    def reset(self) -> None:
        """Forgets the audio still inside and the gain reduction."""
        self._audio_tail = np.zeros((self._channels, self.delay_frames), dtype=np.float32)
        self._reduction_tail = np.zeros(self._window - 1)
        self._held_tail = np.zeros(self._window - 1)
        self._envelope = 0.0

    def process(self, block: np.ndarray) -> np.ndarray:
        """Limits `block` (channels, frames) and returns the same number of frames, delayed by `delay_frames`."""
        frames = block.shape[1]
        if frames <= CHUNK_FRAMES:
            return self._process_chunk(block)
        out = np.empty_like(block)
        for start in range(0, frames, CHUNK_FRAMES):
            out[:, start:start + CHUNK_FRAMES] = self._process_chunk(block[:, start:start + CHUNK_FRAMES])
        return out

    def flush(self) -> np.ndarray:
        """The audio still inside, as if silence followed (at the end of a render)."""
        return self.process(np.zeros((self._channels, self.delay_frames), dtype=np.float32))

    def _process_chunk(self, block: np.ndarray) -> np.ndarray:
        frames = block.shape[1]
        peak = np.abs(block).max(axis=0)
        needed = np.zeros(frames)
        is_over = peak > self.ceiling
        needed[is_over] = 1.0 - self.ceiling / peak[is_over]
        needed[0] = max(needed[0], self._envelope * self._release)
        powers = self._release_powers[:frames]
        envelope = np.maximum.accumulate(needed / powers) * powers
        envelope[envelope < SILENT_REDUCTION] = 0.0
        self._envelope = float(envelope[-1])
        history = np.concatenate((self._reduction_tail, envelope))
        held = sliding_window_view(history, self._window).max(axis=1)
        self._reduction_tail = history[-(self._window - 1):]
        smooth_input = np.concatenate((self._held_tail, held))
        sums = np.cumsum(np.concatenate(([0.0], smooth_input)))
        reduction = (sums[self._window:] - sums[:-self._window]) / self._window
        self._held_tail = smooth_input[-(self._window - 1):]
        delayed = np.concatenate((self._audio_tail, block), axis=1)
        self._audio_tail = delayed[:, frames:]
        return delayed[:, :frames] * (1.0 - reduction).astype(np.float32)
