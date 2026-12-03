"""Resultado de la detección de modo en el diálogo de progreso de una importación (IMP-04).

Segura: dice qué detectó, cuenta los segundos hasta seguir sola y ofrece "Cambiar modo". Dudosa: pregunta qué hay en
la grabación, ofrece "Escuchar 10 s" y avisa que mientras tanto ya corren los pasos comunes. El estado vive en la
ImportSession (la cuenta sigue con el diálogo cerrado); este panel solo lo muestra y manda los clics.
"""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QBoxLayout, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from zapada import pipeline
from zapada.app import theme
from zapada.app.audio_preview import PREVIEW_SECONDS, AudioPreview
from zapada.app.import_session import ImportSession, ModeQuestion
from zapada.app.job_widgets import set_text, small_button
from zapada.app.live_text import on_language_change
from zapada.modes import MODE_BAND, MODE_ORCHESTRA, MODE_PIANO_SOLO, MODES
from zapada.work import WorkPaths


def translate(context: str, text: str) -> str:
    """QCoreApplication.translate abreviado: lupdate extrae las llamadas translate("Contexto", "texto")."""
    return QCoreApplication.translate(context, text)


def mode_name(mode: str) -> str:
    """El nombre de un modo como lo muestran el diálogo de importación y la pregunta (Orquesta con su marca, IMP-11)."""
    return {
        MODE_PIANO_SOLO: translate("ModeDecision", "Piano solo"),
        MODE_BAND: translate("ModeDecision", "Band"),
        MODE_ORCHESTRA: translate("ModeDecision", "Orchestra (experimental)"),
    }[mode]


class ModeDecisionPanel(QFrame):
    def __init__(self, session: ImportSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ConfirmStrip")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.session = session
        self.preview = AudioPreview(self)
        self.message = QLabel()
        self.message.setObjectName("ConfirmText")
        self.message.setWordWrap(True)
        self.detail = QLabel()
        self.detail.setObjectName("Caption")
        self.detail.setWordWrap(True)
        self.change_button = small_button(lambda: self.tr("Change mode"), "ph.pencil-simple")
        self.change_button.clicked.connect(session.request_mode_change)
        self.listen_button = small_button(self._listen_text, "ph.speaker-high")
        self.listen_button.clicked.connect(self.toggle_preview)
        self.mode_buttons = {mode: small_button(lambda mode=mode: mode_name(mode)) for mode in MODES}
        for mode, button in self.mode_buttons.items():
            button.clicked.connect(lambda _checked=False, mode=mode: self.choose(mode))
        self.preview.playing_changed.connect(self._on_playing_changed)
        self.preview.failed.connect(self._on_preview_failed)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(theme.SPACE_2)
        top.addWidget(self.message, 1)
        top.addWidget(self.listen_button, 0, Qt.AlignmentFlag.AlignTop)
        top.addWidget(self.change_button, 0, Qt.AlignmentFlag.AlignTop)
        # Los modos van en fila; si el diálogo es angosto y no entran, uno debajo del otro (_fit_choices).
        self.choices = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.choices.setContentsMargins(0, 0, 0, 0)
        self.choices.setSpacing(theme.SPACE_2)
        for button in self.mode_buttons.values():
            self.choices.addWidget(button)
        self.choices.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_2, theme.SPACE_3, theme.SPACE_2)
        layout.setSpacing(theme.SPACE_2)
        layout.addLayout(top)
        layout.addWidget(self.detail)
        layout.addLayout(self.choices)
        session.changed.connect(self.refresh)
        on_language_change(self, self.refresh)
        self.refresh()

    def _listen_text(self) -> str:
        if self.preview.is_playing:
            return self.tr("Stop")
        return self.tr("Listen {seconds} s").format(seconds=round(PREVIEW_SECONDS))

    def refresh(self) -> None:
        session = self.session
        question = session.mode_question
        self.setVisible(question != ModeQuestion.NONE)
        if question == ModeQuestion.NONE:
            self.preview.stop()
            return
        detected = session.detected_mode
        if question == ModeQuestion.COUNTDOWN and detected is not None:
            message = self.tr("Detected: {mode}. It continues on its own in {seconds} s.").format(
                mode=mode_name(detected.value), seconds=session.seconds_until_continue)
            detail = ""
        elif question == ModeQuestion.DOUBTFUL and detected is not None:
            # La regla solo duda entre banda y orquesta (modes.candidate_modes).
            message = self.tr("I am not sure whether it is a band or an orchestra. What is in the recording?")
            detail = self.tr("Meanwhile, the steps that serve both are already running.")
        else:
            message = self.tr("Choose what is in the recording.")
            detail = ""
        set_text(self.message, message)
        set_text(self.detail, detail)
        self.detail.setVisible(bool(detail))
        is_choosing = question in (ModeQuestion.DOUBTFUL, ModeQuestion.CHOOSING)
        self.change_button.setVisible(question == ModeQuestion.COUNTDOWN)
        self.listen_button.setVisible(is_choosing)
        for button in self.mode_buttons.values():
            button.setVisible(is_choosing)
        self._fit_choices()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_choices()

    def _fit_choices(self) -> None:
        margins = self.layout().contentsMargins()
        available = self.width() - margins.left() - margins.right()
        buttons = list(self.mode_buttons.values())
        needed = sum(button.sizeHint().width() for button in buttons) + self.choices.spacing() * (len(buttons) - 1)
        direction = QBoxLayout.Direction.LeftToRight if needed <= available else QBoxLayout.Direction.TopToBottom
        if self.choices.direction() != direction:
            self.choices.setDirection(direction)

    def choose(self, mode: str) -> None:
        self.preview.stop()
        self.session.choose_mode(mode)

    def toggle_preview(self) -> None:
        """Escuchar 10 s del centro de la grabación, o frenar la escucha si ya suena."""
        if self.preview.is_playing:
            self.preview.stop()
            return
        paths = WorkPaths(self.session.root)
        duration = float(pipeline.read_work_document(paths).get("duration") or 0.0)
        self.preview.play(paths.audio_file, duration)

    def _on_playing_changed(self, _is_playing: bool) -> None:
        set_text(self.listen_button, self._listen_text())

    def _on_preview_failed(self, detail: str) -> None:
        set_text(self.detail, self.tr("The recording could not be played: {detail}").format(detail=detail))
        self.detail.setVisible(True)

    def hideEvent(self, event) -> None:
        """Cerrar el diálogo frena la escucha: no sigue sonando algo que ya no se ve."""
        self.preview.stop()
        super().hideEvent(event)
