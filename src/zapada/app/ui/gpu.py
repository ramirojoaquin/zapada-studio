"""Dibujo por GPU con QRhi: cada visualización arma por cuadro una lista de cuadriláteros (`QuadBatch`, numpy
puro, se prueba sin GPU) y `QuadRenderer` la dibuja con un solo par de shaders instanciados (shaders/quad.*).

Las partes fijas (teclas en reposo, carriles, filas) se siguen pintando con QPainter, pero en una imagen que se
sube como textura solo cuando cambian; por cuadro viajan a la GPU apenas unos kilobytes de instancias.

Toda la ventana usa la misma API de QRhi: OpenGL, porque la API de render de mpv solo existe para OpenGL (en
Windows también, sobre WGL). Sin plataforma gráfica (pruebas con QT_QPA_PLATFORM=offscreen) se usa la API nula,
que ejecuta el mismo camino sin dibujar.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PySide6.QtCore import QCoreApplication, QPointF, QRectF, QSize, Qt, QTimer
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
MODE_MASK = 1.0  # más el canal: 1 rojo, 2 verde, 3 azul
MODE_IMAGE = 4.0
MODE_IMAGE_TRANSPOSED = 5.0
# Columnas de una instancia (ver quad.vert).
RECT = slice(0, 4)
UV = slice(4, 8)
COLOR0 = slice(8, 12)
COLOR1 = slice(12, 16)
COLOR2 = slice(16, 20)
SHAPE = slice(20, 24)
MODE = 24


LAYER_FORMAT = QImage.Format.Format_ARGB32_Premultiplied


def new_layer(width: float, height: float, ratio: float) -> QImage:
    """Imagen transparente para pintar con QPainter una capa fija en píxeles físicos. ARGB32 premultiplicado es el
    formato nativo del pintor de Qt: con RGBA8888 pintar las teclas costaba de 3 a 5 veces más."""
    image = QImage(max(1, round(width * ratio)), max(1, round(height * ratio)), LAYER_FORMAT)
    image.setDevicePixelRatio(ratio)
    image.fill(0)
    return image


def premultiplied(color: QColor) -> tuple[float, float, float, float]:
    """Color en flotantes premultiplicados por su alfa, como los mezcla la GPU."""
    alpha = color.alphaF()
    return (color.redF() * alpha, color.greenF() * alpha, color.blueF() * alpha, alpha)


def clip_rects(rects: np.ndarray, uvs: np.ndarray | None, clip: QRectF) -> tuple[np.ndarray, np.ndarray | None, np.ndarray]:
    """Recorta rectángulos (x, y, ancho, alto) a `clip`, ajusta sus coordenadas de textura en proporción y
    devuelve también la máscara de los que quedan con área."""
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
    """Bordes redondeados al píxel físico, como pinta QPainter sin antialiasing (bordes nítidos)."""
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


class QuadBatch:
    """Cuadriláteros en orden de dibujo; los que usan textura forman tramos por textura (una llamada cada uno).

    Las formas sin textura se suman al tramo abierto, sea cual sea su textura, para no cortar tramos.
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
        """Rectángulos (redondeados si `radius` > 0) de color liso o en degradado vertical de hasta 3 paradas.

        Sin `gradient` el degradado va del borde de arriba al de abajo de cada rectángulo; con `gradient`
        (filas y0, y1) usa esas alturas. `middle` es la posición de la parada central (colors1)."""
        rects = np.asarray(rects, dtype=np.float32).reshape(-1, 4)
        count = len(rects)
        if not count:
            return
        rows = np.zeros((count, INSTANCE_FLOATS), dtype=np.float32)
        rows[:, RECT] = rects
        rows[:, COLOR0] = _color_rows(colors, count)
        rows[:, COLOR1] = rows[:, COLOR0] if colors1 is None else _color_rows(colors1, count)
        rows[:, COLOR2] = rows[:, COLOR1] if colors2 is None else _color_rows(colors2, count)
        if gradient is None:
            rows[:, 20] = rects[:, 1]
            rows[:, 21] = rects[:, 1] + rects[:, 3]
        else:
            rows[:, 20:22] = np.asarray(gradient, dtype=np.float32).reshape(-1, 2)
        rows[:, 22] = middle
        rows[:, 23] = radius
        rows[:, MODE] = MODE_SHAPE
        self._append(rows, None)

    def add_rect(self, x: float, y: float, width: float, height: float, color: QColor, radius: float = 0.0) -> None:
        self.add_shapes(np.array([[x, y, width, height]]), premultiplied(color), radius=radius)

    def add_gradient(self, x: float, y: float, width: float, height: float, top: QColor, bottom: QColor) -> None:
        """Rectángulo con degradado vertical de `top` (arriba) a `bottom` (abajo)."""
        self.add_shapes(np.array([[x, y, width, height]]), premultiplied(top), colors1=premultiplied(bottom))

    def add_masks(self, key: str, rects: np.ndarray, uvs: np.ndarray, channels: np.ndarray, colors0, colors1,
                  colors2, gradient: np.ndarray, middle: np.ndarray) -> None:
        """Formas tomadas de una máscara (canal 0 rojo, 1 verde o 2 azul de la textura `key`) pintadas con un
        degradado vertical (filas y0, y1 en `gradient`, parada central en `middle`)."""
        rects = np.asarray(rects, dtype=np.float32).reshape(-1, 4)
        count = len(rects)
        if not count:
            return
        rows = np.zeros((count, INSTANCE_FLOATS), dtype=np.float32)
        rows[:, RECT] = rects
        rows[:, UV] = uvs
        rows[:, COLOR0] = _color_rows(colors0, count)
        rows[:, COLOR1] = _color_rows(colors1, count)
        rows[:, COLOR2] = _color_rows(colors2, count)
        rows[:, 20:22] = gradient
        rows[:, 22] = middle
        rows[:, MODE] = MODE_MASK + np.asarray(channels, dtype=np.float32)
        self._append(rows, key)

    def add_images(self, key: str, rects: np.ndarray, uvs: np.ndarray, opacity: float = 1.0,
                   is_transposed: bool = False) -> None:
        """Partes de la imagen premultiplicada `key` (coordenadas de textura 0 a 1) con una opacidad.

        Con `is_transposed` la textura se lee girada: la coordenada u sigue el eje y de la pantalla y la v el eje x,
        así que `uvs` es (v izquierda, u arriba, v derecha, u abajo)."""
        rects = np.asarray(rects, dtype=np.float32).reshape(-1, 4)
        count = len(rects)
        if not count:
            return
        rows = np.zeros((count, INSTANCE_FLOATS), dtype=np.float32)
        rows[:, RECT] = rects
        rows[:, UV] = np.asarray(uvs, dtype=np.float32).reshape(-1, 4)
        rows[:, 11] = opacity
        rows[:, MODE] = MODE_IMAGE_TRANSPOSED if is_transposed else MODE_IMAGE
        self._append(rows, key)

    def add_image(self, key: str, x: float, y: float, width: float, height: float, opacity: float = 1.0) -> None:
        self.add_images(key, np.array([[x, y, width, height]]), np.array([[0.0, 0.0, 1.0, 1.0]]), opacity)

    def translate(self, dx: float, dy: float) -> None:
        """Mueve todo (incluidas las alturas de los degradados); sirve para dibujar una escena dentro de otra."""
        for chunk in self._chunks:
            chunk[:, 0] += dx
            chunk[:, 1] += dy
            chunk[:, 20] += dy
            chunk[:, 21] += dy

    def extend(self, other: QuadBatch) -> None:
        self._chunks.extend(other._chunks)
        self._keys.extend(other._keys)

    def instances(self) -> np.ndarray:
        if not self._chunks:
            return np.zeros((0, INSTANCE_FLOATS), dtype=np.float32)
        return np.ascontiguousarray(np.concatenate(self._chunks), dtype=np.float32)

    def runs(self) -> list[tuple[str | None, int, int]]:
        """Tramos (textura, primera instancia, cantidad) en orden de dibujo."""
        runs: list[list] = []
        start = 0
        for chunk, key in zip(self._chunks, self._keys, strict=False):
            if runs and (key is None or key == runs[-1][0] or runs[-1][0] is None):
                if runs[-1][0] is None:
                    runs[-1][0] = key
                runs[-1][2] += len(chunk)
            else:
                runs.append([key, start, len(chunk)])
            start += len(chunk)
        return [(key, first, count) for key, first, count in runs]


