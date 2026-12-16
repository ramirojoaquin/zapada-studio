"""The update piece of the interface: `UpdatePanel` shows the state of `UpdateController` (checking, up to date, a new
version with its notes, downloading with its figures, ready to restart, or a failure with a way to retry) and holds
the buttons of each state. It is the body of the update card (`UpdateCard`, a window beside the app) and the
"Updates" block of Settings, so both always say the same thing."""
from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from zapada import project
from zapada.app import i18n
from zapada.app.dialogs.about_dialog import link_html, make_link_label
from zapada.app.tasks.step_labels import format_download_progress, format_remaining
from zapada.app.ui import theme
from zapada.app.ui.content_height import ContentHeight
from zapada.app.ui.display_format import format_percent
from zapada.app.ui.icons import solid_icon
from zapada.app.ui.live_text import bind_call
from zapada.app.update_state import INSTALL_BY_PAGE, INSTALL_BY_SYSTEM, UpdateState

if TYPE_CHECKING:
    from zapada.app.update_controller import UpdateController

BADGE_SIZE = 48
BADGE_ICON_SIZE = 26
NOTES_HEIGHT = 132
CARD_MINIMUM_WIDTH = 500
PROGRESS_STEPS = 1000


class UpdatePanel(QFrame):
    """One state at a time. `is_card` adds the buttons that only make sense in the card ("Later", "Close")."""

    def __init__(self, controller: UpdateController, is_card: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("UpdatePanel")
        self.controller = controller
        self.is_card = is_card

        self.badge = QLabel()
        self.badge.setObjectName("UpdateBadge")
        self.badge.setFixedSize(BADGE_SIZE, BADGE_SIZE)
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label = QLabel()
        self.title_label.setObjectName("Title")
        self.title_label.setWordWrap(True)
        self.subtitle_label = QLabel()
        self.subtitle_label.setObjectName("Muted")
        self.subtitle_label.setWordWrap(True)

        self.notes_heading = QLabel()
        self.notes_heading.setObjectName("SectionTitle")
        self.notes_view = QTextBrowser()
        self.notes_view.setObjectName("ReleaseNotes")
        self.notes_view.setOpenExternalLinks(True)
        self.notes_view.setFixedHeight(NOTES_HEIGHT)
        theme.bind_style_sheet(self.notes_view, lambda: (
            f"QTextBrowser {{ background: {theme.SURFACE.name()}; border: 1px solid {theme.BORDER.name()}; "
            f"border-radius: {theme.RADIUS_SMALL}px; padding: {theme.SPACE_2}px; }}"))
        self.notes_link = make_link_label("")
        self.notes_link.setObjectName("ReleaseNotesLink")
        self.notes_link.setWordWrap(True)

        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("UpdateProgress")
        self.progress_bar.setRange(0, PROGRESS_STEPS)
        self.progress_bar.setTextVisible(False)
        self.detail_label = QLabel()
        self.detail_label.setObjectName("Caption")
        self.detail_label.setWordWrap(True)

        self.check_button = self._button("UpdateCheck", "")
        self.install_button = self._button("UpdateInstall", "primary")
        self.skip_button = self._button("UpdateSkip", "")
        self.later_button = self._button("UpdateLater", "ghost")
        self.cancel_button = self._button("UpdateCancelDownload", "")
        self.restart_button = self._button("UpdateRestart", "primary")
        self.close_button = self._button("UpdateCloseCard", "")
        self.check_button.clicked.connect(lambda: controller.check_now(show_card=is_card))
        self.install_button.clicked.connect(lambda: controller.start_update(show_card=is_card))
        self.skip_button.clicked.connect(controller.skip_version)
        self.later_button.clicked.connect(controller.later)
        self.cancel_button.clicked.connect(controller.cancel_download)
        self.restart_button.clicked.connect(controller.restart)
        self.close_button.clicked.connect(controller.dismiss)

        heading = QVBoxLayout()
        heading.setSpacing(theme.SPACE_1)
        heading.addWidget(self.title_label)
        heading.addWidget(self.subtitle_label)
        top = QHBoxLayout()
        top.setSpacing(theme.SPACE_4)
        top.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignTop)
        top.addLayout(heading, 1)

        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(theme.SPACE_2)
        self.buttons.addStretch(1)
        for button in (self.later_button, self.cancel_button, self.close_button, self.check_button, self.skip_button,
                       self.install_button, self.restart_button):
            self.buttons.addWidget(button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_3)
        layout.addLayout(top)
        layout.addWidget(self.notes_heading)
        layout.addWidget(self.notes_view)
        layout.addWidget(self.notes_link)
        layout.addWidget(self.progress_bar)
        layout.addWidget(self.detail_label)
        layout.addSpacing(theme.SPACE_1)
        layout.addLayout(self.buttons)

        controller.state_changed.connect(self.refresh)
        controller.progress_changed.connect(self.refresh_progress)
        bind_call(self, self.refresh)

    @staticmethod
    def _button(name: str, variant: str) -> QPushButton:
        button = QPushButton()
        button.setObjectName(name)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if variant:
            button.setProperty("variant", variant)
        return button

    def _set_badge(self, icon_name: str, color: QColor) -> None:
        self.badge.setPixmap(solid_icon(icon_name, color).pixmap(QSize(BADGE_ICON_SIZE, BADGE_ICON_SIZE)))
        theme.bind_style_sheet(self.badge, lambda: (
            f"background: {theme.rgba(theme.ACCENT_SOFT)}; border-radius: {BADGE_SIZE // 2}px;"))

    def refresh(self) -> None:
        controller = self.controller
        state = controller.state
        update = controller.update
        version = update.version if update is not None else ""
        visible: set[QWidget] = set()
        is_announced = update is not None and state == UpdateState.AVAILABLE
        notes = update.notes_for(i18n.installed_language) if is_announced else ""
        is_progress = state in (UpdateState.CHECKING, UpdateState.DOWNLOADING)
        icon_name, color = "ph.arrow-circle-up", theme.ACCENT_TEXT
        if state == UpdateState.CHECKING:
            title, subtitle = self.tr("Checking for updates..."), self.tr("Looking for a new version of Zapada Studio.")
            icon_name = "ph.arrows-clockwise"
        elif state == UpdateState.UP_TO_DATE:
            title = self.tr("Zapada Studio is up to date")
            subtitle = self.tr("You have the latest version, {version}.").format(version=project.read_version())
            icon_name, color = "ph.check-circle", theme.SUCCESS
            visible.add(self.close_button if self.is_card else self.check_button)
        elif state == UpdateState.AVAILABLE:
            title = self.tr("Zapada Studio {version} is available").format(version=version)
            subtitle = self._available_subtitle()
            if controller.install_kind == INSTALL_BY_SYSTEM:
                visible.add(self.skip_button)
            else:
                visible.update((self.install_button, self.skip_button))
        elif state == UpdateState.DOWNLOADING:
            title = self.tr("Downloading Zapada Studio {version}").format(version=version)
            subtitle = self.tr("It installs when the download ends. You can keep using the app.")
            icon_name = "ph.download-simple"
            visible.add(self.cancel_button)
        elif state == UpdateState.READY:
            title = self.tr("Zapada Studio {version} is ready").format(version=version)
            subtitle = self.tr(
                "Restart to finish the update: the app closes, installs it and opens again. If you choose Later, "
                "it is installed when you quit.")
            icon_name, color = "ph.check-circle", theme.SUCCESS
            visible.add(self.restart_button)
        elif state == UpdateState.DOWNLOAD_FAILED:
            title = self.tr("The update could not be downloaded")
            subtitle = self.tr("Check your internet connection and try again. Your version keeps working as before.")
            icon_name, color = "ph.warning-circle", theme.DANGER
            visible.add(self.install_button)
        elif state == UpdateState.CHECK_FAILED:
            title = self.tr("Could not check for updates")
            subtitle = self.tr("Check your internet connection and try again.")
            icon_name, color = "ph.warning-circle", theme.DANGER
            visible.add(self.check_button)
            if self.is_card:
                visible.add(self.close_button)
        else:
            title = self.tr("Zapada Studio updates")
            subtitle = self.tr("Version {version}. Check whether there is a newer one.").format(
                version=project.read_version())
            visible.add(self.check_button)
        self.title_label.setText(title)
        self.subtitle_label.setText(subtitle)
        self._set_badge(icon_name, color)
        self.install_button.setText(self._install_text(state))
        self.skip_button.setText(self.tr("Skip this version"))
        self.later_button.setText(self.tr("Later"))
        self.cancel_button.setText(self.tr("Cancel"))
        self.restart_button.setText(self.tr("Restart now"))
        self.close_button.setText(self.tr("Close"))
        self.check_button.setText(self._check_text(state))
        if self.is_card and state in (UpdateState.AVAILABLE, UpdateState.READY, UpdateState.DOWNLOAD_FAILED):
            visible.add(self.later_button)
        for button in (self.later_button, self.cancel_button, self.close_button, self.check_button, self.skip_button,
                       self.install_button, self.restart_button):
            button.setVisible(button in visible)
        self.notes_heading.setText(self.tr("What's new"))
        self.notes_heading.setVisible(bool(notes))
        self.notes_view.setVisible(bool(notes))
        if notes:
            self.notes_view.setMarkdown(notes)
        has_page = update is not None and state == UpdateState.AVAILABLE
        self.notes_link.setVisible(has_page)
        if has_page:
            self.notes_link.setText(link_html(update.page, self.tr("Read the full release notes")))
        self.progress_bar.setVisible(is_progress)
        self.detail_label.setVisible(is_progress)
        self.refresh_progress()

    def _available_subtitle(self) -> str:
        if self.controller.install_kind == INSTALL_BY_SYSTEM:
            return self.tr("Your system's package manager updates it. You have version {version}.").format(
                version=project.read_version())
        if self.controller.install_kind == INSTALL_BY_PAGE:
            return self.tr("This installation cannot update itself: download the new version from its page. "
                           "You have version {version}.").format(version=project.read_version())
        return self.tr("You have version {version}. Nothing is downloaded until you choose Update.").format(
            version=project.read_version())

    def _install_text(self, state: UpdateState) -> str:
        if state == UpdateState.DOWNLOAD_FAILED:
            return self.tr("Try again")
        return self.tr("Download") if self.controller.install_kind == INSTALL_BY_PAGE else self.tr("Update")

    def _check_text(self, state: UpdateState) -> str:
        if state == UpdateState.CHECK_FAILED:
            return self.tr("Try again")
        return self.tr("Check again") if state == UpdateState.UP_TO_DATE else self.tr("Check for updates")

    def refresh_progress(self) -> None:
        controller = self.controller
        if controller.state == UpdateState.CHECKING:
            self.progress_bar.setRange(0, 0)
            self.detail_label.setText("")
            return
        self.progress_bar.setRange(0, PROGRESS_STEPS)
        meter = controller.meter
        self.progress_bar.setValue(round(meter.fraction * PROGRESS_STEPS))
        if controller.state != UpdateState.DOWNLOADING:
            return
        figures = [format_download_progress(meter.done, meter.total or None, meter.rate),
                   format_percent(meter.fraction), format_remaining(meter.remaining)]
        self.detail_label.setText("  ·  ".join(part for part in figures if part))


class UpdateCard(QDialog):
    """The update panel in a window of its own beside the app (it does not block it). Closing it with the window's
    own button is "Later"."""

    def __init__(self, controller: UpdateController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("UpdateCard")
        self.setWindowTitle(self.tr("Zapada Studio updates"))
        self.setModal(False)
        self.setMinimumWidth(CARD_MINIMUM_WIDTH)
        self.controller = controller
        self.panel = UpdatePanel(controller, is_card=True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.addWidget(self.panel)
        self.content_height = ContentHeight(self)

    def reject(self) -> None:
        self.controller.later()
        super().reject()
