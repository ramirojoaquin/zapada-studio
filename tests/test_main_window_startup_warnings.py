"""Building the main window must not make Qt warn: the toast layer once asked the stack for its position inside the
window before the stack belonged to it ("QWidget::mapTo(): parent must be in parent hierarchy")."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings, qInstallMessageHandler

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


def test_building_the_main_window_prints_no_map_to_warning(qtbot, tmp_path) -> None:
    messages: list[str] = []
    previous = qInstallMessageHandler(lambda _type, _context, message: messages.append(message))
    try:
        window = MainWindow(AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)))
        qtbot.addWidget(window)
    finally:
        qInstallMessageHandler(previous)
    assert [message for message in messages if "mapTo" in message] == []
