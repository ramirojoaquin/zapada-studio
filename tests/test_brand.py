"""La marca dentro de la app: los archivos existen, el ícono trae todos los tamaños y el logo se dibuja a 1x y a 2x."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QSize

from zapada.app.ui import brand

PNG_SIZES = {16, 32, 48, 64, 128, 256, 512}


def test_cada_archivo_de_la_marca_existe():
    for path in (brand.ICON_SVG_PATH, brand.MARK_PATH, brand.WORDMARK_PATH, *brand.ICON_PNG_PATHS):
        assert path.is_file(), path
    assert {int(path.stem.removeprefix("zapada-icon-")) for path in brand.ICON_PNG_PATHS} == PNG_SIZES


def test_el_icono_de_la_app_no_es_nulo_y_trae_los_tamanos_de_los_png(qtbot):
    icon = brand.app_icon()
    assert not icon.isNull()
    for pixels in PNG_SIZES:
        assert not icon.pixmap(QSize(pixels, pixels)).isNull()
        assert icon.actualSize(QSize(pixels, pixels)) == QSize(pixels, pixels)


@pytest.mark.parametrize("ratio", [1.0, 2.0])
def test_el_logo_se_dibuja_con_los_pixeles_de_la_pantalla(qtbot, ratio):
    pixmap = brand.wordmark_pixmap(30, ratio)
    assert not pixmap.isNull()
    assert pixmap.height() == round(30 * ratio)
    assert pixmap.devicePixelRatio() == ratio
    image = pixmap.toImage()
    assert any(image.pixelColor(x, y).alpha() > 0 for x in range(image.width()) for y in range(image.height()))


def test_el_logo_repetido_sale_del_cache(qtbot):
    assert brand.wordmark_pixmap(30, 1.0) is brand.wordmark_pixmap(30, 1.0)