ATLAS_WIDTH = 1024
ATLAS_MAX_HEIGHT = 2048
ATLAS_PADDING = 1


@dataclass(frozen=True)
class AtlasEntry:
    """Lugar de un texto en el atlas: rectángulo en píxeles físicos y medidas lógicas respecto de la línea base."""

    x: int
    y: int
    width: int
    height: int
    logical_width: float
    ascent: float


class TextAtlas:
    """Textos ya rasterizados con QPainter (mismo antialiasing que antes) en una sola imagen-textura.

    Cada texto con su color se dibuja una vez; el atlas se vacía si se llena (se rehace con lo que se pida)."""

    def __init__(self, font: QFont, key: str) -> None:
        self.font = font
        self.key = key
        self.version = 0
        self._ratio = 0.0
        self._entries: dict[tuple[str, int], AtlasEntry] = {}
        self._image = QImage()
        self._cursor_x = self._cursor_y = self._row_height = 0
        self._metrics = QFontMetricsF(font)

    def _reset(self, ratio: float) -> None:
        self._ratio = ratio
        self._entries.clear()
        self._image = QImage(ATLAS_WIDTH, 64, LAYER_FORMAT)
        self._image.setDevicePixelRatio(ratio)
        self._image.fill(0)
        self._cursor_x = self._cursor_y = self._row_height = 0
        self.version += 1

    def entry(self, text: str, color: QColor, ratio: float) -> AtlasEntry:
        """Lugar del texto en el atlas, dibujándolo si hace falta."""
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

    def image(self) -> QImage:
        return self._image

    def add_text(self, batch: QuadBatch, text: str, x: float, baseline: float, color: QColor, ratio: float) -> float:
        """Texto con su línea base en (x, baseline), ajustado al píxel físico; devuelve su ancho lógico."""
        found = self.entry(text, color, ratio)
        left = round(x * ratio) - ATLAS_PADDING
        top = round((baseline - found.ascent) * ratio) - ATLAS_PADDING
        size = QSize(self._image.width(), self._image.height())
        batch.add_images(self.key, np.array([[left / ratio, top / ratio, found.width / ratio, found.height / ratio]]),
                         np.array([[found.x / size.width(), found.y / size.height(),
                                    (found.x + found.width) / size.width(), (found.y + found.height) / size.height()]]))
        return found.logical_width

    def register(self, renderer: QuadRenderer) -> None:
        renderer.set_image(self.key, self._image, self.version)


