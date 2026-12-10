"""Tema claro de punta a punta: Ajustes con clics y teclas reales sobre la ventana con una obra de banda abierta.
Elegir Claro y Guardar cambia en vivo, sin reiniciar, la paleta de la ventana, el fondo, los chips, el transporte, el
logo del encabezado y los visores; volver a Oscuro los devuelve. La acción de la paleta de comandos pasa por los tres."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from mix_work import make_mix_work
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QImage, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QWidget
from test_color_palette_e2e import open_settings
from test_curated_tracks_e2e import SECONDS, WORK_ID, english, process_pool, window  # noqa: F401
from test_mix_integration_e2e import TONES, open_band_work
from test_mix_ui_e2e import click

from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.settings import AppSettings
from zapada.app.shortcuts import SHORTCUTS_BY_ID
from zapada.app.ui import brand, color_palettes, theme
from zapada.app.viewers.drums.drum_viewer import OffscreenDrums
from zapada.app.viewers.viewer_engine import QuadFrame, render_frame


@pytest.fixture(autouse=True)
def follow_system_then_dark(qapp):
    """Like a fresh install: follows the system (dark without a scheme on the test platform). Afterwards the
    application style sheet goes back to what it was, so later tests in the same process do not inherit it."""
    previous = qapp.styleSheet()
    theme.apply_theme(theme.SYSTEM, qapp)
    theme.apply_palette(color_palettes.STANDARD)
    yield
    theme.apply_theme(theme.DARK, qapp)
    theme.apply_palette(color_palettes.STANDARD)
    qapp.setStyleSheet(previous)


@pytest.fixture
def band_work(window, qtbot, tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "banda", seconds=SECONDS, tones=TONES, work_id=WORK_ID, with_video=True)
    open_band_work(qtbot, window, paths.root)
    return paths.root


def choose_theme(qtbot, dialog: SettingsDialog, name: str) -> None:
    """Abre la lista del combo con un clic y elige la opción con las flechas y Enter (como choose_palette)."""
    combo = dialog.theme_combo
    click(combo)
    popup = combo.view()
    assert popup.isVisible()
    target = combo.findData(name)
    key = Qt.Key.Key_Down if target > combo.currentIndex() else Qt.Key.Key_Up
    for _ in range(combo.count()):
        if popup.currentIndex().row() == target:
            break
        QTest.keyClick(popup, key)
    QTest.keyClick(popup, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: combo.currentData() == name)


def save_settings(dialog: SettingsDialog) -> None:
    click(dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save))
    assert dialog.result() == SettingsDialog.DialogCode.Accepted
    dialog.save()  # lo que hace MainWindow.show_settings al volver de exec()


def mean_lightness(widget: QWidget) -> float:
    """La luminosidad media (0 a 255) del widget tal como se pinta."""
    QApplication.processEvents()
    image = widget.grab().toImage().convertToFormat(QImage.Format.Format_RGB888)
    raw = np.frombuffer(image.constBits(), dtype=np.uint8, count=image.bytesPerLine() * image.height())
    return float(raw.reshape(image.height(), image.bytesPerLine())[:, :image.width() * 3].mean())


def snapshot(window) -> dict:
    work_view = window.work_view
    return {"window": QApplication.instance().palette().color(QPalette.ColorRole.Window).name(),
            "background": mean_lightness(work_view),
            "chip": mean_lightness(work_view.transport.loop_a_button),
            "transport": mean_lightness(work_view.transport),
            "logo": window.header.logo_label.source_path,
            "white_key": work_view.stage.keyboard.palette().white_key.name(),
            "falling": work_view.stage.falling.palette().background.name()}


def test_ajustes_claro_y_guardar_cambia_todo_en_vivo_y_oscuro_lo_devuelve(qtbot, window, band_work, tmp_path):
    dark = snapshot(window)
    assert dark["window"] == "#14100d" and dark["logo"] == brand.WORDMARK_PATH
    dialog = open_settings(qtbot, window)
    assert dialog.theme_combo.currentData() == theme.SYSTEM
    choose_theme(qtbot, dialog, theme.LIGHT)
    save_settings(dialog)
    assert window.settings.theme == theme.LIGHT
    assert AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)).theme == theme.LIGHT
    light = snapshot(window)
    assert light["window"] == theme.BACKGROUND.name() == "#f9f3ef"
    assert light["background"] > dark["background"] + 100
    assert light["chip"] > dark["chip"] + 60
    assert light["transport"] > dark["transport"] + 100
    assert light["logo"] == brand.WORDMARK_LIGHT_PATH
    assert light["white_key"] == theme.KEY_WHITE.name() != dark["white_key"]
    assert light["falling"] == theme.BACKGROUND.name() != dark["falling"]

    dialog = open_settings(qtbot, window)
    choose_theme(qtbot, dialog, theme.DARK)
    save_settings(dialog)
    assert window.settings.theme == theme.DARK
    back = snapshot(window)
    assert (back["window"], back["logo"]) == (dark["window"], dark["logo"])
    assert (back["white_key"], back["falling"]) == (dark["white_key"], dark["falling"])
    for name in ("background", "chip", "transport"):
        assert abs(back[name] - dark[name]) < 4, name


def test_cancelar_devuelve_el_tema_de_antes(qtbot, window, band_work):
    dialog = open_settings(qtbot, window)
    choose_theme(qtbot, dialog, theme.LIGHT)
    assert theme.is_light()
    click(dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel))
    assert not theme.is_light() and theme.theme_choice() == theme.SYSTEM
    assert window.settings.theme == theme.SYSTEM


def test_los_visores_propios_se_repintan_sin_reiniciar(qapp):
    """Un visor ya dibujado (con su batería en caché) toma los colores nuevos en el cuadro siguiente."""
    scene = OffscreenDrums()
    scene.set_note_color(theme.ACCENT)
    scene.place_offscreen(640, 240, 1.0, 1.0)
    dark = render_frame(QuadFrame(scene), 640, 240, 1.0)
    theme.apply_theme(theme.LIGHT, qapp)
    assert render_frame(QuadFrame(scene), 640, 240, 1.0) != dark
    theme.apply_theme(theme.DARK, qapp)
    assert render_frame(QuadFrame(scene), 640, 240, 1.0) == dark


def test_la_accion_de_la_paleta_de_comandos_pasa_por_los_tres_temas(qtbot, window, band_work):
    assert "cycle_theme" in SHORTCUTS_BY_ID and not SHORTCUTS_BY_ID["cycle_theme"].keys
    action = window.actions_by_id["cycle_theme"]
    seen = []
    for _ in range(3):
        action.trigger()
        seen.append((window.settings.theme, theme.theme_choice()))
    assert seen == [(theme.DARK, theme.DARK), (theme.LIGHT, theme.LIGHT), (theme.SYSTEM, theme.SYSTEM)]
    assert not theme.is_light()
