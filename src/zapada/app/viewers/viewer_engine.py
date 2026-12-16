"""Viewer engine: each viewer is a scene drawn on screen (its widget, QRhi or QPainter) and also offscreen, frame by
frame, with QPainter on a QImage and given a time, without a window (the video export uses it that way).

The GPU scenes (keyboard, falling notes, roll, tablature) build a `QuadBatch` per frame; offscreen `paint_quads` draws
that same batch with QPainter following the math of shaders/quad.frag, so what is exported comes from the same code as
what is seen. Each offscreen scene is its own instance, with its own clock stopped at the asked time: it does not touch
the window widgets or their clock, and two calls at the same time give the same image.

`ViewerFrame` is what a viewer knows how to draw in a rectangle for a given time; `render_frame` builds the image of
a viewer and `render_stage_frame` that of the stage (1 or 2 stacked viewers with the splitter proportion).
"""
from __future__ import annotations

from typing import Protocol

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter, QPen, QTransform

from zapada.app.ui import theme
from zapada.app.ui.gpu import (
    COLOR0,
    COLOR1,
    COLOR2,
    LAYER_FORMAT,
    MODE,
    MODE_IMAGE,
    MODE_IMAGE_TRANSPOSED,
    MODE_MASK,
    MODE_RING,
    RECT,
    SHAPE,
    UV,
    ImageSink,
    QuadBatch,
)
from zapada.app.viewers.roll_lane import RollLane
from zapada.audio.playback_clock import PlaybackClock

FRAME_FORMAT = QImage.Format.Format_ARGB32_Premultiplied


class ViewerFrame(Protocol):
    """A viewer drawable offscreen: paints in `rect` what would be seen at instant `seconds`."""

    def paint_frame(self, painter: QPainter, rect: QRectF, seconds: float) -> None: ...


def color_from_premultiplied(values: np.ndarray) -> QColor:
    """A color of an instance (premultiplied floats) as an unpremultiplied QColor."""
    alpha = float(min(max(values[3], 0.0), 1.0))
    if alpha <= 0.0:
        return QColor(0, 0, 0, 0)
    red, green, blue = (float(min(max(component / alpha, 0.0), 1.0)) for component in values[:3])
    return QColor.fromRgbF(red, green, blue, alpha)


def shape_brush(row: np.ndarray) -> QBrush:
    """Fill of a shape: flat, or the vertical gradient of up to 3 stops of the shader (rows y0, y1, middle)."""
    first, middle_color, last = row[COLOR0], row[COLOR1], row[COLOR2]
    if np.array_equal(first, middle_color) and np.array_equal(middle_color, last):
        return QBrush(color_from_premultiplied(first))
    y0, y1, middle = float(row[SHAPE][0]), float(row[SHAPE][1]), float(row[SHAPE][2])
    gradient = QLinearGradient(QPointF(0.0, y0), QPointF(0.0, y1 if y1 != y0 else y0 + 1e-3))
    if middle <= 0.0:
        gradient.setColorAt(0.0, color_from_premultiplied(middle_color))
        gradient.setColorAt(1.0, color_from_premultiplied(last))
    else:
        gradient.setColorAt(0.0, color_from_premultiplied(first))
        gradient.setColorAt(min(middle, 1.0), color_from_premultiplied(middle_color))
        if middle < 1.0:
            gradient.setColorAt(1.0, color_from_premultiplied(last))
    return QBrush(gradient)


