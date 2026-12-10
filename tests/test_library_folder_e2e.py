"""Selector de la carpeta de la biblioteca en Settings: clics reales (QtTest, offscreen) sobre el botón, el reinicio con
clic derecho y el guardado en config.toml. El diálogo del sistema se reemplaza por una carpeta elegida de antemano."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication

from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.i18n import install_language
from zapada.app.library import library_folder
from zapada.app.settings import AppSettings
from zapada.runtime import locations


@pytest.fixture
def config(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "config"
    monkeypatch.setenv(locations.CONFIG_DIR_VARIABLE, str(folder))
    monkeypatch.delenv("ZAPADA_LIBRARY_DIR", raising=False)
    monkeypatch.delenv("ZAPADA_PROJECTS_DIR", raising=False)
    monkeypatch.delenv("ZAPADA_QUICK_DIR", raising=False)
    return folder


def make_dialog(qtbot, tmp_path) -> SettingsDialog:
    install_language("en")
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    dialog = SettingsDialog(settings)
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def right_click(widget) -> None:
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))


def test_el_selector_muestra_la_carpeta_actual_y_las_rutas_reales(qtbot, tmp_path, config):
    dialog = make_dialog(qtbot, tmp_path)
    assert dialog.library_edit.text() == str(locations.default_library_dir())
    assert str(locations.projects_dir()) in dialog.library_caption.text()
    assert str(locations.quick_dir()) in dialog.library_caption.text()


def test_elegir_una_carpeta_con_un_clic_la_guarda_en_config_toml(qtbot, tmp_path, config, monkeypatch):
    chosen = tmp_path / "mi-biblioteca"
    chosen.mkdir()
    monkeypatch.setattr(library_folder.QFileDialog, "getExistingDirectory", lambda *args, **kwargs: str(chosen))
    dialog = make_dialog(qtbot, tmp_path)
    qtbot.mouseClick(dialog.library_button, Qt.MouseButton.LeftButton)
    assert dialog.library_edit.text() == str(chosen)
    assert str(chosen / locations.PROJECTS_FOLDER_NAME) in dialog.library_caption.text()
    assert not locations.config_file().exists()
    dialog.save()
    assert dialog.has_library_changed
    assert locations.read_configured_paths() == {locations.LIBRARY: chosen}
    assert locations.projects_dir() == chosen / locations.PROJECTS_FOLDER_NAME


def test_cancelar_el_selector_no_cambia_nada(qtbot, tmp_path, config, monkeypatch):
    monkeypatch.setattr(library_folder.QFileDialog, "getExistingDirectory", lambda *args, **kwargs: "")
    dialog = make_dialog(qtbot, tmp_path)
    qtbot.mouseClick(dialog.library_button, Qt.MouseButton.LeftButton)
    dialog.save()
    assert not dialog.has_library_changed
    assert not locations.config_file().exists()


def test_clic_derecho_vuelve_a_la_carpeta_por_defecto(qtbot, tmp_path, config, monkeypatch):
    locations.set_library_dir(tmp_path / "otra")
    dialog = make_dialog(qtbot, tmp_path)
    assert dialog.library_edit.text() == str(tmp_path / "otra")
    right_click(dialog.library_button)
    assert dialog.library_edit.text() == str(locations.default_library_dir())
    dialog.save()
    assert locations.read_configured_paths() == {}


def test_con_la_variable_puesta_el_selector_queda_apagado(qtbot, tmp_path, config, monkeypatch):
    monkeypatch.setenv("ZAPADA_LIBRARY_DIR", str(tmp_path / "fija"))
    dialog = make_dialog(qtbot, tmp_path)
    assert not dialog.library_button.isEnabled()
    assert dialog.library_edit.text() == str(tmp_path / "fija")
    dialog.save()
    assert not locations.config_file().exists()


def test_la_paleta_ofrece_la_accion_de_elegir_la_carpeta():
    from zapada.app import shortcuts
    assert "choose_library_folder" in {spec.action_id for spec in shortcuts.SHORTCUTS}
