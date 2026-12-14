"""High contrast variant of the theme: text and borders at 7:1 (WCAG AAA) in both themes and with both palettes,
thicker focus outlines, outlined notes, and the setting that remembers it."""
from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor

from zapada.app.settings import AppSettings
from zapada.app.startup import HIGH_CONTRAST_KEY, read_early_preferences
from zapada.app.ui import color_palettes, theme
from zapada.app.ui import style_sheet as style_sheet_module
from zapada.app.ui.gpu import outline_rects

AAA = 7.0
TEXT_TOKENS = ("TEXT", "TEXT_MUTED", "TEXT_FAINT", "TEXT_DISABLED", "ACCENT_TEXT", "SKY")
LINE_TOKENS = ("BORDER", "BORDER_STRONG")
BACKGROUND_TOKENS = ("BACKGROUND", "SURFACE", "SURFACE_RAISED")


@pytest.fixture(autouse=True)
def restore_defaults(qapp):
    yield
    theme.apply_high_contrast(False)
    theme.apply_palette(color_palettes.STANDARD)
    theme.apply_theme(theme.DARK)


def ratio(foreground: str, background: str) -> float:
    return color_palettes.contrast_ratio(foreground, background)


def token(name: str) -> QColor:
    return getattr(theme, name)


@pytest.mark.parametrize("theme_name", [theme.DARK, theme.LIGHT])
@pytest.mark.parametrize("palette", color_palettes.PALETTE_NAMES)
def test_text_and_lines_reach_7_to_1_against_every_background(theme_name, palette):
    theme.apply_theme(theme_name)
    theme.apply_palette(palette)
    theme.apply_high_contrast(True)
    for background in BACKGROUND_TOKENS:
        for name in TEXT_TOKENS + LINE_TOKENS:
            assert token(name).alpha() == 255, f"{name} is translucent"
            assert ratio(token(name).name(), token(background).name()) >= AAA, (theme_name, palette, name, background)


@pytest.mark.parametrize("theme_name", [theme.DARK, theme.LIGHT])
def test_the_octave_labels_are_readable_on_the_white_keys(theme_name):
    theme.apply_theme(theme_name)
    theme.apply_high_contrast(True)
    for key in ("KEY_WHITE", "KEY_WHITE_SHADE"):
        assert ratio(token("KEY_LABEL").name(), token(key).name()) >= AAA, (theme_name, key)


@pytest.mark.parametrize("theme_name", [theme.DARK, theme.LIGHT])
@pytest.mark.parametrize("palette", color_palettes.PALETTE_NAMES)
def test_the_data_colors_stay_readable_in_high_contrast(theme_name, palette):
    theme.apply_theme(theme_name)
    theme.apply_palette(palette)
    theme.apply_high_contrast(True)
    background = theme.BACKGROUND.name()
    for name in ("RIGHT_HAND", "LEFT_HAND", "SUCCESS", "DANGER"):
        assert ratio(token(name).name(), background) >= color_palettes.HIGH_CONTRAST_GRAPHIC, (theme_name, name)
    for color in theme.TRACK_COLORS.values():
        assert ratio(color.name(), background) >= color_palettes.HIGH_CONTRAST_GRAPHIC, (theme_name, color.name())


def test_high_contrast_is_lighter_on_dark_and_darker_on_light_and_reverts():
    theme.apply_theme(theme.DARK)
    standard_text = theme.TEXT_FAINT.name()
    theme.apply_high_contrast(True)
    assert theme.is_high_contrast()
    assert theme.BACKGROUND.name() == "#000000" and theme.TEXT.name() == "#ffffff"
    theme.apply_high_contrast(False)
    assert not theme.is_high_contrast() and theme.TEXT_FAINT.name() == standard_text
    theme.apply_theme(theme.LIGHT)
    theme.apply_high_contrast(True)
    assert theme.BACKGROUND.name() == "#ffffff" and theme.TEXT.name() == "#000000"