class QuadPainter:
    """Draws a `QuadBatch` with QPainter. Keeps between frames the transposed versions and the per channel masks of
    the images that did not change (recognized by their `cacheKey`)."""

    def __init__(self) -> None:
        self._transposed: dict[str, tuple[int, QImage]] = {}
        self._masks: dict[tuple[str, int], tuple[int, QImage]] = {}

    def paint(self, painter: QPainter, batch: QuadBatch, images: dict[str, QImage]) -> None:
        instances = batch.instances()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setPen(Qt.PenStyle.NoPen)
        for key, first, count in batch.runs():
            for row in instances[first:first + count]:
                mode = float(row[MODE])
                if mode < MODE_MASK - 0.5:
                    self._paint_shape(painter, row)
                elif mode > MODE_RING - 0.5:
                    self._paint_ring(painter, row)
                elif mode < MODE_IMAGE - 0.5:
                    self._paint_mask(painter, row, key, images[key], round(mode - MODE_MASK))
                else:
                    self._paint_image(painter, row, key, images[key], mode > MODE_IMAGE_TRANSPOSED - 0.5)
        painter.restore()

    @staticmethod
    def _paint_shape(painter: QPainter, row: np.ndarray) -> None:
        x, y, width, height = (float(value) for value in row[RECT])
        if width <= 0 or height <= 0:
            return
        rect = QRectF(x, y, width, height)
        brush = shape_brush(row)
        radius = min(float(row[SHAPE][3]), width / 2, height / 2)
        if radius > 0:
            painter.setBrush(brush)
            painter.drawRoundedRect(rect, radius, radius)
        else:
            painter.fillRect(rect, brush)

    @staticmethod
    def _paint_ring(painter: QPainter, row: np.ndarray) -> None:
        x, y, width, height = (float(value) for value in row[RECT])
        limit = min(width, height) / 2
        if limit <= 0:
            return
        stroke = min(float(row[SHAPE][3]), limit)
        radius = min(float(row[SHAPE][0]), limit) - stroke / 2
        painter.setPen(QPen(color_from_premultiplied(row[COLOR0]), stroke))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(x + stroke / 2, y + stroke / 2, width - stroke, height - stroke), radius, radius)
        painter.setPen(Qt.PenStyle.NoPen)

    @staticmethod
    def _source_rect(row: np.ndarray, image: QImage) -> QRectF:
        u0, v0, u1, v1 = (float(value) for value in row[UV])
        width, height = image.width(), image.height()
        return QRectF(u0 * width, v0 * height, (u1 - u0) * width, (v1 - v0) * height)

    def _paint_image(self, painter: QPainter, row: np.ndarray, key: str, image: QImage, is_transposed: bool) -> None:
        x, y, width, height = (float(value) for value in row[RECT])
        if width <= 0 or height <= 0 or image.isNull():
            return
        if is_transposed:
            image = self._transposed_image(key, image)
        painter.setOpacity(float(row[COLOR0][3]))
        painter.drawImage(QRectF(x, y, width, height), image, self._source_rect(row, image))
        painter.setOpacity(1.0)

    def _transposed_image(self, key: str, image: QImage) -> QImage:
        """The image turned as the transposed mode of the shader reads it: the screen x runs along its rows."""
        cached = self._transposed.get(key)
        if cached is None or cached[0] != image.cacheKey():
            transposed = image.transformed(QTransform(0.0, 1.0, 1.0, 0.0, 0.0, 0.0))
            transposed.setDevicePixelRatio(1.0)
            cached = (image.cacheKey(), transposed)
            self._transposed[key] = cached
        return cached[1]

    def _mask_image(self, key: str, image: QImage, channel: int) -> QImage:
        """A mask channel as a coverage image (white, with alpha equal to the channel)."""
        cached = self._masks.get((key, channel))
        if cached is None or cached[0] != image.cacheKey():
            converted = image.convertToFormat(QImage.Format.Format_RGBA8888)
            raw = np.frombuffer(converted.constBits(), dtype=np.uint8,
                                count=converted.bytesPerLine() * converted.height())
            pixels = raw.reshape(converted.height(), converted.bytesPerLine())[:, :converted.width() * 4]
            coverage = pixels.reshape(converted.height(), converted.width(), 4)[..., channel]
            mask = np.ascontiguousarray(np.repeat(coverage[..., None], 4, axis=2))
            built = QImage(mask.data, converted.width(), converted.height(), converted.width() * 4,
                           QImage.Format.Format_RGBA8888_Premultiplied).copy()
            cached = (image.cacheKey(), built)
            self._masks[(key, channel)] = cached
        return cached[1]

    def _paint_mask(self, painter: QPainter, row: np.ndarray, key: str, image: QImage, channel: int) -> None:
        """Shape clipped by a mask channel and painted with the gradient: the gradient is painted in an image the
        size of the rectangle and only the mask coverage is kept."""
        x, y, width, height = (float(value) for value in row[RECT])
        if width <= 0 or height <= 0:
            return
        ratio = painter.device().devicePixelRatioF() if painter.device() is not None else 1.0
        layer = QImage(max(1, int(np.ceil(width * ratio))), max(1, int(np.ceil(height * ratio))), LAYER_FORMAT)
        layer.setDevicePixelRatio(ratio)
        layer.fill(0)
        layer_painter = QPainter(layer)
        layer_painter.translate(-x, -y)
        layer_painter.fillRect(QRectF(x, y, width, height), shape_brush(row))
        layer_painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        mask = self._mask_image(key, image, channel)
        layer_painter.drawImage(QRectF(x, y, width, height), mask, self._source_rect(row, mask))
        layer_painter.end()
        painter.drawImage(QRectF(x, y, width, height), layer)


