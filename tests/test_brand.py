"""La marca dentro de la app: los archivos existen, el ícono trae todos los tamaños y el logo se dibuja a 1x y a 2x."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QSize

from zapada.app.ui import brand

PNG_SIZES = {16, 32, 48, 64, 128, 256, 512}


def test_each_brand_file_exists():
    for path in (brand.ICON_SVG_PATH, brand.MARK_PATH, brand.WORDMARK_PATH, *brand.ICON_PNG_PATHS):
        assert path.is_file(), path
    assert {int(path.stem.removeprefix("zapada-icon-")) for path in brand.ICON_PNG_PATHS} == PNG_SIZES


def test_the_app_icon_is_not_null_and_carries_the_png_sizes(qtbot):
    icon = brand.app_icon()
    assert not icon.isNull()
    for pixels in PNG_SIZES:
        assert not icon.pixmap(QSize(pixels, pixels)).isNull()
        assert icon.actualSize(QSize(pixels, pixels)) == QSize(pixels, pixels)


@pytest.mark.parametrize("ratio", [1.0, 2.0])
def test_the_logo_is_drawn_with_the_screen_pixels(qtbot, ratio):
    pixmap = brand.wordmark_pixmap(30, ratio)
    assert not pixmap.isNull()
    assert pixmap.height() == round(30 * ratio)
    assert pixmap.devicePixelRatio() == ratio
    image = pixmap.toImage()
    assert any(image.pixelColor(x, y).alpha() > 0 for x in range(image.width()) for y in range(image.height()))


def test_the_repeated_logo_comes_from_the_cache(qtbot):
    assert brand.wordmark_pixmap(30, 1.0) is brand.wordmark_pixmap(30, 1.0)