@dataclass
class _Texture:
    texture: QRhiTexture
    bindings: object
    version: object


def canvas_api() -> QRhiWidget.Api:
    """OpenGL con plataforma gráfica (la comparte con mpv); la API nula sin ella (pruebas sin pantalla)."""
    if QGuiApplication.platformName() in ("offscreen", "minimal"):
        return QRhiWidget.Api.Null
    return QRhiWidget.Api.OpenGL


def _load_shader(name: str) -> QShader:
    path = SHADER_DIR / f"{name}.qsb"
    shader = QShader.fromSerialized(path.read_bytes())
    if not shader.isValid():
        raise RuntimeError(f"Shader inválido o ausente: {path}")
    return shader


class QuadRenderer:
    """Pipeline instanciado, búfer de instancias y texturas de una superficie QRhi."""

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

    def ensure(self, rhi: QRhi, pass_descriptor) -> None:
        """Crea los recursos la primera vez y cada vez que la ventana cambia de QRhi."""
        if rhi is self._rhi and self._pipeline is not None:
            return
        self.release()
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
            raise RuntimeError("No se pudo crear el pipeline de QRhi de las visualizaciones")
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
        """Imagen premultiplicada (RGBA8888) para la textura `key`; se sube solo si cambió `version`."""
        self._images[key] = (image, version)

    def discard_image(self, key: str) -> None:
        """Olvida una imagen que ya no se va a dibujar (por ejemplo una tesela que salió del caché)."""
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
        """Sube imágenes cambiadas, instancias y uniformes; devuelve las instancias para dibujar."""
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
                logger.error("Textura %s sin cargar: se omiten %d cuadriláteros", key, count)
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
    """Superficie QRhi de una visualización: la subclase llena el `QuadBatch` del cuadro en `paint_scene` (y
    registra en el renderer las imágenes que usa); esta clase lo sube y lo dibuja en una sola pasada."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        keep_left_to_right(self)
        self.setApi(canvas_api())
        self.renderer = QuadRenderer()
        self._render_error = ""
        self._error_label: QLabel | None = None

    def clear_color(self) -> QColor:
        return QColor(0, 0, 0, 0)

    def paint_scene(self, batch: QuadBatch, renderer: QuadRenderer) -> None:
        raise NotImplementedError

    def describe_state(self) -> str:
        """Los datos que explican un error de dibujo en el log (la subclase suma los suyos)."""
        return ""

    @property
    def render_error(self) -> str:
        """El error que dejó al visor sin dibujar, vacío si dibuja bien."""
        return self._render_error

    def paint_guarded(self, batch: QuadBatch) -> bool:
        """Llena el cuadro con `paint_scene`. Si falla, lo registra una sola vez con su contexto y deja el visor en
        estado de error (sin volver a dibujar ni a registrar) hasta `clear_render_error`: un fallo de datos no se
        repite 30 veces por segundo ni tumba la app."""
        if self._render_error:
            return False
        try:
            self.paint_scene(batch, self.renderer)
        except Exception as error:
            self._render_error = f"{type(error).__name__}: {error}"
            logger.error("No se pudo dibujar %s (%dx%d, %s): %s", type(self).__name__, self.width(), self.height(),
                         self.describe_state(), self._render_error, exc_info=True)
            QTimer.singleShot(0, self._show_render_error)
            return False
        return True

    def clear_render_error(self) -> None:
        """Los datos cambiaron: el visor vuelve a intentar dibujar."""
        if not self._render_error:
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
        self.renderer.ensure(self.rhi(), self.renderTarget().renderPassDescriptor())

    def render(self, command_buffer: QRhiCommandBuffer) -> None:
        batch = QuadBatch()
        if not self.paint_guarded(batch):
            batch = QuadBatch()
        self.render_batch(command_buffer, batch)

    def render_batch(self, command_buffer: QRhiCommandBuffer, batch: QuadBatch, before_draw=None) -> None:
        """Una pasada: sube lo que cambió, limpia, llama a `before_draw` (dibujo externo, el video) y dibuja."""
        target = self.renderTarget()
        pixel_size = target.pixelSize()
        updates = self.rhi().nextResourceUpdateBatch()
        ratio = pixel_size.width() / max(1, self.width())
        self.renderer.prepare(updates, batch, self.width(), self.height(), ratio)
        command_buffer.beginPass(target, self.clear_color(), QRhiDepthStencilClearValue(1.0, 0), updates)
        if before_draw is not None:
            before_draw(command_buffer)
        self.renderer.draw(command_buffer, batch, pixel_size)
        command_buffer.endPass()

    def releaseResources(self) -> None:
        self.renderer.release()
