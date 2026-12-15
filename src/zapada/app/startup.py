"""Startup of the app: the splash window and the phases it reports, shown before the heavy modules load.

The interface takes seconds to load (its modules, the main window with its hundreds of widgets), so this module only
imports Qt and the few light pieces it needs: the splash is up right after the QApplication exists, says in plain words
what is happening at each phase and closes when the main window shows. A second launch that hands its files to the
running app leaves before the splash is shown.
"""
from __future__ import annotations

import logging
import math
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QPoint, QRect, QRectF, QSettings, QSize, Qt
from PySide6.QtGui import QFontMetrics, QGuiApplication, QPainter, QPaintEvent
from PySide6.QtWidgets import QApplication, QWidget

from zapada.app.i18n import DEFAULT_LANGUAGE_SETTING, install_language, language_choices
from zapada.app.single_instance import claim_single_instance, paths_from_arguments
from zapada.app.ui import brand, color_palettes, theme
from zapada.project import AUTHOR
from zapada.runtime import processes

logger = logging.getLogger(__name__)

ORGANIZATION = "zapada"
APPLICATION = "zapada"
LANGUAGE_KEY = "interface/language"
THEME_KEY = "interface/theme"
PALETTE_KEY = "interface/color_palette"
HIGH_CONTRAST_KEY = "interface/high_contrast"

# The splash is sized from its content, in multiples of the height of its text (so a larger font or a larger text size
# of the system makes a larger window) and rounded to whole device pixels (125 % and 150 % scaling).
SPLASH_LOGO_LINES = 4
SPLASH_BAR_LINES = 20
SPLASH_MINIMUM_LINES = 30
SPLASH_BORDER_WIDTH = 1
SPLASH_SCREEN_FRACTION = 0.9
SPLASH_FALLBACK_SCREEN_WIDTH = 800


class StartupPhase(Enum):
    """What the app does between the launch and the main window, in order. The value is the text the splash shows."""

    LOADING_INTERFACE = QT_TRANSLATE_NOOP("Startup", "Loading the interface")
    READING_SETTINGS = QT_TRANSLATE_NOOP("Startup", "Reading your settings")
    PREPARING_WORKERS = QT_TRANSLATE_NOOP("Startup", "Preparing the background workers")
    BUILDING_WINDOW = QT_TRANSLATE_NOOP("Startup", "Building the main window")
    PREPARING_PRACTICE_AREA = QT_TRANSLATE_NOOP("Startup", "Preparing the practice area")
    OPENING_LIBRARY = QT_TRANSLATE_NOOP("Startup", "Opening your library")
    APPLYING_THEME = QT_TRANSLATE_NOOP("Startup", "Applying the theme")

    @property
    def text(self) -> str:
        return QCoreApplication.translate("Startup", self.value)


PHASES = tuple(StartupPhase)
PhaseListener = Callable[[StartupPhase], None]


@dataclass
class StartupProgress:
    """The phase the startup is in. Each listener gets every phase as it begins; the time each one took is logged."""

    listeners: list[PhaseListener] = field(default_factory=list)
    current: StartupPhase | None = None
    durations: dict[StartupPhase, float] = field(default_factory=dict)
    _phase_started: float = 0.0

    def enter(self, phase: StartupPhase) -> None:
        """Begins `phase` (closing the previous one). Phases are not repeated: a phase already seen is ignored."""
        if phase in self.durations or phase is self.current:
            return
        self._close_current()
        self.current = phase
        self._phase_started = time.perf_counter()
        for listener in self.listeners:
            listener(phase)

    def finish(self) -> None:
        self._close_current()
        self.current = None
        logger.info("Startup phases: %s", ", ".join(f"{phase.name.lower()} {seconds:.2f} s"
                                                    for phase, seconds in self.durations.items()))

    def _close_current(self) -> None:
        if self.current is not None:
            self.durations[self.current] = time.perf_counter() - self._phase_started

    @staticmethod
    def fraction_done(phase: StartupPhase) -> float:
        """How much of the startup is behind when `phase` begins, from 0 to 1 (the splash's bar)."""
        return PHASES.index(phase) / len(PHASES)


@dataclass(frozen=True)
class SplashLayout:
    """Where the logo, the message and the bar go, in the window's own coordinates."""

    size: QSize
    logo: QRect
    text: QRect
    bar: QRect
    author: QRect
    made_in: QRect


