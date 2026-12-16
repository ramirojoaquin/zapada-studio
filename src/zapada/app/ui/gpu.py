"""GPU drawing with QRhi: every viewer builds a list of quads per frame (`QuadBatch`, plain numpy that is tested
without a GPU) and `QuadRenderer` draws it with a single pair of instanced shaders (shaders/quad.*).

The fixed parts (resting keys, lanes, rows) are still painted with QPainter, but into an image that is uploaded as a
texture only when it changes; per frame only a few kilobytes of instances travel to the GPU.

The whole window uses the same QRhi API: OpenGL, because mpv's render API only exists for OpenGL (on Windows too, over
WGL). Without a graphics platform (tests with QT_QPA_PLATFORM=offscreen) the null API runs the same path without
drawing.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np
from PySide6.QtCore import QCoreApplication, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QPainter,
    QRhi,
    QRhiBuffer,
    QRhiCommandBuffer,
    QRhiDepthStencilClearValue,
    QRhiGraphicsPipeline,
    QRhiSampler,
    QRhiShaderResourceBinding,
    QRhiShaderStage,
    QRhiTexture,
    QRhiVertexInputAttribute,
    QRhiVertexInputBinding,
    QRhiVertexInputLayout,
    QRhiViewport,
    QShader,
)
from PySide6.QtWidgets import QLabel, QRhiWidget, QWidget

from zapada.app.ui import theme
from zapada.app.ui.layout_direction import keep_left_to_right

logger = logging.getLogger(__name__)

SHADER_DIR = Path(__file__).resolve().parent / "shaders"
INSTANCE_FLOATS = 25
INSTANCE_BYTES = INSTANCE_FLOATS * 4
UNIFORM_BYTES = 16
MODE_SHAPE = 0.0
MODE_MASK = 1.0  # plus the channel: 1 red, 2 green, 3 blue
MODE_IMAGE = 4.0
MODE_IMAGE_TRANSPOSED = 5.0
MODE_RING = 6.0
# Columns of an instance, in the order of the inputs of quad.vert.
RECT = slice(0, 4)
UV = slice(4, 8)
COLOR0 = slice(8, 12)
COLOR1 = slice(12, 16)
COLOR2 = slice(16, 20)
SHAPE = slice(20, 24)
MODE = 24
# The 4 values of SHAPE: the heights where the vertical gradient starts and ends, the position of its middle stop
# (0 to 1) and the corner radius of a rounded rectangle.
GRADIENT_TOP = 20
GRADIENT_BOTTOM = 21
GRADIENT_SPAN = slice(GRADIENT_TOP, GRADIENT_BOTTOM + 1)
GRADIENT_MIDDLE = 22
CORNER_RADIUS = 23
# An image is drawn with the alpha of COLOR0 as its opacity.
IMAGE_OPACITY = 11


LAYER_FORMAT = QImage.Format.Format_ARGB32_Premultiplied


def new_layer(width: float, height: float, ratio: float) -> QImage:
    """A transparent image to paint a fixed layer with QPainter in physical pixels. Premultiplied ARGB32 is the native
    format of Qt's painter: with RGBA8888 painting the keys cost 3 to 5 times more."""
    image = QImage(max(1, round(width * ratio)), max(1, round(height * ratio)), LAYER_FORMAT)
    image.setDevicePixelRatio(ratio)
    image.fill(0)
    return image


def premultiplied(color: QColor) -> tuple[float, float, float, float]:
    """A color as floats premultiplied by its alpha, the way the GPU blends them."""
    alpha = color.alphaF()
    return (color.redF() * alpha, color.greenF() * alpha, color.blueF() * alpha, alpha)


def outline_rects(rects: np.ndarray) -> np.ndarray | None:
    """The rectangles grown by the outline width of the high contrast variant, to be drawn behind the notes in
    `theme.NOTE_OUTLINE`; None when that variant is off (notes keep their plain look)."""
    width = theme.note_outline_width()
    if not width or not len(rects):
        return None
    rects = np.asarray(rects, dtype=np.float64).reshape(-1, 4)
    return rects + np.array([-width, -width, 2 * width, 2 * width])


