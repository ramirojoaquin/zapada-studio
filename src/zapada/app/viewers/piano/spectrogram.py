"""Tiles of the CQT spectrogram (analysis/cqt.json): lazy loading in the background and color."""
from __future__ import annotations

import json
import logging
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QRectF, Signal
from PySide6.QtGui import QImage

from zapada.app.ui.workers import KeyedTasks
from zapada.errors import CodedError
from zapada.formats import SPECTROGRAM_VERSION, check_format

logger = logging.getLogger(__name__)

MAX_CACHED_TILES = 6
COLOR_STOPS = (
    (0.00, (0, 0, 0)),
    (0.25, (45, 20, 90)),
    (0.55, (190, 60, 110)),
    (0.80, (250, 150, 40)),
    (1.00, (255, 245, 170)),
)


def build_color_table() -> np.ndarray:
    """Table of 256 RGBA colors: black (silence) to light yellow (maximum energy)."""
    positions = np.linspace(0.0, 1.0, 256)
    stops = np.array([stop for stop, _ in COLOR_STOPS])
    table = np.zeros((256, 4), dtype=np.uint8)
    for channel in range(3):
        values = np.array([color[channel] for _, color in COLOR_STOPS], dtype=np.float64)
        table[:, channel] = np.interp(positions, stops, values).astype(np.uint8)
    table[:, 3] = 255
    return table


COLOR_TABLE = build_color_table()


@dataclass(frozen=True)
class TilePlacement:
    index: int
    target: tuple[float, float, float, float]
    uv: tuple[float, float, float, float]


@dataclass(frozen=True)
class FallingTile:
    """A tile in the falling notes view: one rectangle per frequency bin (screen column) showing the row of the bin
    along the transposed tile (time runs vertically)."""

    index: int
    rects: np.ndarray
    uvs: np.ndarray


@dataclass(frozen=True)
class SpectrogramInfo:
    duration: float
    pixels_per_second: float
    tile_seconds: float
    tiles: tuple[str, ...]
    min_pitch: int = 21
    max_pitch: int = 108
    bins_per_semitone: int = 3


def read_spectrogram_info(path: Path) -> SpectrogramInfo:
    document = json.loads(path.read_text(encoding="utf-8"))
    check_format(document, SPECTROGRAM_VERSION, path)
    return SpectrogramInfo(
        duration=float(document["duration"]),
        pixels_per_second=float(document["pixelsPerSecond"]),
        tile_seconds=float(document["tileSeconds"]),
        tiles=tuple(document["tiles"]),
        min_pitch=int(document.get("minPitch", 21)),
        max_pitch=int(document.get("maxPitch", 108)),
        bins_per_semitone=int(document.get("binsPerSemitone", 3)),
    )