class OffscreenImages:
    """Acts as QuadRenderer for an offscreen scene: it keeps the images it registers."""

    def __init__(self) -> None:
        self.images: dict[str, QImage] = {}

    def set_image(self, key: str, image: QImage, _version: object) -> None:
        self.images[key] = image

    def discard_image(self, key: str) -> None:
        self.images.pop(key, None)


class RollLaneScene:
    """What the scenes that can show their notes in the roll of `roll_lane.RollLane` share: "" is the
    viewer's own lane (grid, tablature, notes or 88 key piano roll with its layers) and Scroll or Falling, the roll
    of the other viewers. The scene creates `roll_lane` and `notes_mode` and uses update() of the surface drawing it."""

    roll_lane: RollLane
    notes_mode: str

    def set_notes_mode(self, mode: str) -> None:
        self.notes_mode = mode
        if mode:
            self.roll_lane.set_mode(mode)
        self.update()

    def roll_rect(self) -> QRectF | None:
        """Where the roll is drawn, or None if the scene shows none now."""
        raise NotImplementedError

    def set_measure_times(self, times) -> None:
        """The start of each bar of the work, for the bar and beat grid of the roll."""
        self.roll_lane.set_measure_times(times)
        self.update()

    def set_roll_help(self, is_shown: bool) -> None:
        """Shows or hides the first time hint of the roll."""
        self.roll_lane.show_help = is_shown
        self.update()

    def hover_text_at(self, x: float, y: float) -> str:
        """The tooltip of the roll note under (x, y): empty outside the roll, between notes or without the roll."""
        rect = self.roll_rect() if self.notes_mode else None
        if rect is None:
            return ""
        position = self.roll_lane.note_at_point(x, y, rect, self.clock.now(), self.window_seconds)
        return self.roll_lane.tooltip_text(position) if position >= 0 else ""


class OffscreenSurface:
    """Surface of an offscreen scene: the size and density of the asked frame and its own clock stopped at the time
    of the frame. It imitates the part of QWidget the scenes use."""

    def _init_offscreen(self) -> None:
        self.offscreen_clock = PlaybackClock()
        self._offscreen_width = 1
        self._offscreen_height = 1
        self._offscreen_ratio = 1.0

    def width(self) -> int:
        return self._offscreen_width

    def height(self) -> int:
        return self._offscreen_height

    def devicePixelRatioF(self) -> float:
        return self._offscreen_ratio

    def update(self) -> None:
        """Offscreen there is nothing to repaint: each frame is drawn when it is asked for."""

    def data_changed(self) -> None:
        """Offscreen a drawing error is raised to the caller, so there is no error state to leave."""

    def place_offscreen(self, width: int, height: int, ratio: float, seconds: float) -> None:
        """Sets the size, the density and the time of the next frame."""
        size = (max(1, width), max(1, height), ratio)
        if size != (self._offscreen_width, self._offscreen_height, self._offscreen_ratio):
            self._offscreen_width, self._offscreen_height, self._offscreen_ratio = size
            self.offscreen_resized()
        self.offscreen_clock.jump(max(0.0, seconds))

    def offscreen_resized(self) -> None:
        """The scene redoes what depends on the size (the keys, for example)."""


