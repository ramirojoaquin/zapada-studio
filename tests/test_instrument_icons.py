"""Own instrument icons: each SVG is valid and not empty, the list of ids matches the catalog,
the theme color reaches the drawing and the family fallback works."""
from __future__ import annotations

import re

import pytest
from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

from zapada.app.ui import theme
from zapada.app.ui.instrument_icons import FAMILY_ICON_DIR, INSTRUMENT_ICON_DIR, instrument_icon, instrument_icon_path

# Catalog ids: 84 instruments, 3 of them generic viewers.
INSTRUMENT_IDS = (
    "piano", "organ", "synthesizer", "harpsichord", "melodica", "piano-accordion", "stradella-accordion",
    "button-accordion", "bandoneon", "harp",
    "guitar", "guitar-7-string", "guitar-12-string", "bass-4-string", "bass-5-string", "bass-6-string",
    "fretless-bass", "ukulele", "baritone-ukulele", "mandolin", "banjo-5-string", "charango", "cuatro",
    "irish-bouzouki", "cavaquinho",
    "violin", "viola", "cello", "double-bass",
    "flute", "piccolo", "alto-flute", "bass-flute", "recorder-sopranino", "recorder-soprano", "recorder-alto",
    "recorder-tenor", "quena", "clarinet-bb", "clarinet-a", "clarinet-eb", "bass-clarinet", "oboe", "english-horn",
    "bassoon", "contrabassoon", "soprano-sax", "alto-sax", "tenor-sax", "baritone-sax",
    "trumpet-bb", "trumpet-c", "flugelhorn", "french-horn", "trombone-tenor", "bass-trombone", "euphonium", "tuba",
    "diatonic-harmonica", "chromatic-harmonica-12", "chromatic-harmonica-16",
    "drum-kit", "percussion", "congas", "bongos", "timbales", "cajon", "bombo-leguero", "guiro-maracas-claves-cowbell",
    "timpani", "xylophone", "marimba", "vibraphone", "glockenspiel",
    "soprano", "mezzo-soprano", "contralto", "tenor", "baritone", "bass", "choir",
    "staff", "tablature", "roll",
)
FAMILY_IDS = (
    "keyboard", "fretted", "bowed", "woodwind", "brass", "harmonica", "percussion", "voice", "generic",
)


def _render_pixels(renderer: QSvgRenderer, size: int = 24) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    return image


def _svg_files(directory):
    return sorted(path for path in directory.glob("*.svg"))


def test_instrument_files_match_catalog_ids():
    stems = {path.stem for path in _svg_files(INSTRUMENT_ICON_DIR)}
    assert stems == set(INSTRUMENT_IDS)
    assert len(INSTRUMENT_IDS) == 84


def test_family_files_match_catalog_families():
    stems = {path.stem for path in _svg_files(FAMILY_ICON_DIR)}
    assert stems == set(FAMILY_IDS)


@pytest.mark.parametrize("svg_path", _svg_files(INSTRUMENT_ICON_DIR) + _svg_files(FAMILY_ICON_DIR),
                         ids=lambda path: path.stem)
def test_svg_is_valid_and_draws_something(qapp, svg_path):
    renderer = QSvgRenderer(QByteArray(svg_path.read_bytes()))
    assert renderer.isValid()
    image = _render_pixels(renderer)
    drawn_pixels = sum(1 for x in range(image.width()) for y in range(image.height()) if image.pixelColor(x, y).alpha())
    assert drawn_pixels > 20


@pytest.mark.parametrize("svg_path", _svg_files(INSTRUMENT_ICON_DIR) + _svg_files(FAMILY_ICON_DIR),
                         ids=lambda path: path.stem)
def test_svg_uses_only_monochrome_currentcolor(svg_path):
    text = svg_path.read_text(encoding="utf-8")
    assert "currentColor" in text
    assert not re.search(r'(fill|stroke|style|color)="?#', text)
    assert not re.search(r"<(metadata|style)\b|<!--|inkscape|sodipodi", text)
    assert 'viewBox="0 0 24 24"' in text


def test_fallback_to_family_icon_for_unknown_instrument():
    assert instrument_icon_path("no-such-instrument", "keyboard") == FAMILY_ICON_DIR / "keyboard.svg"
    assert instrument_icon_path("guitar", "fretted") == INSTRUMENT_ICON_DIR / "guitar.svg"


def test_icon_takes_requested_color(qapp):
    color = QColor("#fa9b1d")
    icon = instrument_icon("violin", "bowed", color)
    pixmap = icon.pixmap(48, 48).toImage()
    opaque_colors = {
        pixmap.pixelColor(x, y).name()
        for x in range(pixmap.width()) for y in range(pixmap.height())
        if pixmap.pixelColor(x, y).alpha() == 255
    }
    assert opaque_colors == {color.name()}


def test_icon_defaults_to_theme_text_color(qapp):
    icon = instrument_icon("tuba", "brass")
    pixmap = icon.pixmap(48, 48).toImage()
    assert any(pixmap.pixelColor(x, y).name() == theme.TEXT.name() for x in range(48) for y in range(48))


def test_icon_has_every_size(qapp):
    icon = instrument_icon("flute", "woodwind")
    sizes = {(size.width(), size.height()) for size in icon.availableSizes()}
    assert {(16, 16), (24, 24), (32, 32), (48, 48)} <= sizes
