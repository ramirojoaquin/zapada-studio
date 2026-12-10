"""Motor de visores: cada visor es una escena que se dibuja en pantalla (su widget, QRhi o QPainter) y también fuera
de pantalla, cuadro por cuadro, con QPainter sobre un QImage y dado un tiempo, sin ventana (la exportación de video
de F10 lo usa así, VID-03).

Las escenas de la GPU (teclado, cascada, rollo, tablatura) arman por cuadro un `QuadBatch`; fuera de pantalla
`paint_quads` dibuja ese mismo batch con QPainter siguiendo la cuenta de shaders/quad.frag, así que lo que se exporta
sale del mismo código que lo que se ve. Cada escena fuera de pantalla es una instancia propia, con su propio reloj
detenido en el tiempo pedido: no toca los widgets de la ventana ni su reloj, y dos llamadas con el mismo tiempo dan
la misma imagen.

`ViewerFrame` es lo que un visor sabe dibujar en un rectángulo para un tiempo dado; `render_frame` arma la imagen de
un visor y `render_stage_frame` la del escenario (1 o 2 visores apilados con la proporción del divisor).
"""
from __future__ import annotations

from typing import Any, Protocol

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter, QTransform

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
    RECT,
    SHAPE,
    UV,
    QuadBatch,
)
from zapada.audio.playback_clock import PlaybackClock

FRAME_FORMAT = QImage.Format.Format_ARGB32_Premultiplied


class ViewerFrame(Protocol):
    """Un visor dibujable fuera de pantalla: pinta en `rect` lo que se vería en el instante `seconds`."""

    def paint_frame(self, painter: QPainter, rect: QRectF, seconds: float) -> None: ...


def color_from_premultiplied(values: np.ndarray) -> QColor:
    """Un color de una instancia (flotantes premultiplicados) como QColor sin premultiplicar."""
    alpha = float(min(max(values[3], 0.0), 1.0))
    if alpha <= 0.0:
        return QColor(0, 0, 0, 0)
    red, green, blue = (float(min(max(component / alpha, 0.0), 1.0)) for component in values[:3])
    return QColor.fromRgbF(red, green, blue, alpha)


def shape_brush(row: np.ndarray) -> QBrush:
    """Relleno de una forma: liso, o el degradado vertical de hasta 3 paradas del shader (filas y0, y1, medio)."""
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
    """Dibuja un `QuadBatch` con QPainter. Guarda entre cuadros las versiones transpuestas y las máscaras por canal
    de las imágenes que no cambiaron (se reconocen por su `cacheKey`)."""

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
        """La imagen girada como la lee el modo transpuesto del shader: la x de pantalla recorre sus filas."""
        cached = self._transposed.get(key)
        if cached is None or cached[0] != image.cacheKey():
            transposed = image.transformed(QTransform(0.0, 1.0, 1.0, 0.0, 0.0, 0.0))
            transposed.setDevicePixelRatio(1.0)
            cached = (image.cacheKey(), transposed)
            self._transposed[key] = cached
        return cached[1]

    def _mask_image(self, key: str, image: QImage, channel: int) -> QImage:
        """Un canal de la máscara como imagen de cobertura (blanca, con alfa igual al canal)."""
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
        """Forma recortada por un canal de la máscara y pintada con el degradado: se pinta el degradado en una
        imagen del tamaño del rectángulo y se le deja solo la cobertura de la máscara."""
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
    """Hace de QuadRenderer para una escena fuera de pantalla: guarda las imágenes que registra."""

    def __init__(self) -> None:
        self.images: dict[str, QImage] = {}

    def set_image(self, key: str, image: QImage, _version: object) -> None:
        self.images[key] = image

    def discard_image(self, key: str) -> None:
        self.images.pop(key, None)


class RollLaneScene:
    """Lo común de las escenas que pueden mostrar sus notas en el rollo de `roll_lane.RollLane` (VIS-28): "" es el carril
    propio del visor (grilla, tablatura, notas o pianoroll de 88 teclas con sus capas) y Scroll o Falling, el rollo de
    los demás visores. La escena crea `roll_lane` y `notes_mode` y usa update() de la superficie que la dibuja."""

    roll_lane: Any
    notes_mode: str

    def set_notes_mode(self, mode: str) -> None:
        self.notes_mode = mode
        if mode:
            self.roll_lane.set_mode(mode)
        self.update()