def frame_rects(rects: np.ndarray, gap: float, thickness: float) -> np.ndarray:
    """The 4 sides (top, bottom, left, right) of a thin frame `gap` px outside each rectangle, `thickness` px wide:
    an outline that leaves the inside of the rectangle untouched."""
    rects = np.asarray(rects, dtype=np.float64).reshape(-1, 4)
    left = rects[:, 0] - gap - thickness
    top = rects[:, 1] - gap - thickness
    width = rects[:, 2] + 2 * (gap + thickness)
    height = rects[:, 3] + 2 * (gap + thickness)
    sides = (np.stack([left, top, width, np.full(len(rects), thickness)], axis=1),
             np.stack([left, top + height - thickness, width, np.full(len(rects), thickness)], axis=1),
             np.stack([left, top, np.full(len(rects), thickness), height], axis=1),
             np.stack([left + width - thickness, top, np.full(len(rects), thickness), height], axis=1))
    return np.concatenate(sides)


def add_note_outlines(batch: QuadBatch, rects: np.ndarray, radius: float = 0.0) -> None:
    """Draws, behind the notes `rects`, the outline of the high contrast variant (nothing without it)."""
    grown = outline_rects(rects)
    if grown is not None:
        batch.add_shapes(grown, premultiplied(theme.NOTE_OUTLINE), radius=radius + theme.note_outline_width())


def clip_rects(
        rects: np.ndarray, uvs: np.ndarray | None, clip: QRectF) -> tuple[np.ndarray, np.ndarray | None, np.ndarray]:
    """Clips rectangles (x, y, width, height) to `clip`, moves their texture coordinates in proportion and also
    returns the mask of the ones that keep some area."""
    left = np.maximum(rects[:, 0], clip.left())
    top = np.maximum(rects[:, 1], clip.top())
    right = np.minimum(rects[:, 0] + rects[:, 2], clip.right())
    bottom = np.minimum(rects[:, 1] + rects[:, 3], clip.bottom())
    keep = (right > left) & (bottom > top)
    clipped = np.stack([left, top, right - left, bottom - top], axis=1)
    if uvs is None:
        return clipped[keep], None, keep
    width = np.where(rects[:, 2] > 0, rects[:, 2], 1.0)
    height = np.where(rects[:, 3] > 0, rects[:, 3], 1.0)
    u_span = uvs[:, 2] - uvs[:, 0]
    v_span = uvs[:, 3] - uvs[:, 1]
    new_uvs = np.stack([
        uvs[:, 0] + (left - rects[:, 0]) / width * u_span,
        uvs[:, 1] + (top - rects[:, 1]) / height * v_span,
        uvs[:, 0] + (right - rects[:, 0]) / width * u_span,
        uvs[:, 1] + (bottom - rects[:, 1]) / height * v_span,
    ], axis=1)
    return clipped[keep], new_uvs[keep], keep


def snap_rects(rects: np.ndarray, ratio: float) -> np.ndarray:
    """Edges rounded to the physical pixel, the way QPainter paints without antialiasing (sharp edges)."""
    left = np.round(rects[:, 0] * ratio)
    top = np.round(rects[:, 1] * ratio)
    right = np.round((rects[:, 0] + rects[:, 2]) * ratio)
    bottom = np.round((rects[:, 1] + rects[:, 3]) * ratio)
    right = np.maximum(right, left + 1)
    bottom = np.maximum(bottom, top + 1)
    return np.stack([left, top, right - left, bottom - top], axis=1) / ratio


def _color_rows(colors, count: int) -> np.ndarray:
    array = np.asarray(colors, dtype=np.float32)
    return np.broadcast_to(array, (count, 4)) if array.ndim == 1 else array


def _new_rows(rects) -> np.ndarray:
    """Empty instances with their rectangles (x, y, width, height) already written."""
    rects = np.asarray(rects, dtype=np.float32).reshape(-1, 4)
    rows = np.zeros((len(rects), INSTANCE_FLOATS), dtype=np.float32)
    rows[:, RECT] = rects
    return rows


