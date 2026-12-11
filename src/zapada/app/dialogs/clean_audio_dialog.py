"""Clean audio dialog (COMP-21): removes mains hum, background noise and clicks from the original audio, without AI,
into a separate file (the original is untouched). Then it lets the user listen to 10 s from the middle with A
(original) and B (clean) and discard the cleanup. The work view queues the `clean-audio` job
(zapada.works.clean_audio) and reports when it finishes with `refresh()`."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from zapada.app.player.audio_preview import AudioPreview
from zapada.app.ui import theme
from zapada.app.ui.controls import SegmentedControl
from zapada.app.ui.live_text import bind_call, bind_text, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.audio.clean_audio import CleanOptions
from zapada.works.clean_audio import discard_clean_audio, has_clean_audio, read_clean_report
from zapada.works.work import WorkPaths

SIDE_ORIGINAL, SIDE_CLEAN = "original", "clean"


class CleanAudioDialog(QDialog):
    """`clean_requested` carries the choices; the work view queues the job and calls `set_is_running`."""

    clean_requested = Signal(object)
    discarded = Signal()

    def __init__(self, paths: WorkPaths, is_running: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CleanAudioDialog")
        self.paths = paths
        self.is_running = is_running
        self.preview = AudioPreview(self)
        self.setMinimumWidth(520)
        bind_call(self, lambda: self.setWindowTitle(translate("CleanAudioDialog", "Clean the audio")))
        title = QLabel()
        title.setObjectName("Title")
        bind_text(title, lambda: translate("CleanAudioDialog", "Clean the audio"))
        intro = QLabel()
        intro.setObjectName("Caption")
        intro.setWordWrap(True)
        bind_text(intro, lambda: translate(
            "CleanAudioDialog", "Takes out the mains hum (50 or 60 Hz and its harmonics), the background noise and the "
                                "clicks of the original audio, without AI. The result is saved apart: the original "
                                "is never changed."))
        self.hum_check = QCheckBox()
        bind_text(self.hum_check, lambda: translate("CleanAudioDialog", "Mains hum (50 or 60 Hz)"))
        self.noise_check = QCheckBox()
        bind_text(self.noise_check, lambda: translate("CleanAudioDialog", "Background noise"))
        self.clicks_check = QCheckBox()
        bind_text(self.clicks_check, lambda: translate("CleanAudioDialog", "Clicks"))
        self.checks = (self.hum_check, self.noise_check, self.clicks_check)
        for check in self.checks:
            check.setChecked(True)
            check.toggled.connect(self.refresh)
        self.clean_button = QPushButton()
        self.clean_button.setProperty("variant", "primary")
        self.clean_button.clicked.connect(self._request_clean)
        self.status_label = QLabel()
        self.status_label.setObjectName("Caption")
        self.status_label.setWordWrap(True)
        self.report_label = QLabel()
        self.report_label.setWordWrap(True)
        self.ab = SegmentedControl()
        self.ab.add_option(SIDE_ORIGINAL, lambda: translate("CleanAudioDialog", "A  Original"))
        self.ab.add_option(SIDE_CLEAN, lambda: translate("CleanAudioDialog", "B  Clean"))
        self.ab.set_current(SIDE_ORIGINAL)
        self.ab.selected.connect(self._on_side_changed)
        self.listen_button = QPushButton()
        self.listen_button.clicked.connect(self.toggle_listening)
        self.discard_button = QPushButton()
        bind_text(self.discard_button, lambda: translate("CleanAudioDialog", "Discard the cleaning"))
        self.discard_button.clicked.connect(self.discard)
        self.close_button = QPushButton()
        bind_text(self.close_button, lambda: translate("CleanAudioDialog", "Close"))
        self.close_button.clicked.connect(self.close)
        listen_row = QHBoxLayout()
        listen_row.setSpacing(theme.SPACE_2)
        listen_row.addWidget(self.ab)
        listen_row.addWidget(self.listen_button)
        listen_row.addStretch(1)
        buttons = QHBoxLayout()
        buttons.setSpacing(theme.SPACE_2)
        buttons.addWidget(self.discard_button)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_3)
        for widget in (title, intro, *self.checks):
            layout.addWidget(widget)
        layout.addWidget(self.clean_button)
        layout.addWidget(self.status_label)
        layout.addWidget(self.report_label)
        layout.addLayout(listen_row)
        layout.addStretch(1)
        layout.addLayout(buttons)
        self.preview.playing_changed.connect(self._refresh_listen_button)
        self.preview.failed.connect(self._show_listening_problem)
        bind_call(self, self.refresh)
        self._enable_resets()

    def _enable_resets(self) -> None:
        for check in self.checks:
            enable_reset_on_right_click(check, lambda check=check: check.setChecked(True),
                                        lambda: translate("CleanAudioDialog", "on"))
        enable_reset_on_right_click(self.ab, lambda: self.ab.choose(SIDE_ORIGINAL),
                                    lambda: translate("CleanAudioDialog", "A  Original"))

    # Estado ----------------------------------------------------------------------------------------------------------

    def options(self) -> CleanOptions:
        return CleanOptions(is_hum_removed=self.hum_check.isChecked(), is_noise_reduced=self.noise_check.isChecked(),
                            are_clicks_removed=self.clicks_check.isChecked())

    def has_result(self) -> bool:
        return has_clean_audio(self.paths)

    def can_clean(self) -> bool:
        return (not self.is_running and self.paths.audio_file.is_file() and any(c.isChecked() for c in self.checks))

    def set_is_running(self, is_running: bool) -> None:
        self.is_running = is_running
        self.refresh()

    def refresh(self) -> None:
        """Reads the disk again: buttons, status, measurement and A/B depending on whether a cleanup exists."""
        has_result = self.has_result()
        self.clean_button.setEnabled(self.can_clean())
        self.clean_button.setText(translate("CleanAudioDialog", "Clean again") if has_result
                                  else translate("CleanAudioDialog", "Clean"))
        self.status_label.setText(self._status_text())
        self.report_label.setText(self._report_text())
        self.report_label.setVisible(has_result)
        for widget in (self.ab, self.listen_button, self.discard_button):
            widget.setEnabled(has_result and not self.is_running)
            widget.setToolTip("" if has_result else translate("CleanAudioDialog", "Clean the audio first"))
        if not has_result:
            self.preview.stop()
        self._refresh_listen_button()

    def _status_text(self) -> str:
        if self.is_running:
            return translate("CleanAudioDialog", "Cleaning the audio: follow it in the Jobs panel")
        if not self.paths.audio_file.is_file():
            return translate("CleanAudioDialog", "This work has no original audio to clean")
        if not any(check.isChecked() for check in self.checks):
            return translate("CleanAudioDialog", "Choose what to clean")
        if self.has_result():
            return translate("CleanAudioDialog", "Listen to the original (A) and the cleaned audio (B) and keep the "
                                                 "one you like. The original stays untouched.")
        return translate("CleanAudioDialog", "Not cleaned yet")

    def _report_text(self) -> str:
        report = read_clean_report(self.paths)
        if report is None:
            return ""
        result = report["result"]
        lines = []
        if result["hum_hz"]:
            lines.append(translate("CleanAudioDialog", "Hum of {hertz} Hz: {before:.0f} dB to {after:.0f} dB").format(
                hertz=f"{result['hum_hz']:g}", before=result["hum_before_db"], after=result["hum_after_db"]))
        elif report["options"]["hum"]:
            lines.append(translate("CleanAudioDialog", "No mains hum found"))
        lines.append(translate("CleanAudioDialog", "Clicks repaired: {count}").format(count=result["clicks_removed"]))
        lines.append(translate("CleanAudioDialog", "Noise floor: {before:.0f} dB to {after:.0f} dB").format(
            before=result["noise_floor_before_db"], after=result["noise_floor_after_db"]))
        return "\n".join(lines)

    def _request_clean(self) -> None:
        if self.can_clean():
            self.preview.stop()
            self.clean_requested.emit(self.options())

    # A/B y descarte --------------------------------------------------------------------------------------------------

    def side_file(self) -> Path:
        return self.paths.clean_audio_file if self.ab.current() == SIDE_CLEAN else self.paths.audio_file

    def toggle_listening(self) -> None:
        if self.preview.is_playing:
            self.preview.stop()
            return
        self._listen()

    def _listen(self) -> None:
        report = read_clean_report(self.paths)
        if report is not None and self.side_file().is_file():
            self.preview.play(self.side_file(), float(report["seconds"]))

    def _on_side_changed(self, _side: str) -> None:
        """Switching from A to B (or back) while playing continues with the same span, now from the other audio."""
        if self.preview.is_playing:
            self._listen()

    def _refresh_listen_button(self, _is_playing: bool = False) -> None:
        self.listen_button.setText(translate("CleanAudioDialog", "Stop") if self.preview.is_playing
                                   else translate("CleanAudioDialog", "Listen 10 s"))

    def _show_listening_problem(self, detail: str) -> None:
        self.status_label.setText(translate("CleanAudioDialog", "Could not play the audio: {error}").format(
            error=detail))

    def discard(self) -> None:
        """Deletes the cleanup and its report; the original stays."""
        self.preview.stop()
        if discard_clean_audio(self.paths):
            self.discarded.emit()
        self.ab.choose(SIDE_ORIGINAL)
        self.refresh()

    def done(self, result: int) -> None:
        self.preview.stop()
        super().done(result)


def clean_job_label(title: str) -> str:
    return translate("CleanAudioDialog", "Clean the audio: {work}").format(work=title)
