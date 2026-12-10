"""Mode decision dialog (IMP-04).

It opens over the import window when the detection is doubtful or the user asked to change the mode during the
countdown of a confident detection; it explains what it detected and why, and what each mode does. Two paths:
"Continue with <mode>" (default button, Enter) or "Change the mode", which shows the manual choice of the 3 modes.
Closing it with Escape or the X decides nothing: the import keeps waiting and the dialog opens again from its strip
(ModeDecisionPanel). The state lives in the ImportSession; this only shows it and sends the clicks.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from zapada.app.library.import_session import ImportSession, ModeQuestion
from zapada.app.player.audio_preview import PREVIEW_SECONDS, AudioPreview
from zapada.app.tasks.job_widgets import set_text, small_button
from zapada.app.ui import theme
from zapada.app.ui.live_text import bind_text, on_language_change, translate
from zapada.works import pipeline
from zapada.works.modes import (
    GROUP_BAND,
    GROUP_ORCHESTRA,
    GROUP_PIANO,
    MODE_BAND,
    MODE_ORCHESTRA,
    MODE_PIANO_SOLO,
    MODES,
)
from zapada.works.work import WorkPaths

DIALOG_WIDTH = 520
PAGE_DETECTED = 0
PAGE_CHOOSING = 1


def mode_name(mode: str) -> str:
    """The name of a mode as the import dialog and the question show it (Orchestra with its badge, IMP-11)."""
    return {
        MODE_PIANO_SOLO: translate("ModeDecision", "Piano solo"),
        MODE_BAND: translate("ModeDecision", "Band"),
        MODE_ORCHESTRA: translate("ModeDecision", "Orchestra (experimental)"),
    }[mode]


def mode_effect(mode: str) -> str:
    """What the import does with the work in that mode, in plain language."""
    return {
        MODE_PIANO_SOLO: translate(
            "ModeDecision", "It transcribes the recording as it is, without separating it. The best option for one "
                            "piano alone."),
        MODE_BAND: translate(
            "ModeDecision", "It separates the instruments (voice, drums, bass, guitar, piano and others) and "
                            "transcribes the separated piano. It takes longer."),
        MODE_ORCHESTRA: translate(
            "ModeDecision", "It transcribes the whole mix without separating it. Experimental: it is a stopgap until "
                            "orchestras get their own treatment."),
    }[mode]


def percent(value: float) -> int:
    return round(float(value) * 100)


def detection_reason(mode: str, is_doubtful: bool, scores: dict) -> str:
    """Why the detection chose that mode, with the data it saved (CLAP scores and energy per track). Without scores (an
    old choice or one made by hand) there is nothing to explain and it returns empty."""
    clap = scores.get("clap")
    if not isinstance(clap, dict) or not clap:
        return ""
    piano, orchestra, band = (percent(clap.get(group, 0.0)) for group in (GROUP_PIANO, GROUP_ORCHESTRA, GROUP_BAND))
    if is_doubtful:
        return translate("ModeDecision", "It sounds {band} % like a band and {orchestra} % like an orchestra: too "
                                         "close to be sure. Band is only a provisional guess.").format(
            band=band, orchestra=orchestra)
    if mode == MODE_PIANO_SOLO:
        reason = translate("ModeDecision", "It sounds like one piano alone ({piano} % confidence).").format(piano=piano)
        stem_shares = scores.get("stem_shares")
        if isinstance(stem_shares, dict) and "piano" in stem_shares:
            reason += " " + translate("ModeDecision", "After separating a short excerpt, the piano carries {share} % "
                                                      "of the sound.").format(share=percent(stem_shares["piano"]))
        return reason
    if mode == MODE_ORCHESTRA:
        return translate("ModeDecision", "It sounds more like an orchestra (strings, winds, brass) than like a band: "
                                         "{orchestra} % orchestra against {band} % band.").format(
            orchestra=orchestra, band=band)
    return translate("ModeDecision", "It sounds more like a band (voice, drums, bass, guitars) than like an "
                                     "orchestra: {band} % band against {orchestra} % orchestra.").format(
        band=band, orchestra=orchestra)


class ModeDecisionDialog(QDialog):
    def __init__(self, session: ImportSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self.setObjectName("ModeDecisionDialog")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setMinimumWidth(DIALOG_WIDTH)
        self.preview = AudioPreview(self)
        self.preview.playing_changed.connect(self._on_playing_changed)
        self.preview.failed.connect(self._on_preview_failed)

        self.title_label = QLabel()
        self.title_label.setObjectName("Caption")
        self.title_label.setWordWrap(True)
        self.headline = QLabel()
        self.headline.setObjectName("TaskTitle")
        self.headline.setWordWrap(True)
        self.reason = QLabel()
        self.reason.setObjectName("ConfirmText")
        self.reason.setWordWrap(True)
        self.effect = QLabel()
        self.effect.setObjectName("Caption")
        self.effect.setWordWrap(True)
        self.notice = QLabel()
        self.notice.setObjectName("Caption")
        self.notice.setWordWrap(True)
        self.listen_button = small_button(self._listen_text, "ph.speaker-high")
        self.listen_button.clicked.connect(self.toggle_preview)
        self.change_button = QPushButton()
        bind_text(self.change_button, lambda: self.tr("Change the mode"))
        self.change_button.clicked.connect(self.show_choices)
        self.continue_button = QPushButton()
        self.continue_button.setProperty("variant", "primary")
        self.continue_button.setDefault(True)
        self.continue_button.clicked.connect(self.continue_with_detected)

        self.choice_title = QLabel()
        self.choice_title.setObjectName("TaskTitle")
        self.choice_title.setWordWrap(True)
        self.mode_buttons: dict[str, QPushButton] = {}
        self.mode_effects: dict[str, QLabel] = {}
        self.back_button = QPushButton()
        bind_text(self.back_button, lambda: self.tr("Back"))
        self.back_button.clicked.connect(self.show_detected)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_detected_page())
        self.stack.addWidget(self._build_choosing_page())
        listen_row = QHBoxLayout()
        listen_row.setContentsMargins(0, 0, 0, 0)
        listen_row.addWidget(self.listen_button)
        listen_row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_3)
        layout.addWidget(self.stack)
        layout.addLayout(listen_row)
        session.changed.connect(self.refresh)
        on_language_change(self, self.refresh)
        self.refresh()

    def _build_detected_page(self) -> QWidget:
        page = QWidget()
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(theme.SPACE_2)
        buttons.addStretch(1)
        buttons.addWidget(self.change_button)
        buttons.addWidget(self.continue_button)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_3)
        for widget in (self.title_label, self.headline, self.reason, self.effect, self.notice):
            layout.addWidget(widget)
        layout.addStretch(1)
        layout.addLayout(buttons)
        return page

    def _build_choosing_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.choice_title)
        for mode in MODES:
            button = QPushButton()
            bind_text(button, lambda mode=mode: mode_name(mode))
            button.clicked.connect(lambda _checked=False, mode=mode: self.choose(mode))
            effect = QLabel()
            effect.setObjectName("Caption")
            effect.setWordWrap(True)
            effect.setContentsMargins(theme.SPACE_3, 0, 0, theme.SPACE_2)
            self.mode_buttons[mode], self.mode_effects[mode] = button, effect
            layout.addWidget(button)
            layout.addWidget(effect)
        layout.addStretch(1)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.addWidget(self.back_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        return page

    def _listen_text(self) -> str:
        if self.preview.is_playing:
            return self.tr("Stop")
        return self.tr("Listen {seconds} s").format(seconds=round(PREVIEW_SECONDS))

    def _continue_text(self) -> str:
        detected = self.session.detected_mode
        return self.tr("Continue with {mode}").format(mode=mode_name(detected.value)) if detected else ""

    def refresh(self) -> None:
        """Shows what the session waits for; if it no longer waits for anything (it was decided) it closes."""
        session = self.session
        detected = session.detected_mode
        if not session.needs_user_decision or detected is None:
            self.hide()
            return
        is_doubtful = session.mode_question == ModeQuestion.DOUBTFUL
        if is_doubtful:
            title = self.tr("I am not sure about the mode")
            headline = self.tr("It looks like {mode}, but it could be an orchestra.").format(
                mode=mode_name(detected.value))
            notice = self.tr("Meanwhile, the steps that serve both are already running.")
        else:
            title = self.tr("Mode detected")
            headline = self.tr("I detected: {mode}.").format(mode=mode_name(detected.value))
            notice = self.tr("The import is waiting for your decision.")
        set_text(self.title_label, title)
        set_text(self.continue_button, self._continue_text())
        set_text(self.headline, headline)
        set_text(self.reason, detection_reason(detected.value, is_doubtful, detected.scores))
        self.reason.setVisible(bool(self.reason.text()))
        set_text(self.effect, self.tr("If you continue: {effect}").format(effect=mode_effect(detected.value)))
        set_text(self.notice, notice)
        set_text(self.choice_title, self.tr("Choose what is in the recording"))
        for mode, effect in self.mode_effects.items():
            set_text(effect, mode_effect(mode))
        self.setWindowTitle(title)

    def open_for_decision(self) -> None:
        """Opens the dialog on its first page (also when reopening it after closing it without deciding)."""
        if not self.session.needs_user_decision:
            return
        self.refresh()
        if self.session.mode_question == ModeQuestion.CHOOSING:
            self.show_choices()
        else:
            self.show_detected()
        self.open()

    def show_detected(self) -> None:
        self.stack.setCurrentIndex(PAGE_DETECTED)
        self.continue_button.setFocus()

    def show_choices(self) -> None:
        self.stack.setCurrentIndex(PAGE_CHOOSING)

    def continue_with_detected(self) -> None:
        self.preview.stop()
        self.session.accept_detected_mode()

    def choose(self, mode: str) -> None:
        self.preview.stop()
        self.session.choose_mode(mode)

    def toggle_preview(self) -> None:
        """Listen to 10 s from the center of the recording, or stop the listen if it already sounds."""
        if self.preview.is_playing:
            self.preview.stop()
            return
        paths = WorkPaths(self.session.root)
        duration = float(pipeline.read_work_document(paths).get("duration") or 0.0)
        self.preview.play(paths.audio_file, duration)

    def _on_playing_changed(self, _is_playing: bool) -> None:
        set_text(self.listen_button, self._listen_text())

    def _on_preview_failed(self, detail: str) -> None:
        set_text(self.notice, self.tr("The recording could not be played: {detail}").format(detail=detail))

    def hideEvent(self, event) -> None:
        """Closing the dialog stops the listen: something no longer visible does not keep sounding."""
        self.preview.stop()
        super().hideEvent(event)