class QuadBatch:
    """Quads in drawing order; the ones that use a texture form runs by texture (one draw call each).

    Shapes without a texture join the open run, whatever its texture, so that they do not split runs.
    """

    def __init__(self) -> None:
        self._chunks: list[np.ndarray] = []
        self._keys: list[str | None] = []

    def __len__(self) -> int:
        return sum(len(chunk) for chunk in self._chunks)

    def _append(self, rows: np.ndarray, key: str | None) -> None:
        if len(rows):
            self._chunks.append(rows)
            self._keys.append(key)

    def add_shapes(self, rects: np.ndarray, colors, *, radius=0.0, colors1=None, colors2=None,
                   gradient: np.ndarray | None = None, middle: float = 1.0) -> None:
        """Rectangles (rounded if `radius` > 0) of a flat color or a vertical gradient of up to 3 stops.

        Without `gradient` the gradient goes from the top edge to the bottom edge of each rectangle; with `gradient`
        (rows y0, y1) it uses those heights. `middle` is the position of the middle stop (colors1)."""
        rows = _new_rows(rects)
        count = len(rows)
        if not count:
            return
        rows[:, COLOR0] = _color_rows(colors, count)
        rows[:, COLOR1] = rows[:, COLOR0] if colors1 is None else _color_rows(colors1, count)
        rows[:, COLOR2] = rows[:, COLOR1] if colors2 is None else _color_rows(colors2, count)
        if gradient is None:
            rows[:, GRADIENT_TOP] = rows[:, 1]
            rows[:, GRADIENT_BOTTOM] = rows[:, 1] + rows[:, 3]
        else:
            rows[:, GRADIENT_SPAN] = np.asarray(gradient, dtype=np.float32).reshape(-1, 2)
        rows[:, GRADIENT_MIDDLE] = middle
        rows[:, CORNER_RADIUS] = radius
        rows[:, MODE] = MODE_SHAPE
        self._append(rows, None)

    def add_rect(self, x: float, y: float, width: float, height: float, color: QColor, radius: float = 0.0) -> None:
        self.add_shapes(np.array([[x, y, width, height]]), premultiplied(color), radius=radius)

    def add_gradient(self, x: float, y: float, width: float, height: float, top: QColor, bottom: QColor) -> None:
        """A rectangle with a vertical gradient from `top` (above) to `bottom` (below)."""
        self.add_shapes(np.array([[x, y, width, height]]), premultiplied(top), colors1=premultiplied(bottom))

    def add_masks(self, key: str, rects: np.ndarray, uvs: np.ndarray, channels: np.ndarray, colors0, colors1,
                  colors2, gradient: np.ndarray, middle: np.ndarray) -> None:
        """Shapes taken from a mask (channel 0 red, 1 green or 2 blue of the texture `key`) painted with a vertical
        gradient (rows y0, y1 in `gradient`, middle stop in `middle`)."""
        rows = _new_rows(rects)
        count = len(rows)
        if not count:
            return
        rows[:, UV] = uvs
        rows[:, COLOR0] = _color_rows(colors0, count)
        rows[:, COLOR1] = _color_rows(colors1, count)
        rows[:, COLOR2] = _color_rows(colors2, count)
        rows[:, GRADIENT_SPAN] = gradient
        rows[:, GRADIENT_MIDDLE] = middle
        rows[:, MODE] = MODE_MASK + np.asarray(channels, dtype=np.float32)
        self._append(rows, key)

    def add_images(self, key: str, rects: np.ndarray, uvs: np.ndarray, opacity: float = 1.0,
                   is_transposed: bool = False) -> np.ndarray:
        """Parts of the premultiplied image `key` (texture coordinates 0 to 1) with an opacity; returns the added
        instances, which stay in the batch (so their coordinates can still be written before drawing).

        With `is_transposed` the texture is read turned: the u coordinate follows the screen's y axis and v its x axis,
        so `uvs` is (left v, top u, right v, bottom u)."""
        rows = _new_rows(rects)
        rows[:, UV] = np.asarray(uvs, dtype=np.float32).reshape(-1, 4)
        rows[:, IMAGE_OPACITY] = opacity
        rows[:, MODE] = MODE_IMAGE_TRANSPOSED if is_transposed else MODE_IMAGE
        self._append(rows, key)
        return rows

    def add_image(self, key: str, x: float, y: float, width: float, height: float, opacity: float = 1.0) -> None:
        self.add_images(key, np.array([[x, y, width, height]]), np.array([[0.0, 0.0, 1.0, 1.0]]), opacity)

    def add_rings(self, rects: np.ndarray, colors, stroke: float, radius: float | np.ndarray = 1e6) -> None:
        """Outlines: each rectangle of `rects` with corners of `radius` (a circle in a square when it is at least half
        the side, the default), drawn as a stroke `stroke` px wide growing inward from its edge, in the premultiplied
        `colors`. The shader smooths it at the device's resolution, so it stays crisp at any size and pixel ratio."""
        rows = _new_rows(rects)
        if not len(rows):
            return
        rows[:, COLOR0] = _color_rows(colors, len(rows))
        rows[:, GRADIENT_TOP] = radius
        rows[:, CORNER_RADIUS] = stroke
        rows[:, MODE] = MODE_RING
        self._append(rows, None)

    def translate(self, dx: float, dy: float) -> None:
        """Moves everything (the heights of the gradients too); used to draw a scene inside another."""
        for chunk in self._chunks:
            chunk[:, 0] += dx
            chunk[:, 1] += dy
            chunk[:, GRADIENT_TOP] += dy
            chunk[:, GRADIENT_BOTTOM] += dy

    def extend(self, other: QuadBatch) -> None:
        self._chunks.extend(other._chunks)
        self._keys.extend(other._keys)

    def instances(self) -> np.ndarray:
        if not self._chunks:
            return np.zeros((0, INSTANCE_FLOATS), dtype=np.float32)
        return np.ascontiguousarray(np.concatenate(self._chunks), dtype=np.float32)

    def runs(self) -> list[tuple[str | None, int, int]]:
        """Runs (texture, first instance, count) in drawing order."""
        runs: list[list] = []
        start = 0
        for chunk, key in zip(self._chunks, self._keys, strict=True):
            if runs and (key is None or key == runs[-1][0] or runs[-1][0] is None):
                if runs[-1][0] is None:
                    runs[-1][0] = key
                runs[-1][2] += len(chunk)
            else:
                runs.append([key, start, len(chunk)])
            start += len(chunk)
        return [(key, first, count) for key, first, count in runs]


