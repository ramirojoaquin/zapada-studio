"""Franja de la decisión pendiente del modo en el diálogo de progreso de una importación (IMP-04).

Mientras la importación espera que el usuario decida el modo, la franja lo dice y ofrece "Decidir el modo", que abre el
cuadro de diálogo (mode_decision_dialog.py). Es el lugar al que se vuelve si el diálogo se cerró sin decidir, y el que
queda a la vista cuando la importación sigue en segundo plano. Nada se decide solo.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from zapada.app import theme
from zapada.app.import_session import ImportSession, ModeQuestion
from zapada.app.job_widgets import set_text, small_button
from zapada.app.live_text import on_language_change
from zapada.app.mode_decision_dialog import ModeDecisionDialog, mode_name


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
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_2, theme.SPACE_3, theme.SPACE_2)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.message, 1)
        layout.addWidget(self.decide_button, 0, Qt.AlignmentFlag.AlignTop)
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
        if question == ModeQuestion.DOUBTFUL:
            message = self.tr("It is not clear whether it is a band or an orchestra. It is waiting for your decision.")
        else:
            message = self.tr("Detected: {mode}. It is waiting for your decision.").format(
                mode=mode_name(detected.value))
        set_text(self.message, message)

    def ask(self) -> None:
        """Abre el cuadro de diálogo de la decisión."""
        self.dialog.open_for_decision()