def snap_up(length: float, pixel_ratio: float) -> int:
    """`length` rounded up to a whole number of device pixels, as logical units (rounded up again, so the whole
    device pixel it needs is inside the window)."""
    ratio = max(pixel_ratio, 1.0)
    return math.ceil(math.ceil(length * ratio - 1e-9) / ratio - 1e-9)


def splash_layout(metrics: QFontMetrics, messages: list[str], logo_size: QSize, pixel_ratio: float,
                  maximum_width: int, caption_height: int = 0) -> SplashLayout:
    """The splash for these `messages` (the longest decides): as wide as the logo, the bar or the longest message
    needs (never wider than `maximum_width`), with the messages that do not fit in a line wrapped. Under the bar go
    the two caption lines, the author and "Made in Argentina" (each `caption_height` tall, none when 0)."""
    line = metrics.height()
    margin = line * 2
    bar_height = max(line // 4, 4)
    bar_width = line * SPLASH_BAR_LINES
    widest_text = max((metrics.horizontalAdvance(message) for message in messages), default=0)
    content_width = max(logo_size.width(), bar_width, widest_text, line * SPLASH_MINIMUM_LINES - 2 * margin)
    width = snap_up(min(content_width + 2 * margin, maximum_width), pixel_ratio)
    text_width = width - 2 * margin
    text_height = max((metrics.boundingRect(0, 0, text_width, 0, Qt.TextFlag.TextWordWrap, message).height()
                       for message in messages), default=line)
    text_height = max(text_height, line)
    logo = QRect((width - logo_size.width()) // 2, margin, logo_size.width(), logo_size.height())
    text = QRect(margin, logo.bottom() + 1 + margin, text_width, snap_up(text_height + line // 2, pixel_ratio))
    bar = QRect((width - bar_width) // 2, text.bottom() + 1 + line, min(bar_width, text_width), bar_height)
    author = QRect(margin, bar.bottom() + 1 + line, text_width, caption_height)
    made_in = QRect(margin, author.bottom() + 1, text_width, caption_height)
    last_bottom = made_in.bottom() + 1 if caption_height else bar.bottom() + 1
    height = snap_up(last_bottom + margin, pixel_ratio)
    return SplashLayout(QSize(width, height), logo, text, bar, author, made_in)


class SplashWindow(QWidget):
    """The window of the first seconds: the logo, the phase and a bar. Everything is painted by hand with the theme's
    tokens, so it does not depend on the style sheet (which is applied once the main window exists). Its size comes
    from its content (`splash_layout`): the text's font, the longest message of the language and the screen."""

    def __init__(self, messages: list[str] | None = None) -> None:
        super().__init__(None, Qt.WindowType.SplashScreen | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("Zapada Studio")
        self.message = ""
        self.fraction = 0.0
        self.messages = [phase.text for phase in PHASES] if messages is None else list(messages)
        self.layout_now = self._fit(self.messages)

    def _fit(self, messages: list[str]) -> SplashLayout:
        """Sizes the window for `messages` at the current font and screen."""
        ratio = self.devicePixelRatioF()
        font = theme.ui_font(theme.FONT_SIZE_TITLE)
        metrics = QFontMetrics(font)
        screen = QGuiApplication.primaryScreen()
        available = screen.availableGeometry().width() if screen is not None else SPLASH_FALLBACK_SCREEN_WIDTH
        maximum_width = int(available * SPLASH_SCREEN_FRACTION)
        logo_height = metrics.height() * SPLASH_LOGO_LINES
        logo = brand.wordmark_pixmap(logo_height, ratio)
        room = maximum_width - 4 * metrics.height()
        if logo.width() / ratio > room:
            logo_height = max(1, int(logo_height * room * ratio / logo.width()))
            logo = brand.wordmark_pixmap(logo_height, ratio)
        layout = splash_layout(metrics, messages, QSize(round(logo.width() / ratio), round(logo.height() / ratio)),
                               ratio, maximum_width, QFontMetrics(theme.ui_font(theme.FONT_SIZE_CAPTION)).height())
        self.setFixedSize(layout.size)
        return layout

    def show_phase(self, phase: StartupPhase) -> None:
        """Shows what `phase` says and repaints now: the thread is about to be busy loading. A message that is not in
        the ones the window was sized for (another language chosen meanwhile) grows it."""
        self.message = phase.text
        if self.message not in self.messages:
            self.messages.append(self.message)
            self.layout_now = self._fit(self.messages)
            self.center_on_screen()
        self.fraction = StartupProgress.fraction_done(phase)
        self.setAccessibleDescription(self.message)
        self.repaint()
        QApplication.processEvents()

    def center_on_screen(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.move(screen.availableGeometry().center() - QPoint(self.width() // 2, self.height() // 2))

    def present(self) -> None:
        """Centers the window on the screen where it appears and shows it."""
        self.center_on_screen()
        self.show()
        QApplication.processEvents()

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), theme.BACKGROUND)
        painter.setPen(theme.BORDER_STRONG)
        painter.drawRect(self.rect().adjusted(0, 0, -SPLASH_BORDER_WIDTH, -SPLASH_BORDER_WIDTH))
        layout = self.layout_now
        ratio = self.devicePixelRatioF()
        painter.drawPixmap(layout.logo.topLeft(), brand.wordmark_pixmap(layout.logo.height(), ratio))
        painter.setPen(theme.TEXT_MUTED)
        painter.setFont(theme.ui_font(theme.FONT_SIZE_TITLE))
        painter.drawText(layout.text, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop
                         | Qt.TextFlag.TextWordWrap, self.message)
        bar = QRectF(layout.bar)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.BORDER)
        painter.drawRoundedRect(bar, 2, 2)
        painter.setBrush(theme.ACCENT)
        painter.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * max(self.fraction, 0.03), bar.height()),
                                2, 2)
        painter.setPen(theme.TEXT_FAINT)
        painter.setFont(theme.ui_font(theme.FONT_SIZE_CAPTION))
        painter.drawText(layout.author, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                         self.author_text())
        painter.drawText(layout.made_in, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                         self.made_in_text())

    @staticmethod
    def author_text() -> str:
        return QCoreApplication.translate("Startup", "by %1").replace("%1", AUTHOR)

    @staticmethod
    def made_in_text() -> str:
        return QCoreApplication.translate("Startup", "Made in Argentina")


@dataclass(frozen=True)
class EarlyPreferences:
    """What the splash needs before the full settings load (their module takes about 0.15 s to import)."""

    language: str
    theme: str
    palette: str
    is_high_contrast: bool = False


def read_early_preferences(store: QSettings | None = None) -> EarlyPreferences:
    """The language, theme, data palette and high contrast of the settings, read straight from the store with the same
    validation (an unknown value falls back to the default) as AppSettings."""
    store = store or QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, ORGANIZATION, APPLICATION)

    def choice(key: str, default: str, allowed: set[str] | tuple[str, ...]) -> str:
        value = str(store.value(key, default))
        return value if value in allowed else default

    return EarlyPreferences(choice(LANGUAGE_KEY, DEFAULT_LANGUAGE_SETTING, language_choices()),
                            choice(THEME_KEY, theme.SYSTEM, theme.THEME_CHOICES),
                            choice(PALETTE_KEY, color_palettes.STANDARD, color_palettes.PALETTE_NAMES),
                            str(store.value(HIGH_CONTRAST_KEY, "false")) == "true")


def identify_application(application: QApplication) -> None:
    """Name, desktop file and icon of the app: the main window and each dialog inherit the icon."""
    application.setOrganizationName(ORGANIZATION)
    application.setApplicationName(APPLICATION)
    application.setApplicationDisplayName("Zapada Studio")
    application.setDesktopFileName("zapada-studio")
    application.setWindowIcon(brand.app_icon())


def run() -> int:
    """The app's entry point: the application and the splash first, then the interface's modules and the window."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    processes.disable_error_dialogs()
    application = QApplication(sys.argv)
    identify_application(application)
    paths = paths_from_arguments(application.arguments()[1:])
    instance = claim_single_instance(paths)
    if instance is None:
        return 0
    preferences = read_early_preferences()
    install_language(preferences.language)
    theme.load_bundled_fonts()
    theme.apply_theme(preferences.theme, application, is_style_sheet_deferred=True)
    theme.apply_palette(preferences.palette, is_style_sheet_deferred=True)
    theme.apply_high_contrast(preferences.is_high_contrast, is_style_sheet_deferred=True)
    splash = SplashWindow()
    progress = StartupProgress([splash.show_phase])
    splash.present()
    progress.enter(StartupPhase.LOADING_INTERFACE)
    from zapada.app.main_window import run_main_window

    return run_main_window(application, instance, paths, progress, splash)