ATLAS_WIDTH = 1024
ATLAS_START_HEIGHT = 64
ATLAS_MAX_HEIGHT = 2048
ATLAS_PADDING = 1


@dataclass(frozen=True)
class AtlasEntry:
    """Where a text is in the atlas: its rectangle in physical pixels and its logical measures from the baseline."""

    x: int
    y: int
    width: int
    height: int
    logical_width: float
    ascent: float


@dataclass(frozen=True)
class _PlacedText:
    """A text added to a batch during the current frame, whose texture coordinates are written in `register`."""

    rows: np.ndarray
    text: str
    rgba: int
    shown_pixels: float | None


class TextAtlas:
    """Texts rasterized with QPainter (so they keep its antialiasing) in a single image used as a texture.

    Each text with its color is drawn once. The image grows as new texts arrive and is emptied when it is full; both
    can happen in the middle of a frame, after other texts of the same frame were added. So the texture coordinates of
    the texts added during a frame are written in `register`, once the image has its final size, and the texts that an
    emptying wiped are placed again: a scene calls `register` after the last text of its frame."""

    def __init__(self, font: QFont, key: str) -> None:
        self.font = font
        self.key = key
        self.version = 0
        self._ratio = 0.0
        self._entries: dict[tuple[str, int], AtlasEntry] = {}
        self._placed: list[_PlacedText] = []
        self._image = QImage()
        self._cursor_x = self._cursor_y = self._row_height = 0
        self._metrics = QFontMetricsF(font)

    def _reset(self, ratio: float) -> None:
        self._ratio = ratio
        self._entries.clear()
        self._image = QImage(ATLAS_WIDTH, ATLAS_START_HEIGHT, LAYER_FORMAT)
        self._image.setDevicePixelRatio(ratio)
        self._image.fill(0)
        self._cursor_x = self._cursor_y = self._row_height = 0
        self.version += 1

    def entry(self, text: str, color: QColor, ratio: float) -> AtlasEntry:
        """Where the text is in the atlas, drawing it there if needed."""
        if ratio != self._ratio:
            self._reset(ratio)
        key = (text, color.rgba())
        found = self._entries.get(key)
        if found is not None:
            return found
        logical_width = self._metrics.horizontalAdvance(text)
        ascent = self._metrics.ascent()
        width = int(np.ceil((logical_width + 2) * ratio)) + 2 * ATLAS_PADDING
        height = int(np.ceil(self._metrics.height() * ratio)) + 2 * ATLAS_PADDING
        if self._cursor_x + width > ATLAS_WIDTH:
            self._cursor_x, self._cursor_y = 0, self._cursor_y + self._row_height
            self._row_height = 0
        if self._cursor_y + height > ATLAS_MAX_HEIGHT:
            self._reset(ratio)
        if self._cursor_y + height > self._image.height():
            grown = QImage(ATLAS_WIDTH, min(ATLAS_MAX_HEIGHT, max(self._image.height() * 2, self._cursor_y + height)),
                           LAYER_FORMAT)
            grown.setDevicePixelRatio(ratio)
            grown.fill(0)
            painter = QPainter(grown)
            painter.drawImage(0, 0, self._image)
            painter.end()
            self._image = grown
        found = AtlasEntry(self._cursor_x, self._cursor_y, width, height, logical_width, ascent)
        painter = QPainter(self._image)
        painter.setFont(self.font)
        painter.setPen(color)
        painter.drawText(QPointF((found.x + ATLAS_PADDING) / ratio, (found.y + ATLAS_PADDING) / ratio + ascent), text)
        painter.end()
        self._entries[key] = found
        self._cursor_x += width
        self._row_height = max(self._row_height, height)
        self.version += 1
        return found

    def add_text(self, batch: QuadBatch, text: str, x: float, baseline: float, color: QColor, ratio: float) -> float:
        """A text with its baseline at (x, baseline), snapped to the physical pixel; returns its logical width."""
        found = self.entry(text, color, ratio)
        left = round(x * ratio) - ATLAS_PADDING
        top = round((baseline - found.ascent) * ratio) - ATLAS_PADDING
        self.add_entry(batch, text, color, np.array([[left / ratio, top / ratio, found.width / ratio,
                                                      found.height / ratio]]))
        return found.logical_width

    def add_entry(self, batch: QuadBatch, text: str, color: QColor, rect: np.ndarray, opacity: float = 1.0,
                  shown_pixels: float | None = None) -> None:
        """The atlas entry of a text (already placed with `entry`) drawn in `rect`; `shown_pixels` keeps only the left
        part of the entry, that many physical pixels wide."""
        rows = batch.add_images(self.key, rect, np.zeros((1, 4)), opacity)
        self._placed.append(_PlacedText(rows, text, color.rgba(), shown_pixels))

    def register(self, renderer: ImageSink) -> None:
        """Ends the frame (once, after its last text): writes the texture coordinates of the texts added in it and
        hands the image to the renderer."""
        if self._placed:
            self._write_texture_coordinates()
        if not self._image.isNull():
            renderer.set_image(self.key, self._image, self.version)

    def _write_texture_coordinates(self) -> None:
        placed, self._placed = self._placed, []
        for text in placed:
            if (text.text, text.rgba) not in self._entries:
                # Wiped by an emptying later in the frame. A single frame never fills the whole atlas, so placing the
                # wiped texts again cannot empty it a second time.
                self.entry(text.text, QColor.fromRgba(text.rgba), self._ratio)
        width, height = self._image.width(), self._image.height()
        for text in placed:
            found = self._entries[(text.text, text.rgba)]
            shown = found.width if text.shown_pixels is None else text.shown_pixels
            text.rows[:, UV] = (found.x / width, found.y / height, (found.x + shown) / width,
                                (found.y + found.height) / height)


