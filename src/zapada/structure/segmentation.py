"""Límites de sección por novedad sobre la autosimilitud por compás (Foote, 2000), con un algoritmo propio.

La matriz de autosimilitud usa los rasgos de cada compás apilados con los siguientes (así un compás vale por la frase
que empieza en él, no solo por su sonido). La novedad es la correlación de la diagonal con un núcleo de tablero de
ajedrez con ventana gaussiana; los picos son los límites, que caen siempre en un compás.
"""
from __future__ import annotations

import numpy as np
from scipy.signal import find_peaks

CONTEXT_BARS = 2
KERNEL_BARS = 8
MIN_SECTION_BARS = 4
# Un pico cuenta si supera la media de la novedad en esta cantidad de desvíos.
PEAK_SIGMA = 0.5


def stack_context(features: np.ndarray, depth: int = CONTEXT_BARS) -> np.ndarray:
    """Cada compás junto a los `depth - 1` que le siguen (repitiendo el último al final)."""
    padded = np.concatenate([features, np.repeat(features[-1:], depth - 1, axis=0)])
    return np.concatenate([padded[offset:offset + len(features)] for offset in range(depth)], axis=1)


def self_similarity(features: np.ndarray) -> np.ndarray:
    """Similitud coseno entre los rasgos con contexto de todos los pares de compases."""
    stacked = stack_context(features)
    norms = np.maximum(np.linalg.norm(stacked, axis=1, keepdims=True), 1e-9)
    unit = stacked / norms
    return unit @ unit.T


def checkerboard_kernel(size: int) -> np.ndarray:
    """Núcleo de tablero de ajedrez de lado par `size` con ventana gaussiana: positivo donde ambos lados de la
    diagonal son del mismo bloque, negativo donde cruzan."""
    half = size // 2
    axis = np.arange(-half, half) + 0.5
    sign = np.sign(axis)
    window = np.exp(-0.5 * (axis / (half / 2)) ** 2)
    return np.outer(sign, sign) * np.outer(window, window)


def novelty_curve(similarity: np.ndarray, kernel_bars: int = KERNEL_BARS) -> np.ndarray:
    """Novedad de cada compás: cuánto cambia el sonido entre los `kernel_bars / 2` anteriores y los siguientes."""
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
    """Índices de compás donde empieza una sección nueva (sin el 0), a no menos de `min_bars` entre sí ni de los
    extremos."""
    if len(curve) < 2 * min_bars:
        return []
    threshold = curve.mean() + sigma * curve.std()
    peaks, _ = find_peaks(curve, height=threshold, distance=min_bars)
    return [int(peak) for peak in peaks if min_bars <= peak <= len(curve) - min_bars]


def find_boundaries(features: np.ndarray) -> list[int]:
    """Los compases donde empiezan las secciones, el 0 y el total incluidos (`[0, ..., bar_count]`)."""
    bar_count = len(features)
    inner = pick_boundaries(novelty_curve(self_similarity(features)))
    return [0, *inner, bar_count]
