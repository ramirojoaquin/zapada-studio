"""Startup: the phases and what the splash says (unit), and the splash in the real window (end to end)."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QRect, QSettings, Qt
from PySide6.QtGui import QColor, QFontMetrics, QImage

from zapada.app import i18n, startup
from zapada.app.main_window import MainWindow, reveal_window
from zapada.app.settings import AppSettings
from zapada.app.startup import PHASES, SplashWindow, StartupPhase, StartupProgress
from zapada.app.ui import color_palettes, theme

pytestmark = pytest.mark.usefixtures("process_pool")


def test_every_phase_has_its_own_plain_text(english):
    texts = [phase.text for phase in PHASES]
    assert len(set(texts)) == len(PHASES)
    assert all(text and "_" not in text and not text.endswith(".") for text in texts)


def test_the_phase_texts_follow_the_language(qapp):
    i18n.install_language("es")
    try:
        assert StartupPhase.OPENING_LIBRARY.text == "Abriendo tu biblioteca"
    finally:
        i18n.install_language(i18n.DEFAULT_LANGUAGE)


def test_the_bar_fraction_grows_with_each_phase_and_stays_below_the_end():
    fractions = [StartupProgress.fraction_done(phase) for phase in PHASES]
    assert fractions == sorted(fractions)
    assert fractions[0] == 0.0
    assert fractions[-1] < 1.0


def test_each_phase_reaches_the_listeners_in_order_once():
    heard: list[StartupPhase] = []
    progress = StartupProgress([heard.append])
    progress.enter(StartupPhase.LOADING_INTERFACE)
    progress.enter(StartupPhase.LOADING_INTERFACE)
    progress.enter(StartupPhase.READING_SETTINGS)
    progress.enter(StartupPhase.LOADING_INTERFACE)
    assert heard == [StartupPhase.LOADING_INTERFACE, StartupPhase.READING_SETTINGS]


def test_finishing_times_every_phase_that_ran_and_clears_the_current_one():
    progress = StartupProgress()
    progress.enter(StartupPhase.LOADING_INTERFACE)
    progress.enter(StartupPhase.READING_SETTINGS)
    assert progress.current is StartupPhase.READING_SETTINGS
    progress.finish()
    assert progress.current is None
    assert set(progress.durations) == {StartupPhase.LOADING_INTERFACE, StartupPhase.READING_SETTINGS}
    assert all(seconds >= 0 for seconds in progress.durations.values())


def test_early_preferences_read_the_saved_values_and_fall_back_on_invalid_ones(tmp_path):
    store = QSettings(str(tmp_path / "early.ini"), QSettings.Format.IniFormat)
    assert startup.read_early_preferences(store) == startup.EarlyPreferences(
        i18n.SYSTEM_LANGUAGE, theme.SYSTEM, color_palettes.STANDARD)
    store.setValue(startup.LANGUAGE_KEY, "es")
    store.setValue(startup.THEME_KEY, theme.LIGHT)
    store.setValue(startup.PALETTE_KEY, color_palettes.PALETTE_NAMES[-1])
    saved = startup.read_early_preferences(store)
    assert (saved.language, saved.theme, saved.palette) == ("es", theme.LIGHT, color_palettes.PALETTE_NAMES[-1])
    store.setValue(startup.LANGUAGE_KEY, "klingon")
    store.setValue(startup.THEME_KEY, "neon")
    assert startup.read_early_preferences(store).language == i18n.SYSTEM_LANGUAGE
    assert startup.read_early_preferences(store).theme == theme.SYSTEM


def test_early_preferences_read_what_the_settings_write(tmp_path):
    store = QSettings(str(tmp_path / "shared.ini"), QSettings.Format.IniFormat)
    settings = AppSettings(store)
    settings.language, settings.theme = "es", theme.LIGHT
    early = startup.read_early_preferences(store)
    assert (early.language, early.theme) == (settings.language, settings.theme)


def test_the_splash_names_the_author_with_the_shared_constant(qapp):
    from zapada.project import AUTHOR
    assert SplashWindow.author_text().endswith(AUTHOR)


def test_the_splash_says_the_app_is_made_in_argentina(qapp, english):
    assert SplashWindow.made_in_text() == "Made in Argentina"


def test_the_splash_paints_its_message_and_a_bar_that_grows(qtbot, english):
    splash = SplashWindow()
    qtbot.addWidget(splash)
    splash.present()
    splash.show_phase(StartupPhase.LOADING_INTERFACE)
    first = splash.grab().toImage()
    splash.show_phase(StartupPhase.APPLYING_THEME)
    last = splash.grab().toImage()
    bar = splash.layout_now.bar
    bar_y = bar.center().y()

    def count_filled(image) -> int:
        return sum(QColor(image.pixel(bar.left() + x, bar_y)) == QColor(theme.ACCENT) for x in range(bar.width()))

    assert 0 < count_filled(first) < count_filled(last) < bar.width()
    assert first != last


def test_the_splash_shows_each_phase_and_closes_when_the_window_appears(qtbot, tmp_path, english):
    splash = SplashWindow()
    qtbot.addWidget(splash)
    shown: list[str] = []
    progress = StartupProgress([splash.show_phase, lambda _phase: shown.append(splash.message)])
    splash.present()
    progress.enter(StartupPhase.LOADING_INTERFACE)
    assert splash.isVisible()
    progress.enter(StartupPhase.READING_SETTINGS)
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = MainWindow(settings, progress=progress)
    qtbot.addWidget(window)
    assert shown == ["Loading the interface", "Reading your settings", "Building the main window",
                     "Preparing the practice area", "Opening your library"]
    assert splash.isVisible()
    assert not window.isVisible()
    progress.enter(StartupPhase.APPLYING_THEME)
    reveal_window(window, splash, progress)
    assert window.isVisible()
    assert not splash.isVisible()
    assert progress.current is None
    assert set(progress.durations) == set(StartupPhase) - {StartupPhase.PREPARING_WORKERS}


LONGEST_MESSAGE = ("Preparing the background workers and opening your library of works, this can take a few seconds "
                   "the first time the application starts")


@pytest.mark.parametrize("pixel_ratio", [1.0, 1.25, 1.5, 2.0])
@pytest.mark.parametrize("font_scale", [1.0, 1.5])
def test_the_splash_fits_its_content_at_every_screen_scale_and_text_size(qtbot, english, monkeypatch, pixel_ratio,
                                                                          font_scale):
    """Nothing is clipped: every piece is inside the window, the longest message (wrapped) fits its box and the
    rendered window has no ink outside the logo, the message, the bar and the border."""
    base_font = theme.ui_font
    monkeypatch.setattr(theme, "ui_font", lambda size=theme.FONT_SIZE, weight=None: base_font(round(size * font_scale)))
    messages = [phase.text for phase in PHASES] + [LONGEST_MESSAGE]
    splash = SplashWindow(messages)
    qtbot.addWidget(splash)
    monkeypatch.setattr(splash, "devicePixelRatioF", lambda: pixel_ratio)
    layout = splash._fit(messages)
    splash.layout_now = layout
    window = QRect(QPoint(0, 0), layout.size)
    metrics = QFontMetrics(theme.ui_font(theme.FONT_SIZE_TITLE))
    for piece in (layout.logo, layout.text, layout.bar, layout.author, layout.made_in):
        assert window.contains(piece), (piece, window)
    for message in messages:
        needed = metrics.boundingRect(0, 0, layout.text.width(), 0, Qt.TextFlag.TextWordWrap, message)
        assert needed.height() <= layout.text.height() and needed.width() <= layout.text.width()
    caption_metrics = QFontMetrics(theme.ui_font(theme.FONT_SIZE_CAPTION))
    for caption in (SplashWindow.author_text(), SplashWindow.made_in_text()):
        assert caption_metrics.horizontalAdvance(caption) <= layout.author.width(), caption
    assert layout.text.top() > layout.logo.bottom() and layout.bar.top() > layout.text.bottom()
    assert layout.author.top() > layout.bar.bottom()
    assert layout.made_in.top() > layout.author.bottom(), "the two caption lines overlap"

    splash.message = LONGEST_MESSAGE
    image = QImage((layout.size * pixel_ratio), QImage.Format.Format_ARGB32)
    image.setDevicePixelRatio(pixel_ratio)
    splash.render(image)
    background = QColor(theme.BACKGROUND).rgb()
    allowed = [area.adjusted(-2, -2, 2, 2)
               for area in (layout.logo, layout.text, layout.bar, layout.author, layout.made_in)]
    scale = image.devicePixelRatio()
    for y in range(image.height()):
        for x in range(image.width()):
            point = QPoint(int(x / scale), int(y / scale))
            on_border = (point.x() >= layout.size.width() - 4 or point.y() >= layout.size.height() - 4
                         or point.x() < 4 or point.y() < 4)
            if image.pixel(x, y) != background and not on_border:
                assert any(area.contains(point) for area in allowed), point
    for edge in (QPoint(0, layout.size.height() // 2), QPoint(layout.size.width() - 1, layout.size.height() // 2)):
        assert image.pixel(int(edge.x() * scale), int(edge.y() * scale)) != background