@dataclass
class _Texture:
    texture: QRhiTexture
    bindings: object
    version: object


def canvas_api() -> QRhiWidget.Api:
    """OpenGL with a graphics platform (shared with mpv); the null API without one (tests without a screen)."""
    if QGuiApplication.platformName() in ("offscreen", "minimal"):
        return QRhiWidget.Api.Null
    return QRhiWidget.Api.OpenGL


def _load_shader(name: str) -> QShader:
    path = SHADER_DIR / f"{name}.qsb"
    shader = QShader.fromSerialized(path.read_bytes())
    if not shader.isValid():
        raise RuntimeError(f"Invalid or missing shader: {path}")
    return shader


class ImageSink(Protocol):
    """Where a scene hands the images its batch uses: the GPU renderer on screen or plain QImages offscreen."""

    def set_image(self, key: str, image: QImage, version: object) -> None: ...

    def discard_image(self, key: str) -> None: ...


class QuadRenderer:
    """The instanced pipeline, the instance buffer and the textures of a QRhi surface."""

    def __init__(self) -> None:
        self._rhi: QRhi | None = None
        self._pipeline: QRhiGraphicsPipeline | None = None
        self._uniforms: QRhiBuffer | None = None
        self._instances: QRhiBuffer | None = None
        self._sampler: QRhiSampler | None = None
        self._blank: _Texture | None = None
        self._textures: dict[str, _Texture] = {}
        self._images: dict[str, tuple[QImage, object]] = {}
        self._pending_blank = False

    @property
    def is_ready(self) -> bool:
        return self._pipeline is not None

    def ensure(self, rhi: QRhi, pass_descriptor) -> None:
        """Creates the resources the first time and whenever the window changes its QRhi. Raises `RuntimeError` or
        `OSError` if a shader is missing or the pipeline cannot be created."""
        if rhi is self._rhi and self._pipeline is not None:
            return
        self.release()
        try:
            self._create(rhi, pass_descriptor)
        except (RuntimeError, OSError):
            self.release()
            raise

    def _create(self, rhi: QRhi, pass_descriptor) -> None:
        self._rhi = rhi
        self._uniforms = rhi.newBuffer(QRhiBuffer.Type.Dynamic, QRhiBuffer.UsageFlag.UniformBuffer, UNIFORM_BYTES)
        self._uniforms.create()
        self._sampler = rhi.newSampler(QRhiSampler.Filter.Nearest, QRhiSampler.Filter.Nearest,
                                       QRhiSampler.Filter.None_, QRhiSampler.AddressMode.ClampToEdge,
                                       QRhiSampler.AddressMode.ClampToEdge)
        self._sampler.create()
        blank = rhi.newTexture(QRhiTexture.Format.RGBA8, QSize(1, 1))
        blank.create()
        self._blank = _Texture(blank, self._bindings_for(blank), None)
        self._pending_blank = True
        pipeline = rhi.newGraphicsPipeline()
        blend = QRhiGraphicsPipeline.TargetBlend()
        blend.enable = True
        blend.srcColor = QRhiGraphicsPipeline.BlendFactor.One
        blend.dstColor = QRhiGraphicsPipeline.BlendFactor.OneMinusSrcAlpha
        blend.srcAlpha = QRhiGraphicsPipeline.BlendFactor.One
        blend.dstAlpha = QRhiGraphicsPipeline.BlendFactor.OneMinusSrcAlpha
        pipeline.setTargetBlends([blend])
        pipeline.setTopology(QRhiGraphicsPipeline.Topology.TriangleStrip)
        pipeline.setShaderStages([
            QRhiShaderStage(QRhiShaderStage.Type.Vertex, _load_shader("quad.vert")),
            QRhiShaderStage(QRhiShaderStage.Type.Fragment, _load_shader("quad.frag")),
        ])
        layout = QRhiVertexInputLayout()
        layout.setBindings([QRhiVertexInputBinding(INSTANCE_BYTES, QRhiVertexInputBinding.Classification.PerInstance)])
        float4 = QRhiVertexInputAttribute.Format.Float4
        attributes = [QRhiVertexInputAttribute(0, location, float4, location * 16) for location in range(6)]
        attributes.append(QRhiVertexInputAttribute(0, 6, QRhiVertexInputAttribute.Format.Float, 96))
        layout.setAttributes(attributes)
        pipeline.setVertexInputLayout(layout)
        pipeline.setShaderResourceBindings(self._blank.bindings)
        pipeline.setRenderPassDescriptor(pass_descriptor)
        if not pipeline.create():
            raise RuntimeError("Could not create the QRhi pipeline of the visualizations")
        self._pipeline = pipeline

    def _bindings_for(self, texture: QRhiTexture):
        visible = QRhiShaderResourceBinding.StageFlag.VertexStage | QRhiShaderResourceBinding.StageFlag.FragmentStage
        bindings = self._rhi.newShaderResourceBindings()
        bindings.setBindings([
            QRhiShaderResourceBinding.uniformBuffer(0, visible, self._uniforms),
            QRhiShaderResourceBinding.sampledTexture(1, QRhiShaderResourceBinding.StageFlag.FragmentStage, texture,
                                                     self._sampler),
        ])
        bindings.create()
        return bindings

    def set_image(self, key: str, image: QImage, version: object) -> None:
        """A premultiplied image for the texture `key`; it is uploaded only when `version` changed."""
        self._images[key] = (image, version)

    def discard_image(self, key: str) -> None:
        """Forgets an image that will not be drawn anymore (for example a tile that left the cache)."""
        self._images.pop(key, None)
        if self._rhi is not None:
            self._drop(key)

    def _drop(self, key: str) -> None:
        slot = self._textures.pop(key, None)
        if slot is None:
            return
        slot.bindings.destroy()
        slot.texture.destroy()

    def _upload_images(self, updates) -> None:
        if self._pending_blank:
            blank = QImage(1, 1, QImage.Format.Format_RGBA8888_Premultiplied)
            blank.fill(0)
            updates.uploadTexture(self._blank.texture, blank)
            self._pending_blank = False
        for key, (image, version) in self._images.items():
            slot = self._textures.get(key)
            size = QSize(max(1, image.width()), max(1, image.height()))
            if slot is not None and slot.version == version and slot.texture.pixelSize() == size:
                continue
            if slot is None or slot.texture.pixelSize() != size:
                self._drop(key)
                texture = self._rhi.newTexture(QRhiTexture.Format.RGBA8, size)
                texture.create()
                slot = _Texture(texture, self._bindings_for(texture), None)
                self._textures[key] = slot
            updates.uploadTexture(slot.texture, image.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied))
            slot.version = version

    def prepare(self, updates, batch: QuadBatch, width: float, height: float, ratio: float) -> np.ndarray:
        """Uploads the changed images, the instances and the uniforms; returns the instances to draw."""
        self._upload_images(updates)
        y_sign = 1.0 if self._rhi.isYUpInNDC() else -1.0
        frame = np.array([max(1.0, width), max(1.0, height), ratio, y_sign], dtype=np.float32)
        updates.updateDynamicBuffer(self._uniforms, 0, UNIFORM_BYTES, frame.tobytes())
        instances = batch.instances()
        size = max(INSTANCE_BYTES, instances.nbytes)
        if self._instances is None or self._instances.size() < size:
            if self._instances is not None:
                self._instances.destroy()
            self._instances = self._rhi.newBuffer(QRhiBuffer.Type.Dynamic, QRhiBuffer.UsageFlag.VertexBuffer,
                                                  max(size, 64 * INSTANCE_BYTES) * 2)
            self._instances.create()
        if instances.nbytes:
            updates.updateDynamicBuffer(self._instances, 0, instances.nbytes, instances.tobytes())
        return instances

    def draw(self, command_buffer: QRhiCommandBuffer, batch: QuadBatch, pixel_size: QSize) -> None:
        command_buffer.setGraphicsPipeline(self._pipeline)
        command_buffer.setViewport(QRhiViewport(0, 0, pixel_size.width(), pixel_size.height()))
        for key, first, count in batch.runs():
            slot = self._textures.get(key) if key is not None else None
            if key is not None and slot is None:
                logger.error("Texture %s not loaded: skipping %d quads", key, count)
                continue
            command_buffer.setShaderResources((slot or self._blank).bindings)
            command_buffer.setVertexInput(0, [(self._instances, first * INSTANCE_BYTES)])
            command_buffer.draw(4, count)

    def release(self) -> None:
        for key in list(self._textures):
            self._drop(key)
        for resource in (self._pipeline, self._instances, self._uniforms, self._sampler):
            if resource is not None:
                resource.destroy()
        if self._blank is not None:
            self._blank.bindings.destroy()
            self._blank.texture.destroy()
        self._pipeline = self._instances = self._uniforms = self._sampler = self._blank = None
        self._rhi = None


