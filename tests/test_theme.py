"""Dark theme style sheet: the indicator of the check boxes and radio buttons is also visible when unchecked."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QCheckBox, QDialog, QRadioButton, QVBoxLayout

from zapada.app.ui import color_palettes, theme
from zapada.app.ui import style_sheet as style_sheet_module


def rule_body(style_sheet: str, selector: str) -> str:
    """The body of the first rule whose selector list includes `selector`."""
    without_comments = re.sub(r"/\*.*?\*/", "", style_sheet, flags=re.DOTALL)
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", without_comments):
        if selector in (part.strip() for part in selectors.split(",")):
            return body
    raise AssertionError(f"The style sheet does not define {selector}")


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
    """On the dialog surface, the border of the unchecked indicator is distinguishable from the background."""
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


def test_changing_the_palette_restyles_the_application(qapp, monkeypatch):
    """The application style sheet follows the active palette, not only the theme. The sheet is captured instead of
    set: setting it restyles every widget the other tests left alive, which costs minutes and checks nothing more."""
    applied_sheets = []
    monkeypatch.setattr(theme, "_apply_to_application",
                        lambda _application, _is_deferred=False: applied_sheets.append(
                            style_sheet_module.build_style_sheet()))
    try:
        theme.apply_palette(color_palettes.COLORBLIND)
        assert theme.DANGER.name() in applied_sheets[-1]
    finally:
        theme.apply_palette(color_palettes.STANDARD)
