"""Paleta para daltónicos de punta a punta (COMP-28): la ventana principal con una obra de banda abierta y el diálogo
de Ajustes con clics y teclas reales. Elegir la paleta cambia en vivo, sin reiniciar, el color de los carriles de la
multipista, de las filas del panel Pistas y de los visores; Cancelar la devuelve, Guardar la recuerda, el clic derecho
vuelve a Estándar y la acción de la paleta de comandos la alterna."""
from __future__ import annotations

from pathlib import Path

import pytest
from mix_work import make_mix_work
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialogButtonBox
from test_curated_tracks_e2e import SECONDS, WORK_ID, controller, english, lane, process_pool, window  # noqa: F401
from test_mix_integration_e2e import TONES, open_band_work
from test_mix_ui_e2e import click, right_click

from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.settings import AppSettings
from zapada.app.shortcuts import SHORTCUTS_BY_ID
from zapada.app.ui import color_palettes, theme

STANDARD_BASS = "#52d0b3"
COLORBLIND_BASS = "#009e73"


@pytest.fixture(autouse=True)
def restore_standard_palette():
    theme.apply_palette(color_palettes.STANDARD)
    yield
    theme.apply_palette(color_palettes.STANDARD)


@pytest.fixture
def band_work(window, qtbot, tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "banda", seconds=SECONDS, tones=TONES, work_id=WORK_ID, with_video=True)
    open_band_work(qtbot, window, paths.root)
    return paths.root


def bass_bar_color(window) -> str:
    """El color de la barra de la cabecera del carril del bajo, tal como está pintado (hoja de estilos)."""
    return lane(window, "bass").color_bar.styleSheet().split("background: ")[1].split(";")[0]


def open_settings(qtbot, window) -> SettingsDialog:
    dialog = SettingsDialog(window.settings, window)
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def choose_palette(qtbot, dialog: SettingsDialog, name: str) -> None:
    """Abre la lista del combo con un clic, baja o sube con las flechas hasta la opción y la elige con Enter (un clic
    recién abierta la lista Qt lo ignora durante el intervalo de doble clic)."""
    combo = dialog.palette_combo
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


def test_el_combo_de_ajustes_cambia_los_colores_en_vivo_y_cancelar_los_devuelve(qtbot, window, band_work):
    assert bass_bar_color(window) == STANDARD_BASS
    dialog = open_settings(qtbot, window)
    assert dialog.palette_combo.currentData() == color_palettes.STANDARD
    choose_palette(qtbot, dialog, color_palettes.COLORBLIND)
    assert theme.active_palette() == color_palettes.COLORBLIND
    assert bass_bar_color(window) == COLORBLIND_BASS
    assert window.work_view.multitrack.contents["bass"].color.name() == COLORBLIND_BASS
    cancel = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel)
    click(cancel)
    assert theme.active_palette() == color_palettes.STANDARD
    assert bass_bar_color(window) == STANDARD_BASS
    assert window.settings.color_palette == color_palettes.STANDARD


def test_guardar_recuerda_la_paleta_y_el_clic_derecho_vuelve_a_estandar(qtbot, window, band_work, tmp_path):
    dialog = open_settings(qtbot, window)
    choose_palette(qtbot, dialog, color_palettes.COLORBLIND)
    right_click(dialog.palette_combo)
    assert dialog.palette_combo.currentData() == color_palettes.STANDARD
    assert theme.active_palette() == color_palettes.STANDARD
    assert bass_bar_color(window) == STANDARD_BASS
    choose_palette(qtbot, dialog, color_palettes.COLORBLIND)
    save = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save)
    click(save)
    assert dialog.result() == SettingsDialog.DialogCode.Accepted
    dialog.save()  # lo que hace MainWindow.show_settings al volver de exec()
    assert window.settings.color_palette == color_palettes.COLORBLIND
    reopened = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    assert reopened.color_palette == color_palettes.COLORBLIND
    assert bass_bar_color(window) == COLORBLIND_BASS


def test_los_visores_y_el_mezclador_toman_la_paleta_al_instante(qtbot, window, band_work):
    work_view = window.work_view
    standard_hand = work_view.stage.keyboard.palette().right_hand.name()
    assert standard_hand == theme.RIGHT_HAND.name() == "#fa9b1d"
    window.actions_by_id["toggle_colorblind_palette"].trigger()
    assert work_view.stage.keyboard.palette().right_hand.name() == "#e69f00"
    assert work_view.stage.falling.palette().left_hand.name() == "#56b4e9"
    assert work_view.stage.overlay_keyboard.palette().correct.name() == "#009e73"
    strip = work_view.multitrack.dock.strips["bass"]
    assert COLORBLIND_BASS in strip.color_bar.styleSheet()


def test_la_accion_de_la_paleta_de_comandos_alterna_y_su_marca_la_sigue(qtbot, window, band_work):
    assert "toggle_colorblind_palette" in SHORTCUTS_BY_ID
    action = window.actions_by_id["toggle_colorblind_palette"]
    assert action.isCheckable() and not action.isChecked()
    action.trigger()
    assert theme.active_palette() == color_palettes.COLORBLIND
    assert window.settings.color_palette == color_palettes.COLORBLIND
    window.sync_checked_actions()
    assert action.isChecked()
    assert bass_bar_color(window) == COLORBLIND_BASS
    action.trigger()
    window.sync_checked_actions()
    assert theme.active_palette() == color_palettes.STANDARD and not action.isChecked()
    assert bass_bar_color(window) == STANDARD_BASS
