"""Diálogo "About PianoLab": autoría, versión, accesos (encabezado, paleta, ayuda) y cambio de idioma en vivo."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication

from piano_lab.app import work_loader
from piano_lab.app.about_dialog import COMPONENTS, AboutDialog, read_version
from piano_lab.app.command_palette import CommandPalette
from piano_lab.app.help_dialog import HelpDialog
from piano_lab.app.i18n import install_language
from piano_lab.app.main_window import MainWindow
from piano_lab.app.settings import AppSettings


@pytest.fixture(autouse=True)
def isolated_state(tmp_path):
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))
    yield
    install_language("en")
    work_loader.shutdown_process_pool()


def make_window(qtbot, tmp_path) -> MainWindow:
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = MainWindow(settings)
    qtbot.addWidget(window)
    return window


def run_and_capture_about(trigger) -> AboutDialog:
    """Dispara lo que abre el diálogo (modal) y devuelve la instancia abierta, cerrándola desde un temporizador."""
    found: list[AboutDialog] = []

    def capture_and_close() -> None:
        dialog = next(widget for widget in QApplication.topLevelWidgets()
                      if isinstance(widget, AboutDialog) and widget.isVisible())
        found.append(dialog)
        dialog.accept()

    QTimer.singleShot(100, capture_and_close)
    trigger()
    return found[0]


def test_el_dialogo_muestra_autor_version_y_componentes(qtbot):
    dialog = AboutDialog()
    qtbot.addWidget(dialog)
    assert dialog.author_label.text() == "Created by Ramiro Gómez Massetti"
    assert dialog.version_label.text() == f"Version {read_version()}"
    assert read_version() == "0.1.0"
    assert dialog.copyright_label.text() == "© 2026 Ramiro Gómez Massetti"
    assert len(dialog.link_labels) == len(COMPONENTS)
    assert all(link.openExternalLinks() and "https://" in link.text() for link in dialog.link_labels)
    assert "@" not in " ".join(label.text() for label in dialog.findChildren(type(dialog.author_label)))


def test_el_dialogo_cambia_de_idioma_en_vivo(qtbot):
    dialog = AboutDialog()
    qtbot.addWidget(dialog)
    assert install_language("es")
    assert dialog.author_label.text() == "Creado por Ramiro Gómez Massetti"
    assert dialog.version_label.text() == f"Versión {read_version()}"
    assert dialog.windowTitle() == "Acerca de PianoLab"
    assert not any(character in dialog.author_label.text() for character in "—–")
    assert install_language("en")
    assert dialog.author_label.text() == "Created by Ramiro Gómez Massetti"
    assert dialog.windowTitle() == "About PianoLab"


def test_se_abre_desde_el_encabezado(qtbot, tmp_path):
    window = make_window(qtbot, tmp_path)
    dialog = run_and_capture_about(window.header.about_button.click)
    assert dialog.author_label.text() == "Created by Ramiro Gómez Massetti"


def test_se_abre_desde_la_paleta_de_comandos(qtbot, tmp_path):
    window = make_window(qtbot, tmp_path)
    palette = CommandPalette(window.actions_by_id, window)
    qtbot.addWidget(palette)
    palette.input.setText("about")
    entry = palette.model.entries[0]
    assert entry.action_id == "show_about"
    dialog = run_and_capture_about(entry.action.trigger)
    assert dialog.version_label.text().endswith(read_version())


def test_se_abre_desde_la_ayuda(qtbot, tmp_path):
    window = make_window(qtbot, tmp_path)
    help_dialog = HelpDialog(window)
    qtbot.addWidget(help_dialog)
    help_dialog.about_requested.connect(window.show_about)
    dialog = run_and_capture_about(help_dialog.about_button.click)
    assert dialog.author_label.text() == "Created by Ramiro Gómez Massetti"