class OffscreenSurface:
    """Superficie de una escena fuera de pantalla: el tamaño y la densidad del cuadro que se pide y un reloj propio
    detenido en el tiempo del cuadro. Imita la parte de QWidget que usan las escenas."""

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
        """Fija el tamaño, la densidad y el tiempo del próximo cuadro."""
        size = (max(1, width), max(1, height), ratio)
        if size != (self._offscreen_width, self._offscreen_height, self._offscreen_ratio):
            self._offscreen_width, self._offscreen_height, self._offscreen_ratio = size
            self.offscreen_resized()
        self.offscreen_clock.jump(max(0.0, seconds))

    def offscreen_resized(self) -> None:
        """La escena rehace lo que depende del tamaño (las teclas, por ejemplo)."""


class QuadFrame:
    """Visor fuera de pantalla hecho con una escena de la GPU (`OffscreenSurface` y `paint_scene`)."""

    def __init__(self, scene) -> None:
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


class StackedFrame:
    """Varios visores fuera de pantalla apilados de arriba abajo con alturas relativas (el piano: notas y teclado)."""

    def __init__(self, frames: list[ViewerFrame], weights: list[float]) -> None:
        if not frames or len(frames) != len(weights) or sum(weights) <= 0:
            raise ValueError("cada visor apilado necesita su peso y alguno tiene que ser positivo")
        self.frames = frames
        self.weights = weights

    def paint_frame(self, painter: QPainter, rect: QRectF, seconds: float) -> None:
        for frame, part in zip(self.frames, stacked_rects(rect, self.weights), strict=False):
            if part.height() >= 1:
                frame.paint_frame(painter, part, seconds)


class SideBySideFrame:
    """Varios visores fuera de pantalla uno al lado del otro, de izquierda a derecha, con anchos relativos (el rollo de
    la voz con su karaoke)."""

    def __init__(self, frames: list[ViewerFrame], weights: list[float]) -> None:
        if not frames or len(frames) != len(weights) or sum(weights) <= 0:
            raise ValueError("cada visor del costado necesita su peso y alguno tiene que ser positivo")
        self.frames = frames
        self.weights = weights

    def paint_frame(self, painter: QPainter, rect: QRectF, seconds: float) -> None:
        total = float(sum(self.weights))
        left = rect.left()
        accumulated = 0.0
        for frame, weight in zip(self.frames, self.weights, strict=False):
            accumulated += weight
            right = rect.left() + round(rect.width() * accumulated / total)
            if right - left >= 1:
                frame.paint_frame(painter, QRectF(left, rect.top(), right - left, rect.height()), seconds)
            left = right


def stacked_rects(rect: QRectF, weights: list[float]) -> list[QRectF]:
    """Rectángulos de arriba abajo con alturas proporcionales a los pesos, en píxeles enteros y sin huecos."""
    total = float(sum(weights))
    rects = []
    top = rect.top()
    accumulated = 0.0
    for weight in weights:
        accumulated += weight
        bottom = rect.top() + round(rect.height() * accumulated / total)
        rects.append(QRectF(rect.left(), top, rect.width(), bottom - top))
        top = bottom
    return rects


def new_frame_image(width: int, height: int, ratio: float = 1.0, background: QColor | None = None) -> QImage:
    image = QImage(max(1, round(width * ratio)), max(1, round(height * ratio)), FRAME_FORMAT)
    image.setDevicePixelRatio(ratio)
    image.fill(background if background is not None else theme.BACKGROUND)
    return image


def render_frame(frame: ViewerFrame, width: int, height: int, seconds: float, ratio: float = 1.0,
                 background: QColor | None = None) -> QImage:
    """El cuadro de un visor en el instante `seconds`, de `width` x `height` píxeles lógicos."""
    image = new_frame_image(width, height, ratio, background)
    painter = QPainter(image)
    frame.paint_frame(painter, QRectF(0, 0, width, height), seconds)
    painter.end()
    return image

