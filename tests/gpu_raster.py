"""Rasterizador de prueba: ejecuta en numpy la misma cuenta que shaders/quad.* para revisar sin GPU, píxel a
píxel, lo que una escena manda a dibujar."""
from __future__ import annotations

import numpy as np
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QWidget

from piano_lab.app.gpu import COLOR0, COLOR1, COLOR2, MODE, MODE_IMAGE, MODE_MASK, RECT, SHAPE, UV, QuadBatch


class CapturingRenderer:
    """Hace de QuadRenderer: guarda las imágenes que registra la escena."""

    def __init__(self) -> None:
        self.images: dict[str, QImage] = {}
        self.versions: dict[str, object] = {}

    def set_image(self, key: str, image: QImage, version: object) -> None:
        self.images[key] = image
        self.versions[key] = version

    def discard_image(self, key: str) -> None:
        self.images.pop(key, None)


def _image_array(image: QImage) -> np.ndarray:
    converted = image.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
    raw = np.frombuffer(converted.constBits(), dtype=np.uint8, count=converted.bytesPerLine() * converted.height())
    pixels = raw.reshape(converted.height(), converted.bytesPerLine())[:, :converted.width() * 4]
    return pixels.reshape(converted.height(), converted.width(), 4).astype(np.float32) / 255.0


def _gradient(rows: np.ndarray, y: np.ndarray) -> np.ndarray:
    y0, y1, middle = rows[SHAPE][0], rows[SHAPE][1], rows[SHAPE][2]
    t = np.clip((y - y0) / max(y1 - y0, 1e-6), 0.0, 1.0)[..., None]
    first = rows[COLOR0] + (rows[COLOR1] - rows[COLOR0]) * (t / middle if middle > 0 else 1.0)
    second = rows[COLOR1] + (rows[COLOR2] - rows[COLOR1]) * ((t - middle) / max(1.0 - middle, 1e-6))
    return np.where(t <= middle, first, second)


def rasterize(batch: QuadBatch, images: dict[str, QImage], width: float, height: float, ratio: float,
              background=(0.0, 0.0, 0.0, 0.0)) -> QImage:
    """Imagen (píxeles físicos) que dibujaría la GPU con este batch, mezclando premultiplicado como el pipeline."""
    pixel_width, pixel_height = round(width * ratio), round(height * ratio)
    target = np.zeros((pixel_height, pixel_width, 4), dtype=np.float32)
    target[:] = background
    instances = batch.instances()
    textures = {key: _image_array(image) for key, image in images.items()}
    for key, first, count in batch.runs():
        for row in instances[first:first + count]:
            mode = row[MODE]
            x, y, w, h = row[RECT]
            grow = 1.0 / ratio if mode < MODE_IMAGE - 0.5 else 0.0
            gx, gy, gw, gh = x - grow, y - grow, w + 2 * grow, h + 2 * grow
            left, right = max(0, int(np.floor(gx * ratio))), min(pixel_width, int(np.ceil((gx + gw) * ratio)))
            top, bottom = max(0, int(np.floor(gy * ratio))), min(pixel_height, int(np.ceil((gy + gh) * ratio)))
            if right <= left or bottom <= top:
                continue
            px = (np.arange(left, right) + 0.5) / ratio
            py = (np.arange(top, bottom) + 0.5) / ratio
            inside_x = (px >= gx) & (px < gx + gw)
            inside_y = (py >= gy) & (py < gy + gh)
            px, py = np.meshgrid(px, py)
            inside = inside_y[:, None] & inside_x[None, :]
            if mode < MODE_MASK - 0.5:
                half = np.array([w, h]) * 0.5
                radius = min(row[SHAPE][3], half[0], half[1])
                qx = np.abs(px - (x + half[0])) - half[0] + radius
                qy = np.abs(py - (y + half[1])) - half[1] + radius
                outside = np.hypot(np.maximum(qx, 0.0), np.maximum(qy, 0.0))
                edge = outside + np.minimum(np.maximum(qx, qy), 0.0) - radius
                coverage = np.clip(0.5 - edge * ratio, 0.0, 1.0)[..., None]
                color = _gradient(row, py) * coverage
            else:
                texture = textures[key]
                u0, v0, u1, v1 = row[UV]
                u = u0 + (px - x) / max(w, 1e-6) * (u1 - u0)
                v = v0 + (py - y) / max(h, 1e-6) * (v1 - v0)
                tx = np.clip((u * texture.shape[1]).astype(int), 0, texture.shape[1] - 1)
                ty = np.clip((v * texture.shape[0]).astype(int), 0, texture.shape[0] - 1)
                sample = texture[ty, tx]
                if mode < MODE_IMAGE - 0.5:
                    channel = int(round(mode - MODE_MASK))
                    color = _gradient(row, py) * sample[..., channel:channel + 1]
                else:
                    color = sample * row[COLOR0][3]
            color = np.where(inside[..., None], color, 0.0)
            region = target[top:bottom, left:right]
            region[:] = color + region * (1.0 - color[..., 3:4])
    pixels = np.ascontiguousarray(np.clip(np.round(target * 255.0), 0, 255).astype(np.uint8))
    image = QImage(pixels.data, pixel_width, pixel_height, pixel_width * 4, QImage.Format.Format_RGBA8888_Premultiplied)
    result = image.copy()
    result.setDevicePixelRatio(ratio)
    return result


def render_scene(scene, background=(0.0, 0.0, 0.0, 0.0)) -> QImage:
    """Pinta una escena (widget visual o superficie suelta) como lo haría su widget QRhi."""
    batch = QuadBatch()
    renderer = CapturingRenderer()
    scene.paint_scene(batch, renderer)
    return rasterize(batch, renderer.images, scene.width(), scene.height(), scene.devicePixelRatioF(), background)


def video_stand_in():
    """Hace de MpvVideoWidget en las pruebas del escenario: un widget común con la lista de escenas que dibuja
    encima, sin crear mpv."""
    video = QWidget()
    video.overlays = []
    return video