def colorize_gray_image(gray: QImage) -> QImage:
    """Applies the color map to a grayscale image."""
    converted = gray.convertToFormat(QImage.Format.Format_Grayscale8)
    height, width = converted.height(), converted.width()
    raw = np.frombuffer(converted.constBits(), dtype=np.uint8, count=converted.bytesPerLine() * height)
    pixels = raw.reshape(height, converted.bytesPerLine())[:, :width]
    colored = np.ascontiguousarray(COLOR_TABLE[pixels])
    return QImage(colored.data, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()


def read_tile_image(path: Path) -> QImage:
    """Reads and colors a tile; runs in a worker thread (QImage can be used outside the interface thread)."""
    gray = QImage(str(path))
    if gray.isNull():
        raise ValueError(f"Could not load the tile {path}")
    return colorize_gray_image(gray)


class SpectrogramTiles(QObject):
    """CQT tiles aligned in time; the height of each one covers the 88 keys (21 to 108).

    A tile not in memory is asked from a worker thread and `tile_loaded` says when it arrives; meanwhile it is not
    drawn. The tile after the visible ones is also asked ahead, so the advance does not wait for it."""

    tile_loaded = Signal(int)

    def __init__(self, directory: Path, info: SpectrogramInfo) -> None:
        super().__init__()
        self.directory = directory
        self.info = info
        self._cache: OrderedDict[int, QImage | None] = OrderedDict()
        self.tasks = KeyedTasks("load a spectrogram tile", self)
        self.tasks.finished.connect(self._on_tile_read)
        self.tasks.failed.connect(self._on_tile_failed)

    @classmethod
    def load(cls, directory: Path) -> SpectrogramTiles | None:
        """None if there is no analysis yet; a broken cqt.json, or one of an older format (its step shows as outdated),
        is logged and treated as missing."""
        index = directory / "cqt.json"
        if not index.is_file():
            return None
        try:
            return cls(directory, read_spectrogram_info(index))
        except (OSError, ValueError, KeyError, TypeError, CodedError) as error:
            logger.error("Could not read %s: %s", index, error)
            return None

    def tile_image(self, index: int) -> QImage | None:
        """The tile if already in memory; if not, it asks for it in the background and returns None."""
        if index in self._cache:
            self._cache.move_to_end(index)
            return self._cache[index]
        self.request_tile(index)
        return None

    def request_tile(self, index: int) -> None:
        if 0 <= index < len(self.info.tiles) and index not in self._cache:
            self.tasks.submit(index, read_tile_image, self.directory / self.info.tiles[index])

    def cancel(self) -> None:
        """Drops the pending reads (for example when the analysis is replaced)."""
        self.tasks.cancel_all()

    def _store(self, index: int, image: QImage | None) -> None:
        self._cache[index] = image
        while len(self._cache) > MAX_CACHED_TILES:
            self._cache.popitem(last=False)

    def _on_tile_read(self, index: int, image: QImage) -> None:
        self._store(index, image)
        self.tile_loaded.emit(index)

    def _on_tile_failed(self, index: int, message: str) -> None:
        """The failure is already in the worker thread log; it is remembered so it is not retried on every frame."""
        logger.error("Spectrogram tile %s not drawn: %s", index, message)
        self._store(index, None)

    def visible_tile_indexes(self, start: float, end: float) -> range:
        first = max(0, int(start // self.info.tile_seconds))
        last = min(len(self.info.tiles) - 1, int(end // self.info.tile_seconds))
        return range(first, last + 1)

    def placements(self, plot: QRectF, window_start: float, window_end: float,
                   semitone_offset: int = 0) -> list[TilePlacement]:
        """Where each visible loaded tile goes: x in video seconds, y covers the whole height of the area (88 keys)
        shifted `semitone_offset` semitones up (transposition; the drawer clips to the area); texture coordinates
        from 0 to 1 of the visible part."""
        semitone_height = plot.height() / (self.info.max_pitch - self.info.min_pitch + 1)
        seconds_to_x = plot.width() / (window_end - window_start)
        placed: list[TilePlacement] = []
        visible = self.visible_tile_indexes(window_start, window_end)
        for index in visible:
            image = self.tile_image(index)
            if image is None:
                continue
            tile_start = index * self.info.tile_seconds
            tile_end = tile_start + image.width() / self.info.pixels_per_second
            visible_start = max(window_start, tile_start)
            visible_end = min(window_end, tile_end)
            if visible_end <= visible_start:
                continue
            u0 = (visible_start - tile_start) * self.info.pixels_per_second / image.width()
            u1 = (visible_end - tile_start) * self.info.pixels_per_second / image.width()
            target = (plot.left() + (visible_start - window_start) * seconds_to_x,
                      plot.top() - semitone_offset * semitone_height,
                      (visible_end - visible_start) * seconds_to_x, plot.height())
            placed.append(TilePlacement(index, target, (u0, 0.0, u1, 1.0)))
        self.request_tile(visible.stop)
        return placed


def key_centers(left_edges: np.ndarray, right_edges: np.ndarray) -> np.ndarray:
    """Center x of each key (from the lowest to the highest), plus a virtual one on each side spaced like the
    neighbor key, so the half key bins at the ends also have somewhere to go."""
    centers = (np.asarray(left_edges, dtype=np.float64) + np.asarray(right_edges, dtype=np.float64)) / 2
    return np.concatenate([[2 * centers[0] - centers[1]], centers, [2 * centers[-1] - centers[-2]]])


def bin_pitches(info: SpectrogramInfo) -> np.ndarray:
    """Pitch (MIDI, fractional) of the center of each bin, from the lowest to the highest: the same computation as
    the linear stretch of the piano roll, where the row of a note is centered on its pitch."""
    count = (info.max_pitch - info.min_pitch + 1) * info.bins_per_semitone
    return info.min_pitch + (np.arange(count) + 0.5) / info.bins_per_semitone - 0.5


def bin_columns(info: SpectrogramInfo, centers: np.ndarray, width: float,
                semitone_offset: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """Left and right x of each bin, clipped to [0, width]: the edge of a bin sits halfway to its pitch neighbors and
    turns into x by interpolating between key centers, so it respects the different width of white and black keys and
    the geometry (full, aligned with the video or manual) of the notes. `centers` comes from `key_centers`, with a
    virtual entry before min_pitch and another after max_pitch. `semitone_offset` transposes: each bin is placed
    where the key `semitone_offset` semitones higher is, and those leaving the keyboard get no width (np.interp pins
    them to the end)."""
    pitches = np.arange(info.min_pitch - 1, info.max_pitch + 2, dtype=np.float64)
    half_bin = 0.5 / info.bins_per_semitone
    around = bin_pitches(info) + semitone_offset
    left = np.interp(around - half_bin, pitches, centers)
    right = np.interp(around + half_bin, pitches, centers)
    return np.clip(left, 0.0, width), np.clip(right, 0.0, width)


def time_to_y(seconds: float, now: float, height: float, lookahead: float) -> float:
    """The future on top, the present at the bottom edge (where the keyboard rests)."""
    return height - (seconds - now) * height / lookahead


def falling_tiles(info: SpectrogramInfo, tile_widths: dict[int, int], left: np.ndarray, right: np.ndarray,
                  now: float, height: float, lookahead: float) -> list[FallingTile]:
    """Rectangles and texture coordinates (to draw them transposed) of the loaded tiles that fall in the window [now,
    now + lookahead]. `tile_widths` gives the pixel width of each tile in memory."""
    keep = right > left
    bin_count = len(left)
    rows_from_bottom = np.arange(bin_count)
    bin_top = (bin_count - 1 - rows_from_bottom) / bin_count
    bin_bottom = (bin_count - rows_from_bottom) / bin_count
    placed: list[FallingTile] = []
    for index, tile_width in tile_widths.items():
        tile_start = index * info.tile_seconds
        start = max(tile_start, now)
        end = min(tile_start + tile_width / info.pixels_per_second, now + lookahead)
        if end <= start:
            continue
        y_top = time_to_y(end, now, height, lookahead)
        y_bottom = time_to_y(start, now, height, lookahead)
        u_top = (end - tile_start) * info.pixels_per_second / tile_width
        u_bottom = (start - tile_start) * info.pixels_per_second / tile_width
        rects = np.stack([left, np.full(bin_count, y_top), right - left, np.full(bin_count, y_bottom - y_top)], axis=1)
        uvs = np.stack([bin_top, np.full(bin_count, u_top), bin_bottom, np.full(bin_count, u_bottom)], axis=1)
        placed.append(FallingTile(index, rects[keep], uvs[keep]))
    return placed
