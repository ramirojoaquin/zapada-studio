"""Mode strip in the progress dialog of an import (IMP-04).

With a confident detection it counts down (10 s) and goes on by itself with the detected mode; the strip offers
"Continue now" and "Change the mode" (which stops the countdown and opens the choice). With a doubtful detection, or
if the user asked to change the mode, the import waits: the strip says so and offers "Decide the mode", which opens
the dialog (mode_decision_dialog.py). It is the place to come back to if the dialog was closed without deciding, and
the one that stays in view when the import goes on in the background.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from zapada.app.library.import_session import ImportSession, ModeQuestion
from zapada.app.library.mode_decision_dialog import ModeDecisionDialog, mode_name
from zapada.app.tasks.job_widgets import set_text, small_button
from zapada.app.ui import theme
from zapada.app.ui.live_text import on_language_change


class ModeDecisionPanel(QFrame):
    def __init__(self, session: ImportSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ConfirmStrip")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.session = session
        self.dialog = ModeDecisionDialog(session, self)
        self.message = QLabel()
        self.message.setObjectName("ConfirmText")
        self.message.setWordWrap(True)
        self.decide_button = small_button(lambda: self.tr("Decide the mode"), "ph.pencil-simple")
        self.decide_button.clicked.connect(self.ask)
        self.follow_now_button = small_button(lambda: self.tr("Continue now"), "ph.fast-forward", "primary")
        self.follow_now_button.clicked.connect(session.accept_detected_mode)
        self.change_button = small_button(lambda: self.tr("Change the mode"), "ph.pencil-simple")
        self.change_button.clicked.connect(self.change_mode)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_2, theme.SPACE_3, theme.SPACE_2)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.message, 1)
        for button in (self.change_button, self.follow_now_button, self.decide_button):
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
        session.changed.connect(self.refresh)
        on_language_change(self, self.refresh)
        self.refresh()

    def refresh(self) -> None:
        session = self.session
        question = session.mode_question
        self.setVisible(question != ModeQuestion.NONE)
        detected = session.detected_mode
        if question == ModeQuestion.NONE or detected is None:
            return
        is_countdown = question == ModeQuestion.COUNTDOWN
        self.follow_now_button.setVisible(is_countdown)
        self.change_button.setVisible(is_countdown)
        self.decide_button.setVisible(not is_countdown)
        if is_countdown:
            message = self.tr("Detected: {mode}. It continues by itself in {seconds} s.").format(
                mode=mode_name(detected.value), seconds=session.seconds_until_continue)
        elif question == ModeQuestion.DOUBTFUL:
            message = self.tr("It is not clear whether it is a band or an orchestra. It is waiting for your decision.")
        else:
            message = self.tr("Detected: {mode}. It is waiting for your decision.").format(
                mode=mode_name(detected.value))
        set_text(self.message, message)

    def change_mode(self) -> None:
        """"Change the mode" during the countdown: it stops and the choice opens."""
        self.session.request_mode_change()
        self.ask()

    def ask(self) -> None:
        """Opens the decision dialog (only if the user has to decide: not during the countdown)."""
        if not self.session.needs_user_decision:
            return
        self.dialog.open_for_decision()
