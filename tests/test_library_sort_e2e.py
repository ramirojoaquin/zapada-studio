"""The library's sort control: a click on an option reorders the cards, keeps the search working and is remembered by
the next window."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from work_factory import create_work

from zapada.app.library.library_view import LibraryView
from zapada.app.settings import AppSettings
from zapada.works import library

pytestmark = pytest.mark.usefixtures("english")


def build_view(tmp_path, qtbot):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    view = LibraryView(settings)
    qtbot.addWidget(view)
    view.resize(1200, 700)
    view.show()
    view.entries = library.find_works_in(tmp_path / "works", is_quick=False)
    view._apply_filter()
    return view


def titles(view) -> list[str]:
    return [entry.title for entry in view.model.visible]


def choose(qtbot, view, sort_key: str) -> None:
    combo = view.sort_combo
    QTest.mouseClick(combo, Qt.MouseButton.LeftButton)
    popup = combo.view()
    qtbot.waitUntil(popup.isVisible, timeout=2000)
    # The popup ignores a click within the double-click interval of its opening (400 ms on Linux, 500 on Windows).
    qtbot.wait(QGuiApplication.styleHints().mouseDoubleClickInterval() + 100)
    index = combo.findData(sort_key)
    QTest.mouseClick(popup.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     popup.visualRect(popup.model().index(index, 0)).center())
    qtbot.waitUntil(lambda: not popup.isVisible(), timeout=2000)


def test_choosing_a_sort_reorders_the_cards_and_the_next_window_keeps_it(qtbot, tmp_path):
    works = tmp_path / "works"
    create_work(works / "a", title="Banana", created="2026-01-01T10:00:00", artist="Zed", duration=30.0)
    create_work(works / "b", title="Apple", created="2026-03-01T10:00:00", artist="Amy", duration=300.0)
    create_work(works / "c", title="Cherry", created="2026-02-01T10:00:00", artist="Max", duration=120.0)
    view = build_view(tmp_path, qtbot)
    assert view.sort_combo.currentData() == library.SORT_ADDED
    assert titles(view) == ["Apple", "Cherry", "Banana"]

    choose(qtbot, view, library.SORT_TITLE)
    assert titles(view) == ["Apple", "Banana", "Cherry"]
    choose(qtbot, view, library.SORT_ARTIST)
    assert titles(view) == ["Apple", "Cherry", "Banana"]
    choose(qtbot, view, library.SORT_DURATION)
    assert titles(view) == ["Apple", "Cherry", "Banana"]
    choose(qtbot, view, library.SORT_TITLE)
    view.search_edit.setText("an")
    assert titles(view) == ["Banana"]
    view.search_edit.setText("pp")
    assert titles(view) == ["Apple"]

    reopened = build_view(tmp_path, qtbot)
    assert reopened.sort_combo.currentData() == library.SORT_TITLE
    assert titles(reopened) == ["Apple", "Banana", "Cherry"]
