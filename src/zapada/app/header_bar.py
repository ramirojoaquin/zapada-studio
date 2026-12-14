"""The top bar of the main window: back, work title with its chips, visible parts, full screen, jobs, palette,
settings and About."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFrame, QHBoxLayout, QToolButton, QWidget

from zapada.app.shortcuts import SHORTCUTS_BY_ID, tooltip_for
from zapada.app.tasks.job_indicator import JobIndicator
from zapada.app.ui import brand, theme
from zapada.app.ui.controls import BadgeButton, ElidedLabel, IconButton

HEADER_PART_ACTIONS = ("toggle_video", "choose_viewer", "toggle_split", "toggle_sidebar")

# Qt's QWIDGETSIZE_MAX, which PySide6 does not export.
QWIDGETSIZE_MAX = (1 << 24) - 1

# The logo leaves room above and below inside theme.HEADER_HEIGHT.
HEADER_LOGO_HEIGHT = 26


class HeaderBar(QFrame):
    """Back button, work title with its chips and the Play-along switch, part buttons, full screen, jobs, command
    palette, settings and About."""

    def __init__(self, actions: dict[str, QAction], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HeaderBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedHeight(theme.HEADER_HEIGHT)
        self.back_button = self._action_button(actions["show_library"])
        self.logo_label = brand.WordmarkLabel(HEADER_LOGO_HEIGHT)
        self.title_label = ElidedLabel("")
        self.title_label.setObjectName("HeaderTitle")
        self.title_label.hide()
        self.part_buttons = [self._action_button(actions[action_id]) for action_id in HEADER_PART_ACTIONS]
        self.fullscreen_button = self._action_button(actions["toggle_fullscreen"])
        self.job_indicator = JobIndicator()
        self.jobs_button = BadgeButton("ph.queue", tooltip_for(SHORTCUTS_BY_ID["toggle_jobs"]))
        self.jobs_button.setDefaultAction(actions["toggle_jobs"])
        self.palette_button = self._action_button(actions["command_palette"])
        self.settings_button = self._action_button(actions["show_settings"])
        self.about_button = self._action_button(actions["show_about"])
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_2, 0, theme.SPACE_2, 0)
        layout.setSpacing(theme.SPACE_1)
        layout.addWidget(self.back_button)
        layout.addSpacing(theme.SPACE_2)
        layout.addWidget(self.logo_label, 1, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.title_label, 1)
        self.work_extras: QWidget | None = None
        self.work_controls = QWidget()
        work_layout = QHBoxLayout(self.work_controls)
        work_layout.setContentsMargins(0, 0, 0, 0)
        work_layout.setSpacing(theme.SPACE_1)
        for button in self.part_buttons:
            work_layout.addWidget(button)
        work_layout.addSpacing(theme.SPACE_2)
        work_layout.addWidget(self.fullscreen_button)
        layout.addWidget(self.work_controls)
        layout.addSpacing(theme.SPACE_3)
        layout.addWidget(self.job_indicator)
        for button in (self.jobs_button, self.palette_button, self.settings_button, self.about_button):
            layout.addWidget(button)

    @staticmethod
    def _action_button(action: QAction) -> QToolButton:
        button = IconButton()
        button.setDefaultAction(action)
        return button

    def set_work_extras(self, extras: QWidget) -> None:
        """Widgets the work view adds next to the title (work chips and Play-along); shown only with a work open."""
        layout = self.layout()
        layout.insertWidget(layout.indexOf(self.title_label) + 1, extras, 1)
        layout.insertSpacing(layout.indexOf(extras), theme.SPACE_3)
        extras.setVisible(self.work_controls.isVisibleTo(self))
        self.work_extras = extras

    def set_work_mode(self, is_work: bool, title: str = "") -> None:
        """The library shows the logo in the header; an open work shows its title."""
        self.back_button.setVisible(is_work)
        self.logo_label.setVisible(not is_work)
        self.title_label.setVisible(is_work)
        self.work_controls.setVisible(is_work)
        if self.work_extras is not None:
            self.work_extras.setVisible(is_work)
        self.title_label.setText(title)
        # With chips beside it the title takes only the width of its text, so the chips sit right next to it.
        is_fitted = is_work and self.work_extras is not None
        self.title_label.setMaximumWidth(self.title_label.fontMetrics().horizontalAdvance(title) + theme.SPACE_1
                                         if is_fitted else QWIDGETSIZE_MAX)
        self.title_label.update()
