"""Reportar un problema, con clics reales y un servidor HTTP local que simula el receptor: completar y enviar, error de
límite con sus dos salidas, validación de campos, "Ver qué se envía" y las entradas de la paleta y de los atajos. Nunca
se abre un navegador ni se sale a la red."""
from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from report_server import ReportServer

from zapada import project
from zapada.app.dialogs import problem_report_dialog
from zapada.app.dialogs.command_palette import CommandPalette
from zapada.app.dialogs.help_dialog import HelpDialog
from zapada.app.dialogs.problem_report_dialog import ProblemReportDialog
from zapada.app.i18n import install_language
from zapada.app.main_window import MainWindow
from zapada.app.settings import AppSettings
from zapada.app.ui.workers import wait_for_background_work
from zapada.app.work import work_loader

DESCRIPTION = "Al abrir una obra la ventana se cierra sola"


class OpenedUrls:
    """Reemplaza a QDesktopServices: anota las URL en vez de abrir un navegador o un cliente de correo."""

    urls: list[str] = []

    @classmethod
    def openUrl(cls, url) -> bool:
        cls.urls.append(url.toString())
        return True


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))
    OpenedUrls.urls = []
    monkeypatch.setattr(problem_report_dialog, "QDesktopServices", OpenedUrls)
    yield
    wait_for_background_work()
    install_language("en")
    work_loader.shutdown_process_pool()


@pytest.fixture
def report_server(monkeypatch):
    server = ReportServer().start()
    monkeypatch.setenv(project.REPORTS_URL_VARIABLE, server.url)
    yield server
    server.stop()


def make_dialog(qtbot) -> ProblemReportDialog:
    dialog = ProblemReportDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def click(button) -> None:
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)


def type_into(widget, text: str) -> None:
    widget.setFocus()
    QTest.keyClicks(widget, text)


def fill(dialog: ProblemReportDialog, description: str = DESCRIPTION, email: str = "") -> None:
    type_into(dialog.description_edit, description)
    if email:
        type_into(dialog.email_edit, email)


def test_completing_and_sending_shows_the_report_number(qtbot, report_server):
    dialog = make_dialog(qtbot)
    fill(dialog, email="persona@ejemplo.com")
    click(dialog.send_button)
    qtbot.waitUntil(lambda: "R-1" in dialog.status_label.text(), timeout=15000)
    assert not dialog.fallback_widget.isVisibleTo(dialog)
    assert dialog.close_button.text() == "Close"
    report = report_server.reports[0]
    assert report["description"] == DESCRIPTION
    assert report["contact_email"] == "persona@ejemplo.com"
    assert report["diagnostics"] == dialog.diagnostics()
    assert OpenedUrls.urls == []