def test_high_contrast_keeps_the_palette_choice():
    theme.apply_palette(color_palettes.COLORBLIND)
    theme.apply_high_contrast(True)
    assert theme.active_palette() == color_palettes.COLORBLIND
    colorblind_hand = theme.RIGHT_HAND.name()
    theme.apply_palette(color_palettes.STANDARD)
    assert theme.RIGHT_HAND.name() != colorblind_hand
    theme.apply_high_contrast(False)
    theme.apply_palette(color_palettes.COLORBLIND)
    assert theme.RIGHT_HAND.name() == "#e69f00"


def test_the_change_is_announced_so_the_viewers_repaint(qtbot):
    with qtbot.waitSignal(theme.palette_notifier.changed):
        theme.apply_high_contrast(True)
    revision = theme.revision()
    theme.apply_high_contrast(False)
    assert theme.revision() != revision


def test_the_focus_outline_is_thicker_and_the_style_sheet_uses_it():
    normal = style_sheet_module.build_style_sheet()
    assert theme.focus_border_width() == theme.FOCUS_WIDTH
    theme.apply_high_contrast(True)
    assert theme.focus_border_width() == theme.HIGH_CONTRAST_FOCUS_WIDTH > theme.FOCUS_WIDTH
    strong = style_sheet_module.build_style_sheet()
    assert f"{theme.HIGH_CONTRAST_FOCUS_WIDTH}px solid" in strong
    assert strong != normal


def test_notes_get_an_outline_only_in_high_contrast():
    rects = np.array([[10.0, 20.0, 30.0, 8.0]])
    assert theme.note_outline_width() == 0.0 and outline_rects(rects) is None
    theme.apply_high_contrast(True)
    width = theme.note_outline_width()
    assert width > 0
    grown = outline_rects(rects)
    assert grown.tolist() == [[10.0 - width, 20.0 - width, 30.0 + 2 * width, 8.0 + 2 * width]]
    assert ratio(theme.NOTE_OUTLINE.name(), theme.BACKGROUND.name()) >= AAA


def test_the_setting_is_off_by_default_and_remembered(tmp_path):
    path = str(tmp_path / "settings.ini")
    settings = AppSettings(QSettings(path, QSettings.Format.IniFormat))
    assert settings.high_contrast is False
    assert read_early_preferences(QSettings(path, QSettings.Format.IniFormat)).is_high_contrast is False
    settings.high_contrast = True
    settings.store.sync()
    assert AppSettings(QSettings(path, QSettings.Format.IniFormat)).high_contrast is True
    assert read_early_preferences(QSettings(path, QSettings.Format.IniFormat)).is_high_contrast is True
    assert HIGH_CONTRAST_KEY == "interface/high_contrast"


@pytest.mark.parametrize("background", ["#000000", "#ffffff"])
@pytest.mark.parametrize("palette", [color_palettes.STANDARD_PALETTE, color_palettes.COLORBLIND_PALETTE])
def test_the_high_contrast_variant_of_a_palette_reaches_its_minimums_and_keeps_the_hue(palette, background):
    variant = color_palettes.high_contrast_variant(palette, background)
    for name in ("right_hand", "left_hand", "compare", "compare_second"):
        assert ratio(getattr(variant, name), background) >= color_palettes.HIGH_CONTRAST_GRAPHIC
    for name in ("success", "danger", "right_hand_sounding", "left_hand_sounding"):
        assert ratio(getattr(variant, name), background) >= color_palettes.HIGH_CONTRAST_TEXT
    assert set(variant.tracks) == set(palette.tracks) and set(variant.families) == set(palette.families)
    for name, value in variant.tracks.items():
        assert ratio(value, background) >= color_palettes.HIGH_CONTRAST_GRAPHIC, name


def test_a_color_that_already_contrasts_is_not_touched():
    assert color_palettes.reach_contrast("#FFFFFF", "#000000", 7.0) == "#ffffff"
    assert ratio(color_palettes.reach_contrast("#555555", "#000000", 7.0), "#000000") >= 7.0
    assert ratio(color_palettes.reach_contrast("#aaaaaa", "#ffffff", 7.0), "#ffffff") >= 7.0
