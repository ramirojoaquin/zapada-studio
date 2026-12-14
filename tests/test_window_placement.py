"""Window placement: restored geometry stays inside the screen, a window leaving maximized mode is centered, and the
window opens maximized on the first launch."""
from PySide6.QtCore import QPoint, QRect, QSettings, QSize, Qt

from zapada.app.main_window import MainWindow
from zapada.app.settings import AppSettings
from zapada.app.window_placement import centered_in, clamp_to_screen

SCREEN = QRect(0, 30, 1920, 1050)


def test_a_geometry_inside_the_screen_is_kept():
    geometry = QRect(100, 100, 800, 600)
    assert clamp_to_screen(geometry, SCREEN) == geometry


def test_a_geometry_partly_off_the_screen_is_moved_back_in():
    assert clamp_to_screen(QRect(1700, -50, 800, 600), SCREEN) == QRect(1120, 30, 800, 600)
    assert clamp_to_screen(QRect(-300, 900, 800, 600), SCREEN) == QRect(0, 480, 800, 600)


def test_a_geometry_larger_than_the_screen_is_reduced_to_it():
    assert clamp_to_screen(QRect(500, 500, 3000, 2000), SCREEN) == SCREEN


def test_a_minimum_larger_than_the_screen_keeps_the_top_left_corner_on_it():
    minimum = QSize(2200, 1200)
    assert clamp_to_screen(QRect(500, 500, 800, 600), SCREEN, minimum) == QRect(0, 30, 2200, 1200)
    assert centered_in(QSize(800, 600), SCREEN, minimum) == QRect(0, 30, 2200, 1200)


def test_centering_puts_the_size_in_the_middle_and_reduces_what_does_not_fit():
    assert centered_in(QSize(1000, 500), SCREEN) == QRect(460, 305, 1000, 500)
    assert centered_in(QSize(5000, 5000), SCREEN) == SCREEN


def test_the_default_language_follows_the_system(tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "language.ini"), QSettings.Format.IniFormat))
    assert settings.language == "system"


def test_the_system_language_falls_back_to_english_when_it_is_not_shipped(monkeypatch):
    from zapada.app import i18n
    monkeypatch.setattr(i18n, "compiled_languages", lambda: ["es", "de"])
    monkeypatch.setattr(i18n, "system_ui_languages", lambda: ["xx-XX", "yy"])
    assert i18n.resolve_language("system") == "en"
    monkeypatch.setattr(i18n, "system_ui_languages", lambda: ["de-AT", "en"])
    assert i18n.resolve_language("system") == "de"


def test_the_window_opens_maximized_on_the_first_launch(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "first.ini"), QSettings.Format.IniFormat))
    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.show_in_place()
    assert window.isMaximized()


def test_leaving_maximized_centers_the_window_and_the_choice_is_remembered(qtbot, tmp_path):
    store = QSettings(str(tmp_path / "leave.ini"), QSettings.Format.IniFormat)
    window = MainWindow(AppSettings(store))
    qtbot.addWidget(window)
    window.show_in_place()
    window.showNormal()
    qtbot.waitUntil(lambda: not window.isMaximized())
    available = window.available_screen_area()
    expected = centered_in(window.size(), available, window.minimumSizeHint())
    qtbot.waitUntil(lambda: window.geometry().topLeft() == expected.topLeft(), timeout=2000)
    window.save_window_placement()
    assert AppSettings(store).is_window_maximized is False
    assert AppSettings(store).window_geometry is not None
    assert available.contains(window.geometry().topLeft())


def test_a_saved_geometry_is_restored_inside_the_screen(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "saved.ini"), QSettings.Format.IniFormat))
    settings.is_window_maximized = False
    settings.window_geometry = (-4000, -4000, 900, 700)
    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.show_in_place()
    assert not window.isMaximized()
    assert window.available_screen_area().contains(window.geometry().topLeft())
    assert window.geometry().topLeft() != QPoint(-4000, -4000)
    assert Qt.WindowState.WindowMaximized not in window.windowState()