class RhiCanvas(QRhiWidget):
    """The QRhi surface of a viewer: the subclass fills the frame's `QuadBatch` in `paint_scene` (and registers in the
    renderer the images it uses); this class uploads and draws it in a single pass. `frame_painted` tells that the
    layout of what was drawn may have changed (what sits over the canvas follows it)."""

    frame_painted = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        keep_left_to_right(self)
        self.setApi(canvas_api())
        self.renderer = QuadRenderer()
        self._render_error = ""
        self._is_setup_failed = False
        self._error_label: QLabel | None = None

    def clear_color(self) -> QColor:
        return QColor(0, 0, 0, 0)

    def paint_scene(self, batch: QuadBatch, renderer: ImageSink) -> None:
        raise NotImplementedError

    def describe_state(self) -> str:
        """The data that explains a drawing error in the log (the subclass adds its own)."""
        return ""

    def paint_guarded(self, batch: QuadBatch) -> bool:
        """Fills the frame with `paint_scene`. If it fails, logs it once with its context and leaves the viewer in an
        error state (without drawing or logging again) until its data changes: a data error is not repeated 30 times
        per second and does not bring the app down."""
        if self._render_error:
            return False
        try:
            self.paint_scene(batch, self.renderer)
        except Exception as error:
            self._fail(f"{type(error).__name__}: {error}")
            return False
        self.frame_painted.emit()
        return True

    def _fail(self, message: str) -> None:
        self._render_error = message
        logger.error("Could not draw %s (%dx%d, %s): %s", type(self).__name__, self.width(), self.height(),
                     self.describe_state(), message, exc_info=True)
        QTimer.singleShot(0, self._show_render_error)

    def data_changed(self) -> None:
        """The scene got new data: a viewer left in error by the previous data tries to draw again."""
        self.clear_render_error()
        self.update()

    def clear_render_error(self) -> None:
        """The viewer tries to draw again. A pipeline that could not be created stays failed: a missing shader or a
        driver that rejects it does not fix itself."""
        if not self._render_error or self._is_setup_failed:
            return
        self._render_error = ""
        if self._error_label is not None:
            self._error_label.hide()
        self.update()

    def _show_render_error(self) -> None:
        if not self._render_error:
            return
        if self._error_label is None:
            message = QCoreApplication.translate(
                "RhiCanvas", "This viewer could not be drawn. Change the part or the viewer to try again.")
            label = QLabel(message, self)
            label.setWordWrap(True)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setStyleSheet(f"color: {theme.DANGER.name()}; background: {theme.rgba(theme.SCRIM)}; padding: 12px;")
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self._error_label = label
        self._error_label.setGeometry(self.rect())
        self._error_label.show()
        self._error_label.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._error_label is not None:
            self._error_label.setGeometry(self.rect())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.clear_render_error()

    def initialize(self, command_buffer: QRhiCommandBuffer) -> None:
        """Called by Qt whenever the backing texture is created again. A failure here would otherwise escape from a Qt
        virtual and repeat on every frame, outside the log and without the viewer's notice."""
        if self._is_setup_failed:
            return
        try:
            self.renderer.ensure(self.rhi(), self.renderTarget().renderPassDescriptor())
        except (RuntimeError, OSError) as error:
            self._is_setup_failed = True
            self._fail(f"{type(error).__name__}: {error}")

    def render(self, command_buffer: QRhiCommandBuffer) -> None:
        batch = QuadBatch()
        if not self.paint_guarded(batch):
            batch = QuadBatch()
        self.render_batch(command_buffer, batch)

    def render_batch(self, command_buffer: QRhiCommandBuffer, batch: QuadBatch, before_draw=None) -> None:
        """One pass: uploads what changed, clears, calls `before_draw` (external drawing, the video) and draws. Without
        a pipeline (see `initialize`) the pass only clears and draws the external part."""
        target = self.renderTarget()
        pixel_size = target.pixelSize()
        updates = self.rhi().nextResourceUpdateBatch()
        is_ready = self.renderer.is_ready
        if is_ready:
            ratio = pixel_size.width() / max(1, self.width())
            self.renderer.prepare(updates, batch, self.width(), self.height(), ratio)
        command_buffer.beginPass(target, self.clear_color(), QRhiDepthStencilClearValue(1.0, 0), updates)
        if before_draw is not None:
            before_draw(command_buffer)
        if is_ready:
            self.renderer.draw(command_buffer, batch, pixel_size)
        command_buffer.endPass()

    def releaseResources(self) -> None:
        self.renderer.release()
