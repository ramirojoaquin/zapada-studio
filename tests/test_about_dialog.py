"""Diálogo "About Zapada Studio": autoría, versión, licencia, garantía, donaciones, créditos, accesos (encabezado,
paleta, ayuda) y cambio de idioma en vivo."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from zapada import project
from zapada.app.dialogs.about_dialog import SPONSORS_URL, AboutDialog, read_version
from zapada.app.dialogs.command_palette import CommandPalette
from zapada.app.dialogs.credits import CREDITS
from zapada.app.dialogs.help_dialog import HelpDialog
from zapada.app.i18n import install_language
from zapada.app.main_window import MainWindow
from zapada.app.settings import AppSettings
from zapada.app.work import work_loader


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


def test_the_dialog_shows_author_version_and_components(qtbot):
    dialog = AboutDialog()
    qtbot.addWidget(dialog)
    assert dialog.author_label.text() == "Created by Ramiro Gómez Massetti"
    assert dialog.version_label.text() == f"Version {read_version()}"
    assert read_version() == "0.1.0"
    assert dialog.copyright_label.text() == "© 2026 Ramiro Gómez Massetti"
    assert len(dialog.credit_rows) == len(CREDITS)
    assert len(dialog.link_labels) == sum(1 for credit in CREDITS if credit.url)
    assert all(link.openExternalLinks() and "http" in link.text() for link in dialog.link_labels)
    texts = " ".join(label.text() for label in dialog.findChildren(type(dialog.author_label)))
    assert texts.replace(project.CONTACT_EMAIL, "").count("@") == 0


def test_the_dialog_changes_language_live(qtbot):
    dialog = AboutDialog()
    qtbot.addWidget(dialog)
    assert install_language("es")
    assert dialog.author_label.text() == "Creado por Ramiro Gómez Massetti"
    assert dialog.version_label.text() == f"Versión {read_version()}"
    assert dialog.windowTitle() == "Acerca de Zapada Studio"
    assert not any(character in dialog.author_label.text() for character in "—–")
    assert install_language("en")
    assert dialog.author_label.text() == "Created by Ramiro Gómez Massetti"
    assert dialog.windowTitle() == "About Zapada Studio"


def test_opens_from_the_header(qtbot, tmp_path):
    window = make_window(qtbot, tmp_path)
    dialog = run_and_capture_about(window.header.about_button.click)
    assert dialog.author_label.text() == "Created by Ramiro Gómez Massetti"


def test_opens_from_the_command_palette(qtbot, tmp_path):
    window = make_window(qtbot, tmp_path)
    palette = CommandPalette(window.actions_by_id, window)
    qtbot.addWidget(palette)
    palette.input.setText("about")
    entry = palette.model.entries[0]
    assert entry.action_id == "show_about"
    dialog = run_and_capture_about(entry.action.trigger)
    assert dialog.version_label.text().endswith(read_version())


def test_opens_from_the_help(qtbot, tmp_path):
    window = make_window(qtbot, tmp_path)
    help_dialog = HelpDialog(window)
    qtbot.addWidget(help_dialog)
    help_dialog.about_requested.connect(window.show_about)
    dialog = run_and_capture_about(help_dialog.about_button.click)
    assert dialog.author_label.text() == "Created by Ramiro Gómez Massetti"


def test_shows_license_warranty_and_donations(qtbot):
    dialog = AboutDialog()
    qtbot.addWidget(dialog)
    assert "GNU General Public License" in dialog.license_label.text()
    assert "no warranty" in dialog.warranty_label.text() and "section 15" in dialog.warranty_label.text()
    assert "no obligation to provide support" in dialog.warranty_label.text()
    assert SPONSORS_URL in dialog.donate_label.text() and dialog.donate_label.openExternalLinks()
    assert install_language("es")
    assert "sin ninguna garantía" in dialog.warranty_label.text()
    assert "GitHub Sponsors" in dialog.donate_label.text()


def test_the_unconfirmed_and_unlicensed_credits_are_marked_and_translated(qtbot):
    dialog = AboutDialog()
    qtbot.addWidget(dialog)
    rows = {row.credit.name: row for row in dialog.credit_rows}
    assert rows["MVSep Mega 53 stems (ZFTurbo)"].license_label.text() == "MIT"
    assert rows["BS-Roformer-SW (jarredou)"].license_label.text() == "No license declared (unconfirmed)"
    assert rows["wav2vec2-xls-r-300m-cv7-turkish"].license_label.text() == "CC-BY-4.0"
    assert install_language("es")
    assert rows["BS-Roformer-SW (jarredou)"].license_label.text() == "Sin licencia declarada (sin confirmar)"
    assert rows["Whisper large-v3 (OpenAI)"].note_label.text() == "Letra"
    assert dialog.section_labels[0].text() == "Aplicación"


def test_real_click_on_the_header_opens_about_with_donations_and_credits(qtbot, tmp_path):
    window = make_window(qtbot, tmp_path)
    window.show()
    qtbot.waitExposed(window)
    button = window.header.about_button
    dialog = run_and_capture_about(lambda: QTest.mouseClick(button, Qt.MouseButton.LeftButton))
    assert SPONSORS_URL in dialog.donate_label.text()
    names = {row.credit.name for row in dialog.credit_rows}
    assert {"Transkun", "WhisperX", "Basic Pitch", "MVSep Mega 53 stems (ZFTurbo)",
            "Omar Caccia, 142 voice bandoneon layout"} <= names
    assert dialog.credits_scroll.widget().isVisibleTo(dialog)


def test_the_version_is_read_from_the_package_with_the_new_distribution_name(monkeypatch):
    requested = []

    def fake_version(name):
        requested.append(name)
        return "9.9.9"

    monkeypatch.setattr("zapada.project.metadata.version", fake_version)
    assert read_version() == "9.9.9"
    assert requested == ["zapada-studio"]


def test_the_version_falls_back_to_pyproject_if_the_package_is_not_installed(monkeypatch):
    from importlib import metadata

    def missing_version(name):
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr("zapada.project.metadata.version", missing_version)
    assert read_version() == "0.1.0"


def test_a_closed_dialog_is_released(qtbot, tmp_path):
    window = make_window(qtbot, tmp_path)
    for _ in range(2):
        run_and_capture_about(window.show_about)
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert window.findChildren(AboutDialog) == []
