"""Teselas del espectrograma CQT (analysis/cqt.json): carga perezosa en segundo plano y color."""
from __future__ import annotations

import json
import logging
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QRectF, Signal
from PySide6.QtGui import QImage

from piano_lab.app.workers import KeyedTasks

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
    """Tabla de 256 colores RGBA: negro (silencio) a amarillo claro (energía máxima)."""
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
class SpectrogramInfo:
    duration: float
    pixels_per_second: float
    tile_seconds: float
    tiles: tuple[str, ...]


def read_spectrogram_info(path: Path) -> SpectrogramInfo:
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("version") != 1:
        raise ValueError(f"{path}: versión de cqt.json no soportada: {document.get('version')}")
    return SpectrogramInfo(
        duration=float(document["duration"]),
        pixels_per_second=float(document["pixelsPerSecond"]),
        tile_seconds=float(document["tileSeconds"]),
        tiles=tuple(document["tiles"]),
    )


def colorize_gray_image(gray: QImage) -> QImage:
    """Aplica el mapa de color a una imagen en escala de grises."""
    converted = gray.convertToFormat(QImage.Format.Format_Grayscale8)
    height, width = converted.height(), converted.width()
    raw = np.frombuffer(converted.constBits(), dtype=np.uint8, count=converted.bytesPerLine() * height)
    pixels = raw.reshape(height, converted.bytesPerLine())[:, :width]
    colored = np.ascontiguousarray(COLOR_TABLE[pixels])
    return QImage(colored.data, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()


def read_tile_image(path: Path) -> QImage:
    """Lee y colorea una tesela; corre en un hilo de trabajo (QImage se puede usar fuera del hilo de la interfaz)."""
    gray = QImage(str(path))
    if gray.isNull():
        raise ValueError(f"No se pudo cargar la tesela {path}")
    return colorize_gray_image(gray)


class SpectrogramTiles(QObject):
    """Teselas CQT alineadas en tiempo; el alto de cada una cubre las 88 teclas (21 a 108).

    Una tesela que no está en memoria se pide a un hilo de trabajo y `tile_loaded` avisa cuando llega; mientras
    tanto no se dibuja. También se pide por adelantado la siguiente a las visibles, para que el avance no la espere."""

    tile_loaded = Signal(int)

    def __init__(self, directory: Path, info: SpectrogramInfo) -> None:
        super().__init__()
        self.directory = directory
        self.info = info
        self._cache: OrderedDict[int, QImage | None] = OrderedDict()
        self.tasks = KeyedTasks("cargar una tesela del espectrograma", self)
        self.tasks.finished.connect(self._on_tile_read)
        self.tasks.failed.connect(self._on_tile_failed)

    @classmethod
    def load(cls, directory: Path) -> SpectrogramTiles | None:
        """None si todavía no hay análisis; un cqt.json roto se informa por log y se trata como ausente."""
        index = directory / "cqt.json"
        if not index.is_file():
            return None
        try:
            return cls(directory, read_spectrogram_info(index))
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as error:
            logger.error("No se pudo leer %s: %s", index, error)
            return None

    def tile_image(self, index: int) -> QImage | None:
        """La tesela si ya está en memoria; si no, la pide en segundo plano y devuelve None."""
        if index in self._cache:
            self._cache.move_to_end(index)
            return self._cache[index]
        self.request_tile(index)
        return None

    def request_tile(self, index: int) -> None:
        if 0 <= index < len(self.info.tiles) and index not in self._cache:
            self.tasks.submit(index, read_tile_image, self.directory / self.info.tiles[index])

    def cancel(self) -> None:
        """Descarta las lecturas pendientes (por ejemplo al reemplazar el análisis)."""
        self.tasks.cancel_all()

    def _store(self, index: int, image: QImage | None) -> None:
        self._cache[index] = image
        while len(self._cache) > MAX_CACHED_TILES:
            self._cache.popitem(last=False)

    def _on_tile_read(self, index: int, image: QImage) -> None:
        self._store(index, image)
        self.tile_loaded.emit(index)

    def _on_tile_failed(self, index: int, message: str) -> None:
        """La falla ya quedó en el log del hilo de trabajo; se recuerda para no reintentarla en cada cuadro."""
        logger.error("Tesela %s del espectrograma sin dibujar: %s", index, message)
        self._store(index, None)

    def visible_tile_indexes(self, start: float, end: float) -> range:
        first = max(0, int(start // self.info.tile_seconds))
        last = min(len(self.info.tiles) - 1, int(end // self.info.tile_seconds))
        return range(first, last + 1)

    def placements(self, plot: QRectF, window_start: float, window_end: float) -> list[TilePlacement]:
        """Dónde va cada tesela visible ya cargada: x en segundos de video, y cubre todo el alto del área (88
        teclas); coordenadas de textura de 0 a 1 de la parte que se ve."""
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
            target = (plot.left() + (visible_start - window_start) * seconds_to_x, plot.top(),
                      (visible_end - visible_start) * seconds_to_x, plot.height())
            placed.append(TilePlacement(index, target, (u0, 0.0, u1, 1.0)))
        self.request_tile(visible.stop)
        return placed
