"""The brand in the real window: application icon, logo in the library header (and work title when
opening one), and the About logo opened with a real click."""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel
from test_staff_pane import make_work, open_work, reliable_score, window  # noqa: F401

from zapada.app import main_window
from zapada.app.dialogs.about_dialog import AboutDialog
from zapada.app.i18n import install_language

pytestmark = pytest.mark.usefixtures("process_pool")

LEFT = Qt.MouseButton.LeftButton


def visible_texts(widget) -> list[str]:
    return [label.text() for label in widget.findChildren(QLabel) if label.isVisibleTo(widget)]


def test_the_application_has_the_brand_icon(qtbot):
    main_window.identify_application(QApplication.instance())
    assert not QApplication.windowIcon().isNull()


def test_the_header_shows_the_logo_in_the_library_and_the_title_in_a_work(qtbot, tmp_path, window):
    install_language("en")
    header = window.header
    assert header.logo_label.isVisible()
    assert header.logo_label.accessibleName() == "Zapada Studio"
    assert header.logo_label.height() < header.height()
    assert "Zapada Studio" not in visible_texts(header)

    open_work(qtbot, window, make_work(tmp_path / "Mi obra"))
    assert not header.logo_label.isVisible()
    assert header.title_label.isVisible()
    assert header.title_label.text() == "Mi obra"

    QTest.mouseClick(header.back_button, LEFT)
    assert header.logo_label.isVisible()
    assert not header.title_label.isVisible()
    assert "Zapada Studio" not in visible_texts(header)


def test_the_about_dialog_shows_the_logo_after_a_click_on_the_info_button(qtbot, window):
    install_language("en")
    seen: list[tuple[bool, str, bool]] = []

    def look_and_close() -> None:
        dialog = next(widget for widget in QApplication.topLevelWidgets()
                      if isinstance(widget, AboutDialog) and widget.isVisible())
        label = dialog.wordmark_label
        seen.append((label.isVisible(), label.accessibleName(), label.pixmap().isNull()))
        dialog.accept()

    QTimer.singleShot(100, look_and_close)
    QTest.mouseClick(window.header.about_button, LEFT)
    assert seen == [(True, "Zapada Studio", False)]