class OffscreenScene(Protocol):
    """A GPU scene that can be drawn offscreen: an `OffscreenSurface` with its `paint_scene`."""

    def place_offscreen(self, width: int, height: int, ratio: float, seconds: float) -> None: ...

    def paint_scene(self, batch: QuadBatch, renderer: ImageSink) -> None: ...


class QuadFrame:
    """Offscreen viewer made with a GPU scene (`OffscreenSurface` and `paint_scene`)."""

    def __init__(self, scene: OffscreenScene) -> None:
        self.scene = scene
        self.images = OffscreenImages()
        self.painter = QuadPainter()

    def paint_frame(self, painter: QPainter, rect: QRectF, seconds: float) -> None:
        ratio = painter.device().devicePixelRatioF() if painter.device() is not None else 1.0
        self.scene.place_offscreen(round(rect.width()), round(rect.height()), ratio, seconds)
        batch = QuadBatch()
        self.scene.paint_scene(batch, self.images)
        painter.save()
        painter.setClipRect(rect)
        painter.translate(rect.topLeft())
        painter.fillRect(QRectF(0, 0, rect.width(), rect.height()), self.scene.clear_color())
        self.painter.paint(painter, batch, self.images.images)
        painter.restore()


class SplitFrame:
    """Several offscreen viewers sharing a frame with relative sizes: stacked from top to bottom (the piano: notes and
    keyboard) or side by side from left to right (the voice roll with its karaoke)."""

    def __init__(self, frames: list[ViewerFrame], weights: list[float], is_vertical: bool) -> None:
        if not frames or len(frames) != len(weights) or sum(weights) <= 0:
            raise ValueError("each viewer of a split frame needs its weight and one of them must be positive")
        self.frames = frames
        self.weights = weights
        self.is_vertical = is_vertical

    def paint_frame(self, painter: QPainter, rect: QRectF, seconds: float) -> None:
        for frame, part in zip(self.frames, split_rects(rect, self.weights, self.is_vertical), strict=True):
            if min(part.width(), part.height()) >= 1:
                frame.paint_frame(painter, part, seconds)


def split_rects(rect: QRectF, weights: list[float], is_vertical: bool) -> list[QRectF]:
    """Rectangles with sizes proportional to the weights, from top to bottom or from left to right, in whole pixels
    and without gaps."""
    total = float(sum(weights))
    start = rect.top() if is_vertical else rect.left()
    length = rect.height() if is_vertical else rect.width()
    rects = []
    begin = start
    accumulated = 0.0
    for weight in weights:
        accumulated += weight
        end = start + round(length * accumulated / total)
        rects.append(QRectF(rect.left(), begin, rect.width(), end - begin) if is_vertical
                     else QRectF(begin, rect.top(), end - begin, rect.height()))
        begin = end
    return rects


def new_frame_image(width: int, height: int, ratio: float = 1.0, background: QColor | None = None) -> QImage:
    image = QImage(max(1, round(width * ratio)), max(1, round(height * ratio)), FRAME_FORMAT)
    image.setDevicePixelRatio(ratio)
    image.fill(background if background is not None else theme.BACKGROUND)
    return image


def render_frame(frame: ViewerFrame, width: int, height: int, seconds: float, ratio: float = 1.0,
                 background: QColor | None = None) -> QImage:
    """The frame of a viewer at instant `seconds`, `width` x `height` logical pixels."""
    image = new_frame_image(width, height, ratio, background)
    painter = QPainter(image)
    frame.paint_frame(painter, QRectF(0, 0, width, height), seconds)
    painter.end()
    return image

