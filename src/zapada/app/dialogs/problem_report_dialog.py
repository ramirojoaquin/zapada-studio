"""The "Report a problem" dialog: description, optional email and technical diagnostics that the user can see in full
before sending. The send runs in a worker thread (`LatestTask`); when it finishes it shows the report number, and
if it fails it offers a prefilled GitHub issue or an email, which open only on click."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from zapada import problem_report, project
from zapada.app.shortcuts import SHORTCUTS_BY_ID, translated
from zapada.app.ui import theme
from zapada.app.ui.live_text import bind_call, bind_text, translate
from zapada.app.ui.workers import LatestTask
from zapada.problem_report import ReportError

logger = logging.getLogger(__name__)

DESCRIPTION_HEIGHT = 140
DIAGNOSTICS_HEIGHT = 160


@dataclass(frozen=True)
class SendResult:
    """What the send thread returns: the report number, or the reason it failed."""

    report_id: str = ""
    error_kind: str = ""
    error_detail: str = ""


def run_send(description: str, contact_email: str, diagnostics: dict[str, Any] | None) -> SendResult:
    try:
        return SendResult(report_id=problem_report.send_problem_report(description, contact_email or None, diagnostics))
    except ReportError as error:
        return SendResult(error_kind=error.kind, error_detail=error.detail)


def error_message(kind: str) -> str:
    messages = {
        problem_report.KIND_OFFLINE: translate(
            "ProblemReportDialog", "Could not connect to the report server. Check your internet connection."),
        problem_report.KIND_CAPTCHA: translate(
            "ProblemReportDialog", "The report server did not accept the anti-spam check."),
        problem_report.KIND_RATE_LIMITED: translate(
            "ProblemReportDialog", "Too many reports were sent from your connection. Try again later."),
        problem_report.KIND_REJECTED: translate(
            "ProblemReportDialog", "The report server rejected the report. Check the text and try again."),
    }
    return messages.get(kind, translate("ProblemReportDialog", "The report server failed. Try again later."))


class ProblemReportDialog(QDialog):
    def __init__(self, parent: QWidget | None = None, job_context: dict[str, Any] | None = None) -> None:
        """`job_context`: the step that failed or stalled (`problem_report.build_job_context`), added to the diagnostics
        the person sees before sending."""
        super().__init__(parent)
        self.setObjectName("ProblemReportDialog")
        self.job_context = job_context
        bind_call(self, lambda: self.setWindowTitle(translated(SHORTCUTS_BY_ID["report_problem"].label)))
        self.setMinimumWidth(560)
        self._diagnostics: dict[str, Any] | None = None
        self._task = LatestTask("Send problem report", self)
        self._task.finished.connect(self._on_sent)
        self._task.failed.connect(self._on_unexpected_failure)

        self.description_label = QLabel()
        bind_text(self.description_label,
                  lambda: self.tr("What went wrong? (required, at least %1 characters)").replace(
            "%1", str(problem_report.DESCRIPTION_MIN_LENGTH)))
        self.description_edit = QPlainTextEdit()
        self.description_edit.setObjectName("ReportDescription")
        self.description_edit.setFixedHeight(DESCRIPTION_HEIGHT)
        self.email_label = QLabel()
        bind_text(self.email_label, lambda: self.tr("Your email, if you want a reply (optional)"))
        self.email_edit = QLineEdit()
        self.email_edit.setObjectName("ReportEmail")

        self.attach_check = QCheckBox()
        self.attach_check.setObjectName("ReportAttachDiagnostics")
        self.attach_check.setChecked(True)
        bind_text(self.attach_check, lambda: self.tr("Attach technical information"))
        self.show_diagnostics_button = QPushButton()
        self.show_diagnostics_button.setObjectName("ReportShowDiagnostics")
        self.show_diagnostics_button.setProperty("variant", "ghost")
        self.show_diagnostics_button.setCheckable(True)
        bind_text(self.show_diagnostics_button, lambda: self.tr("See what is sent"))
        self.show_diagnostics_button.toggled.connect(self._toggle_diagnostics)
        self.diagnostics_view = QPlainTextEdit()
        self.diagnostics_view.setObjectName("ReportDiagnostics")
        self.diagnostics_view.setReadOnly(True)
        self.diagnostics_view.setFixedHeight(DIAGNOSTICS_HEIGHT)
        self.diagnostics_view.setVisible(False)

        self.privacy_label = QLabel()
        self.privacy_label.setObjectName("Caption")
        self.privacy_label.setWordWrap(True)
        bind_text(self.privacy_label, lambda: self.tr(
            "The report goes to the Zapada Studio server (%1) and is read by the author. It includes your text, your "
            "email if you give one and, if checked, the technical information shown by \"See what is sent\". Your "
            "works, files and folder names are never sent.").replace("%1", project.reports_url()))

        self.status_label = QLabel()
        self.status_label.setObjectName("ReportStatus")
        self.status_label.setWordWrap(True)
        self.status_label.setVisible(False)

        self.issue_button = QPushButton()
        self.issue_button.setObjectName("ReportOpenIssue")
        bind_text(self.issue_button, lambda: self.tr("Open an issue on GitHub"))
        self.issue_button.clicked.connect(self._open_issue)
        self.mail_button = QPushButton()
        self.mail_button.setObjectName("ReportWriteEmail")
        bind_text(self.mail_button, lambda: self.tr("Write to %1").replace("%1", project.CONTACT_EMAIL))
        self.mail_button.clicked.connect(self._open_mail)
        self.fallback_widget = QWidget()
        fallback_layout = QHBoxLayout(self.fallback_widget)
        fallback_layout.setContentsMargins(0, 0, 0, 0)
        fallback_layout.addWidget(self.issue_button)
        fallback_layout.addWidget(self.mail_button)
        fallback_layout.addStretch(1)
        self.fallback_widget.setVisible(False)

        self.send_button = QPushButton()
        self.send_button.setObjectName("ReportSend")
        self.send_button.setProperty("variant", "primary")
        bind_text(self.send_button, lambda: self.tr("Send"))
        self.send_button.clicked.connect(self._send)
        self.close_button = QPushButton()
        self.close_button.setObjectName("ReportClose")
        self._is_sent = False
        bind_call(self, self._retranslate_close_button)
        self.close_button.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)
        buttons.addWidget(self.send_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_2)
        for widget in (self.description_label, self.description_edit, self.email_label, self.email_edit,
                       self.attach_check, self.show_diagnostics_button, self.diagnostics_view, self.privacy_label,
                       self.status_label, self.fallback_widget):
            layout.addWidget(widget)
        layout.addLayout(buttons)

    def _retranslate_close_button(self) -> None:
        self.close_button.setText(self.tr("Close") if self._is_sent else self.tr("Cancel"))

    def diagnostics(self) -> dict[str, Any]:
        """What would be sent: built once and reused, so what is shown is exactly what goes out."""
        if self._diagnostics is None:
            self._diagnostics = problem_report.collect_diagnostics()
            if self.job_context is not None:
                self._diagnostics = {**self._diagnostics, "job": self.job_context}
        return self._diagnostics

    def _toggle_diagnostics(self, is_shown: bool) -> None:
        if is_shown:
            self.diagnostics_view.setPlainText(json.dumps(self.diagnostics(), indent=2, ensure_ascii=False))
        self.diagnostics_view.setVisible(is_shown)

    def _show_status(self, text: str, is_error: bool) -> None:
        color = theme.DANGER if is_error else theme.SUCCESS
        self.status_label.setStyleSheet(f"color: {color.name()};")
        self.status_label.setText(text)
        self.status_label.setVisible(True)

    def validation_error(self) -> str:
        """The first problem in the fields, already translated; empty if it can be sent."""
        if not problem_report.is_description_valid(self.description_edit.toPlainText()):
            return self.tr("Describe the problem in at least %1 characters (at most %2).").replace(
                "%1", str(problem_report.DESCRIPTION_MIN_LENGTH)).replace(
                "%2", str(problem_report.DESCRIPTION_MAX_LENGTH))
        email = self.email_edit.text().strip()
        if email and not problem_report.is_valid_email(email):
            return self.tr("The email does not look valid. Fix it or leave it empty.")
        return ""

    def _send(self) -> None:
        error = self.validation_error()
        if error:
            self._show_status(error, is_error=True)
            return
        self.fallback_widget.setVisible(False)
        self.send_button.setEnabled(False)
        self._show_status(self.tr("Sending..."), is_error=False)
        diagnostics = self.diagnostics() if self.attach_check.isChecked() else None
        self._task.start(run_send, self.description_edit.toPlainText(), self.email_edit.text().strip(), diagnostics)

    def _on_sent(self, result: SendResult) -> None:
        if result.report_id:
            self._show_status(self.tr("Report sent. Your report number is %1. Thank you!").replace(
                "%1", result.report_id), is_error=False)
            self.description_edit.setReadOnly(True)
            self.email_edit.setReadOnly(True)
            self._is_sent = True
            self._retranslate_close_button()
            return
        logger.warning("The problem report was not sent (%s): %s", result.error_kind, result.error_detail)
        self._show_failure(error_message(result.error_kind))

    def _on_unexpected_failure(self, _message: str) -> None:
        self._show_failure(error_message(""))

    def _show_failure(self, message: str) -> None:
        self.send_button.setEnabled(True)
        self._show_status(message, is_error=True)
        self.fallback_widget.setVisible(True)

    def _open_issue(self) -> None:
        diagnostics = self.diagnostics() if self.attach_check.isChecked() else None
        QDesktopServices.openUrl(QUrl(problem_report.build_issue_url(self.description_edit.toPlainText(), diagnostics)))

    def _open_mail(self) -> None:
        QDesktopServices.openUrl(QUrl(problem_report.build_mailto_url(self.description_edit.toPlainText())))
