"""Hoja de estilos del tema oscuro: el indicador de las casillas y de los botones de opción se ve también sin tildar."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QCheckBox, QDialog, QRadioButton, QVBoxLayout

from zapada.app.ui import color_palettes, theme
from zapada.app.ui import style_sheet as style_sheet_module


def rule_body(style_sheet: str, selector: str) -> str:
    """El cuerpo de la primera regla cuya lista de selectores incluye `selector`."""
    without_comments = re.sub(r"/\*.*?\*/", "", style_sheet, flags=re.DOTALL)
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", without_comments):
        if selector in (part.strip() for part in selectors.split(",")):
            return body
    raise AssertionError(f"La hoja de estilos no define {selector}")


@pytest.mark.parametrize("widget", ["QCheckBox", "QRadioButton"])
def test_style_sheet_draws_unchecked_indicator(widget):
    style_sheet = style_sheet_module.build_style_sheet()
    indicator = rule_body(style_sheet, f"{widget}::indicator")
    assert f"border: 1px solid {theme.TEXT_FAINT.name()}" in indicator
    assert "width: 14px" in indicator and "height: 14px" in indicator
    assert "image: none" in rule_body(style_sheet, f"{widget}::indicator:unchecked")


@pytest.mark.parametrize("widget, mark", [("QCheckBox", "check"), ("QRadioButton", "dot")])
def test_checked_indicator_images_exist(widget, mark):
    style_sheet = style_sheet_module.build_style_sheet()
    for state in ("checked", "checked:disabled"):
        body = rule_body(style_sheet, f"{widget}::indicator:{state}")
        path = Path(re.search(r"url\(([^)]+)\)", body).group(1))
        assert path.is_file() and path.name.startswith(f"{mark}-")


@pytest.mark.parametrize("widget_class", [QCheckBox, QRadioButton])
def test_unchecked_indicator_is_visible_on_dialog(qtbot, qapp, widget_class):
    """Sobre la superficie del diálogo, el borde del indicador sin tildar se distingue del fondo."""
    previous = qapp.styleSheet()
    qapp.setStyleSheet(style_sheet_module.build_style_sheet())
    try:
        dialog = QDialog()
        qtbot.addWidget(dialog)
        button = widget_class("Casilla")
        QVBoxLayout(dialog).addWidget(button)
        dialog.show()
        qtbot.waitExposed(dialog)
        image = button.grab().toImage()
        indicator_height = 14
        top = (image.height() - indicator_height) // 2
        pixels = {QColor(image.pixel(x, y)).name() for x in range(16) for y in range(top, top + indicator_height)}
        assert theme.TEXT_FAINT.name() in pixels or any(
            QColor(name).lightness() > theme.SURFACE.lightness() + 40 for name in pixels)
    finally:
        qapp.setStyleSheet(previous)


def test_changing_the_palette_restyles_the_application(qapp):
    """The application style sheet follows the active palette, not only the theme."""
    previous = qapp.styleSheet()
    theme.apply_theme(theme.DARK, qapp)
    try:
        theme.apply_palette(color_palettes.COLORBLIND)
        assert theme.DANGER.name() in qapp.styleSheet()
    finally:
        theme.apply_palette(color_palettes.STANDARD)
        theme.apply_theme(theme.DARK, qapp)
        qapp.setStyleSheet(previous)
