"""La marca de Zapada Studio dentro de la app: el ícono de la ventana y el logo completo (wordmark). Los archivos los
genera `scripts/build-brand.py` y viven en `assets/`; acá solo se leen."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QGuiApplication, QIcon, QPainter, QPixmap, QShowEvent
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QLabel, QWidget

from zapada.app.ui import theme
from zapada.project import PROJECT_ROOT

ASSETS_DIR = PROJECT_ROOT / "assets"
BRAND_DIR = ASSETS_DIR / "brand"
ICON_SVG_PATH = ASSETS_DIR / "zapada.svg"
ICON_PNG_PATHS = sorted(BRAND_DIR.joinpath("png").glob("zapada-icon-*.png"))
MARK_PATH = BRAND_DIR / "zapada-mark.svg"
WORDMARK_PATH = BRAND_DIR / "zapada-studio-dark.svg"
WORDMARK_LIGHT_PATH = BRAND_DIR / "zapada-studio-light.svg"
WORDMARK_NAME = "Zapada Studio"


def app_icon() -> QIcon:
    """El ícono de la app: el SVG y cada PNG de la marca, para que Qt elija el que mejor entra en cada tamaño."""
    result = QIcon()
    for path in (ICON_SVG_PATH, *ICON_PNG_PATHS):
        result.addFile(str(path))
    return result


@lru_cache(maxsize=16)
def render_svg(path_text: str, height: int, device_pixel_ratio: float) -> QPixmap:
    """Dibuja un SVG a la altura dada en puntos, con los píxeles que pide la pantalla, así que no se ve borroso."""
    renderer = QSvgRenderer(path_text)
    natural = renderer.defaultSize()
    width = max(1, round(height * natural.width() / natural.height()))
    pixmap = QPixmap(round(width * device_pixel_ratio), round(height * device_pixel_ratio))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter, QRectF(pixmap.rect()))
    painter.end()
    pixmap.setDevicePixelRatio(device_pixel_ratio)
    return pixmap


def wordmark_path() -> Path:
    """El logo completo que va con el tema vigente: el de fondos claros o el de fondos oscuros."""
    return WORDMARK_LIGHT_PATH if theme.is_light() else WORDMARK_PATH


def wordmark_pixmap(height: int, device_pixel_ratio: float = 1.0) -> QPixmap:
    return render_svg(str(wordmark_path()), height, device_pixel_ratio)


def mark_pixmap(height: int, device_pixel_ratio: float = 1.0) -> QPixmap:
    return render_svg(str(MARK_PATH), height, device_pixel_ratio)


def screen_pixel_ratio() -> float:
    screen = QGuiApplication.primaryScreen()
    return screen.devicePixelRatio() if screen else 1.0


class WordmarkLabel(QLabel):
    """El logo completo como una etiqueta; se vuelve a dibujar al mostrarse (si cambió la densidad de la pantalla) y
    cuando cambia el tema (el logo de fondos claros o el de oscuros)."""

    def __init__(self, height: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.logo_height = height
        self.setAccessibleName(WORDMARK_NAME)
        self.setToolTip(WORDMARK_NAME)
        self.source_path = wordmark_path()
        self._draw(screen_pixel_ratio())
        theme.palette_notifier.changed.connect(self._redraw)

    def _redraw(self) -> None:
        self._draw(self.devicePixelRatioF())

    def _draw(self, device_pixel_ratio: float) -> None:
        self.source_path = wordmark_path()
        pixmap = render_svg(str(self.source_path), self.logo_height, device_pixel_ratio)
        self.setPixmap(pixmap)
        self.setFixedSize(QSize(round(pixmap.width() / device_pixel_ratio), self.logo_height))

    def showEvent(self, event: QShowEvent) -> None:
        self._draw(self.devicePixelRatioF())
        super().showEvent(event)
