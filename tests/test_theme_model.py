"""Modelo de temas: la tabla de tokens oscuro y claro, el cambio en vivo en el mismo objeto, seguir al sistema y el
contraste de textos y gráficos en los dos temas."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QPalette
from PySide6.QtWidgets import QLabel

from zapada.app.ui import color_palettes, theme
from zapada.app.ui.color_palettes import contrast_ratio

TOKENS_JSON = Path(__file__).resolve().parents[1] / "assets" / "brand" / "tokens" / "tokens.json"
BODY_TEXT = 4.5
GRAPHIC = 3.0


@pytest.fixture(autouse=True)
def dark_theme(qapp):
    theme.apply_theme(theme.DARK, qapp)
    theme.apply_palette(color_palettes.STANDARD)
    yield
    theme.apply_theme(theme.DARK, qapp)
    theme.apply_palette(color_palettes.STANDARD)


def test_cada_token_tiene_valor_oscuro_y_claro_y_su_alias_es_el_mismo_objeto():
    for name, values in theme.THEME_TOKENS.items():
        assert len(values) == len(theme.THEMES), name
        if not name.startswith("SECTION_"):
            assert getattr(theme, name) is theme._tokens[name], name
    assert all(color in theme._tokens.values() for color in theme.SECTION_COLORS)


def test_el_tema_oscuro_conserva_los_valores_de_siempre():
    assert theme.BACKGROUND.name() == "#14100d"
    assert theme.ACCENT.name() == "#fa9b1d"
    assert theme.ACCENT_TEXT.name() == theme.ACCENT.name()
    assert theme.FRETBOARD.name() == "#1b1714"
    assert theme.NOTE_GLOW.name() == "#ffffff"


def test_cambiar_de_tema_cambia_cada_color_en_el_mismo_objeto_y_avisa(qapp, qtbot):
    background, right_hand = theme.BACKGROUND, theme.RIGHT_HAND
    with qtbot.waitSignal(theme.palette_notifier.changed):
        theme.apply_theme(theme.LIGHT, qapp)
    assert theme.BACKGROUND is background and background.name() == "#f9f3ef"
    assert theme.is_light() and theme.theme_choice() == theme.LIGHT
    assert right_hand.name() == color_palettes.LIGHT_PALETTES[color_palettes.STANDARD].right_hand
    assert qapp.palette().color(QPalette.ColorRole.Window).name() == "#f9f3ef"
    assert "#a16002" in qapp.styleSheet()
    theme.apply_theme(theme.DARK, qapp)
    assert background.name() == "#14100d" and right_hand.name() == "#fa9b1d"


def test_la_paleta_de_daltonismo_tiene_su_variante_clara(qapp):
    theme.apply_palette(color_palettes.COLORBLIND)
    assert theme.RIGHT_HAND.name() == "#e69f00"
    theme.apply_theme(theme.LIGHT, qapp)
    assert theme.RIGHT_HAND.name() == color_palettes.COLORBLIND_LIGHT_COLORS["#e69f00"]
    assert theme.active_palette() == color_palettes.COLORBLIND


def test_la_revision_sube_con_cada_cambio_de_tema_o_de_paleta(qapp):
    before = theme.revision()
    theme.apply_theme(theme.LIGHT, qapp)
    theme.apply_palette(color_palettes.COLORBLIND)
    assert theme.revision() >= before + 2


def test_las_hojas_atadas_se_rehacen_con_el_tema(qapp, qtbot):
    label = QLabel()
    qtbot.addWidget(label)
    theme.style_label(label, theme.ui_font(), theme.TEXT_MUTED)
    assert "#afaaa5" in label.styleSheet()
    theme.apply_theme(theme.LIGHT, qapp)
    assert "#56524e" in label.styleSheet()
    theme.bind_style_sheet(label, lambda: f"color: {theme.DANGER.name()};")
    theme.apply_theme(theme.DARK, qapp)
    assert label.styleSheet() == f"color: {theme.DANGER.name()};"


def test_segun_el_sistema_sigue_el_esquema_y_sus_cambios(qapp, monkeypatch):
    scheme = {"value": theme.DARK}
    monkeypatch.setattr(theme, "system_theme", lambda: scheme["value"])
    theme.apply_theme(theme.SYSTEM, qapp)
    assert theme.active_theme() == theme.DARK and theme.theme_choice() == theme.SYSTEM
    scheme["value"] = theme.LIGHT
    QGuiApplication.styleHints().colorSchemeChanged.emit(Qt.ColorScheme.Light)
    assert theme.active_theme() == theme.LIGHT
    theme.apply_theme(theme.DARK, qapp)
    scheme["value"] = theme.LIGHT
    QGuiApplication.styleHints().colorSchemeChanged.emit(Qt.ColorScheme.Light)
    assert theme.active_theme() == theme.DARK, "con un tema fijo el sistema no lo cambia"


def test_el_sistema_sin_esquema_es_oscuro(qapp):
    if QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Unknown:
        assert theme.system_theme() == theme.DARK
    assert theme.resolve_theme(theme.LIGHT) == theme.LIGHT


def test_un_tema_desconocido_es_un_error(qapp):
    with pytest.raises(ValueError):
        theme.apply_theme("sepia", qapp)


def _semantic_light() -> dict[str, str]:
    tokens = json.loads(TOKENS_JSON.read_text(encoding="utf-8"))

    def resolve(value: str) -> str:
        if not value.startswith("{"):
            return value
        node = tokens
        for part in value.strip("{}").split("."):
            node = node[part]
        return resolve(node["$value"])

    return {name: resolve(entry["$value"]).lower() for name, entry in tokens["semantic"]["light"].items()
            if isinstance(entry, dict) and "$value" in entry}


def test_el_tema_claro_sale_de_los_tokens_de_la_marca(qapp):
    semantic = _semantic_light()
    theme.apply_theme(theme.LIGHT, qapp)
    pairs = {"background": theme.BACKGROUND, "surface": theme.SURFACE, "surface-raised": theme.SURFACE_RAISED,
             "surface-hover": theme.SURFACE_HOVER, "border": theme.BORDER, "border-strong": theme.BORDER_STRONG,
             "text": theme.TEXT, "text-muted": theme.TEXT_MUTED, "text-faint": theme.TEXT_FAINT,
             "accent": theme.ACCENT, "accent-hover": theme.ACCENT_HOVER, "accent-pressed": theme.ACCENT_PRESSED,
             "on-accent": theme.ON_ACCENT, "link": theme.ACCENT_TEXT, "structure": theme.SKY}
    assert {name: color.name() for name, color in pairs.items()} == {name: semantic[name] for name in pairs}


@pytest.mark.parametrize("name", [theme.DARK, theme.LIGHT])
def test_contraste_de_textos_y_graficos(qapp, name):
    """Texto de cuerpo 4,5:1 sobre el fondo y las superficies; texto secundario sobre lo elevado, glifos y gráficos
    3:1 (WCAG 1.4.3 y 1.4.11)."""
    theme.apply_theme(name, qapp)
    grounds = (theme.BACKGROUND, theme.SURFACE, theme.SURFACE_RAISED)
    failures = []

    def check(foreground, background, minimum, label):
        ratio = contrast_ratio(foreground.name(), background.name())
        if ratio < minimum:
            failures.append(f"{label} sobre {background.name()}: {ratio:.2f}")

    for ground in grounds:
        check(theme.TEXT, ground, BODY_TEXT, "TEXT")
        check(theme.TEXT_MUTED, ground, BODY_TEXT, "TEXT_MUTED")
        check(theme.TEXT_FAINT, ground, GRAPHIC, "TEXT_FAINT")
        check(theme.PLAYHEAD, ground, GRAPHIC, "PLAYHEAD")
        check(theme.SKY, ground, GRAPHIC, "SKY")
        check(theme.ANNOTATION, ground, GRAPHIC, "ANNOTATION")
    for ground in grounds[:2]:
        for label in ("TEXT_FAINT", "ACCENT_TEXT", "DANGER", "SUCCESS"):
            check(getattr(theme, label), ground, BODY_TEXT, label)
    check(theme.ON_ACCENT, theme.ACCENT, BODY_TEXT, "ON_ACCENT")
    check(theme.KEY_LABEL, theme.KEY_WHITE, GRAPHIC, "KEY_LABEL")
    assert not failures, failures


def test_el_acento_como_texto_contrasta_en_claro(qapp):
    theme.apply_theme(theme.LIGHT, qapp)
    assert contrast_ratio(theme.ACCENT.name(), theme.BACKGROUND.name()) < GRAPHIC
    assert contrast_ratio(theme.ACCENT_TEXT.name(), theme.BACKGROUND.name()) >= BODY_TEXT