def test_without_the_checkbox_no_diagnostic_is_sent(qtbot, report_server):
    dialog = make_dialog(qtbot)
    fill(dialog)
    QTest.mouseClick(dialog.attach_check, Qt.MouseButton.LeftButton, pos=QPoint(8, dialog.attach_check.height() // 2))
    assert not dialog.attach_check.isChecked()
    click(dialog.send_button)
    qtbot.waitUntil(lambda: "R-1" in dialog.status_label.text(), timeout=15000)
    assert report_server.reports[0]["diagnostics"] is None
    assert report_server.reports[0]["contact_email"] is None


def test_description_and_email_validation(qtbot, report_server):
    dialog = make_dialog(qtbot)
    type_into(dialog.description_edit, "corto")
    click(dialog.send_button)
    assert dialog.status_label.isVisibleTo(dialog)
    assert "at least 10" in dialog.status_label.text()
    fill(dialog, description=" pero ahora si es larga")
    type_into(dialog.email_edit, "no-es-un-correo")
    click(dialog.send_button)
    assert "email" in dialog.status_label.text()
    assert report_server.challenge_requests == 0
    assert dialog.send_button.isEnabled()


def test_seeing_what_is_sent_shows_the_exact_json(qtbot, report_server):
    dialog = make_dialog(qtbot)
    assert not dialog.diagnostics_view.isVisibleTo(dialog)
    click(dialog.show_diagnostics_button)
    assert dialog.diagnostics_view.isVisibleTo(dialog)
    shown = json.loads(dialog.diagnostics_view.toPlainText())
    assert shown == dialog.diagnostics()
    assert {"app_version", "os", "python", "engines"} <= set(shown)
    fill(dialog)
    click(dialog.send_button)
    qtbot.waitUntil(lambda: bool(report_server.reports), timeout=15000)
    assert report_server.reports[0]["diagnostics"] == shown
    click(dialog.show_diagnostics_button)
    assert not dialog.diagnostics_view.isVisibleTo(dialog)


def test_the_report_limit_offers_the_issue_and_the_email(qtbot, report_server):
    report_server.status = 429
    dialog = make_dialog(qtbot)
    fill(dialog)
    click(dialog.send_button)
    qtbot.waitUntil(lambda: dialog.fallback_widget.isVisibleTo(dialog), timeout=15000)
    assert "Too many reports" in dialog.status_label.text()
    assert dialog.send_button.isEnabled()
    assert OpenedUrls.urls == []

    click(dialog.issue_button)
    issue = urlparse(OpenedUrls.urls[-1])
    assert OpenedUrls.urls[-1].startswith(f"{project.ISSUES_URL}/new?")
    assert parse_qs(issue.query)["title"] == [DESCRIPTION]
    assert DESCRIPTION in parse_qs(issue.query)["body"][0]

    click(dialog.mail_button)
    mail = urlparse(OpenedUrls.urls[-1])
    assert mail.scheme == "mailto"
    assert mail.path == project.CONTACT_EMAIL
    assert parse_qs(mail.query)["body"] == [DESCRIPTION]

    report_server.status = 201
    click(dialog.send_button)
    qtbot.waitUntil(lambda: "R-1" in dialog.status_label.text(), timeout=15000)
    assert not dialog.fallback_widget.isVisibleTo(dialog)


def test_without_a_server_the_message_is_a_connection_one(qtbot, monkeypatch):
    stopped = ReportServer().start()
    url = stopped.url
    stopped.stop()
    monkeypatch.setenv(project.REPORTS_URL_VARIABLE, url)
    dialog = make_dialog(qtbot)
    fill(dialog)
    click(dialog.send_button)
    qtbot.waitUntil(lambda: dialog.fallback_widget.isVisibleTo(dialog), timeout=15000)
    assert "connect" in dialog.status_label.text()


def test_the_dialog_is_translated_when_the_language_changes(qtbot):
    dialog = make_dialog(qtbot)
    install_language("es")
    assert dialog.send_button.text() == "Enviar"
    assert dialog.show_diagnostics_button.text() == "Ver qué se envía"
    assert dialog.windowTitle() == "Reportar un problema..."


def make_window(qtbot, tmp_path) -> MainWindow:
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = MainWindow(settings)
    qtbot.addWidget(window)
    return window


def capture_and_close_dialog(dialog_type, trigger):
    found: list = []

    def capture() -> None:
        dialog = next(widget for widget in QApplication.topLevelWidgets()
                      if isinstance(widget, dialog_type) and widget.isVisible())
        found.append(dialog)
        dialog.reject()

    QTimer.singleShot(100, capture)
    trigger()
    return found[0]


def test_opens_from_the_command_palette(qtbot, tmp_path):
    window = make_window(qtbot, tmp_path)
    palette = CommandPalette(window.actions_by_id, window)
    qtbot.addWidget(palette)
    palette.input.setText("problem")
    entry = palette.model.entries[0]
    assert entry.action_id == "report_problem"
    assert capture_and_close_dialog(ProblemReportDialog, entry.action.trigger)


def test_opens_from_the_shortcuts_dialog(qtbot, tmp_path):
    window = make_window(qtbot, tmp_path)
    help_dialog = HelpDialog(window)
    qtbot.addWidget(help_dialog)
    help_dialog.report_requested.connect(window.show_problem_report)
    assert capture_and_close_dialog(ProblemReportDialog, help_dialog.report_button.click)
