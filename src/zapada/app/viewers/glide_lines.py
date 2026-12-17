"""Glide lines: the real pitch curve of a glide (zapada.transcription.glides) drawn as a thin line that joins the note
it leaves with the one it reaches, with the ink and the thickness of the voice viewer's pitch curve, so a curve means
the same in every viewer."""
from __future__ import annotations

from collections.abc import Callable

import numpy as np
from PySide6.QtCore import QRectF

from zapada.app.ui import theme
from zapada.app.ui.gpu import QuadBatch, clip_rects, premultiplied
from zapada.transcription.glides import GlidePaths

CURVE_THICKNESS = 2.0


def segment_rects(xs: np.ndarray, ys: np.ndarray, thickness: float, is_drawn: np.ndarray | None = None,
                  is_vertical: bool = False) -> np.ndarray:
    """A thin rectangle for each span between 2 points (i and i + 1) that `is_drawn` marks (all by default). Time runs
    along x, or along y when `is_vertical` (a falling roll), and the thickness goes across it."""
    if is_drawn is None:
        is_drawn = np.ones(max(0, len(xs) - 1), dtype=bool)
    x0, x1 = xs[:-1][is_drawn], xs[1:][is_drawn]
    y0, y1 = ys[:-1][is_drawn], ys[1:][is_drawn]
    if is_vertical:
        return np.column_stack([np.minimum(x0, x1) - thickness / 2, np.minimum(y0, y1), np.abs(x1 - x0) + thickness,
                                np.maximum(np.abs(y1 - y0), 1.0)])
    return np.column_stack([np.minimum(x0, x1), np.minimum(y0, y1) - thickness / 2,
                            np.maximum(np.abs(x1 - x0), 1.0), np.abs(y1 - y0) + thickness])


def densify(xs: np.ndarray, ys: np.ndarray, spacing: float = 1.0) -> tuple[np.ndarray, np.ndarray]:
    """The same polyline with points at most `spacing` pixels apart, so its spans (rectangles) read as a line and not
    as a staircase where it is steep."""
    if len(xs) < 2:
        return xs, ys
    reach = np.maximum(np.abs(np.diff(xs)), np.abs(np.diff(ys)))
    counts = np.maximum(1, np.ceil(reach / spacing)).astype(np.int64)
    firsts = np.repeat(np.cumsum(counts) - counts, counts)
    positions = np.repeat(np.arange(len(counts)), counts) + (np.arange(int(counts.sum())) - firsts) / np.repeat(
        counts, counts)
    positions = np.append(positions, len(xs) - 1)
    steps = np.arange(len(xs))
    return np.interp(positions, steps, xs), np.interp(positions, steps, ys)


def glide_rects(glides: GlidePaths, window_start: float, window_end: float,
                to_point: Callable[[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]],
                is_vertical: bool = False) -> np.ndarray:
    """The spans of the glides in the window; `to_point` turns times and pitches (with decimals) into x and y."""
    rects = [segment_rects(*densify(*to_point(times, pitches)), CURVE_THICKNESS, is_vertical=is_vertical)
             for times, pitches in glides.visible(window_start, window_end)]
    return np.concatenate(rects) if rects else np.zeros((0, 4))


def add_glide_lines(batch: QuadBatch, rects: np.ndarray, clip: QRectF) -> None:
    """The glide spans clipped to `clip`, in the ink of the pitch curve."""
    if not len(rects):
        return
    clipped, _uvs, _keep = clip_rects(rects, None, clip)
    if len(clipped):
        batch.add_shapes(clipped, premultiplied(theme.PITCH_CURVE), radius=CURVE_THICKNESS / 2)
