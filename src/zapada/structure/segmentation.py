"""Section boundaries by novelty over the per-bar self-similarity (Foote, 2000), with our own algorithm.

The self-similarity matrix uses each bar's features stacked with the following ones (so a bar counts for the phrase
that starts in it, not just its sound). The novelty is the correlation of the diagonal with a checkerboard kernel
with a Gaussian window; the peaks are the boundaries, which always fall on a bar.
"""
from __future__ import annotations

import numpy as np
from scipy.signal import find_peaks

CONTEXT_BARS = 2
KERNEL_BARS = 8
MIN_SECTION_BARS = 4
# A peak counts if it exceeds the mean of the novelty by this many deviations.
PEAK_SIGMA = 0.5


def stack_context(features: np.ndarray, depth: int = CONTEXT_BARS) -> np.ndarray:
    """Each bar together with the `depth - 1` that follow it (repeating the last one at the end)."""
    padded = np.concatenate([features, np.repeat(features[-1:], depth - 1, axis=0)])
    return np.concatenate([padded[offset:offset + len(features)] for offset in range(depth)], axis=1)


def self_similarity(features: np.ndarray) -> np.ndarray:
    """Cosine similarity between the features with context of all pairs of bars."""
    stacked = stack_context(features)
    norms = np.maximum(np.linalg.norm(stacked, axis=1, keepdims=True), 1e-9)
    unit = stacked / norms
    return unit @ unit.T


def checkerboard_kernel(size: int) -> np.ndarray:
    """Checkerboard kernel of even side `size` with a Gaussian window: positive where both sides of the diagonal
    belong to the same block, negative where they cross."""
    half = size // 2
    axis = np.arange(-half, half) + 0.5
    sign = np.sign(axis)
    window = np.exp(-0.5 * (axis / (half / 2)) ** 2)
    return np.outer(sign, sign) * np.outer(window, window)


def novelty_curve(similarity: np.ndarray, kernel_bars: int = KERNEL_BARS) -> np.ndarray:
    """Novelty of each bar: how much the sound changes between the previous `kernel_bars / 2` and the following ones."""
    bar_count = len(similarity)
    half = kernel_bars // 2
    kernel = checkerboard_kernel(kernel_bars)
    padded = np.pad(similarity, half, mode="edge")
    curve = np.zeros(bar_count)
    for bar in range(bar_count):
        window = padded[bar:bar + kernel_bars, bar:bar + kernel_bars]
        curve[bar] = float((window * kernel).sum())
    return np.maximum(curve, 0.0)


def pick_boundaries(curve: np.ndarray, min_bars: int = MIN_SECTION_BARS, sigma: float = PEAK_SIGMA) -> list[int]:
    """Bar indices where a new section starts (without 0), no closer than `min_bars` to each other or to the
    extremes."""
    if len(curve) < 2 * min_bars:
        return []
    threshold = curve.mean() + sigma * curve.std()
    peaks, _ = find_peaks(curve, height=threshold, distance=min_bars)
    return [int(peak) for peak in peaks if min_bars <= peak <= len(curve) - min_bars]


def find_boundaries(features: np.ndarray) -> list[int]:
    """The bars where the sections start, including 0 and the total (`[0, ..., bar_count]`)."""
    bar_count = len(features)
    inner = pick_boundaries(novelty_curve(self_similarity(features)))
    return [0, *inner, bar_count]
