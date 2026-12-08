"""Franja del modo en el diálogo de progreso de una importación (IMP-04).

Con una detección segura cuenta hacia atrás (10 s) y sigue sola con el modo detectado; la franja ofrece "Seguir ya" y
"Cambiar el modo" (que frena la cuenta y abre la elección). Con una detección dudosa, o si el usuario pidió cambiar el
modo, la importación espera: la franja lo dice y ofrece "Decidir el modo", que abre el cuadro de diálogo
(mode_decision_dialog.py). Es el lugar al que se vuelve si el diálogo se cerró sin decidir, y el que queda a la vista
cuando la importación sigue en segundo plano.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from zapada.app.ui import theme
from zapada.app.library.import_session import ImportSession, ModeQuestion
from zapada.app.tasks.job_widgets import set_text, small_button
from zapada.app.ui.live_text import on_language_change
from zapada.app.library.mode_decision_dialog import ModeDecisionDialog, mode_name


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
        """"Cambiar el modo" durante la cuenta: se frena y se abre la elección."""
        self.session.request_mode_change()
        self.ask()

    def ask(self) -> None:
        """Abre el cuadro de diálogo de la decisión (solo si el usuario tiene que decidir: no durante la cuenta)."""
        if not self.session.needs_user_decision:
            return
        self.dialog.open_for_decision()
