"""Jobs indicator of the top bar: the short name of the running job, its percentage and a thin bar, with "+N" if more
are queued. It only shows while something is queued or running; a job that fails stays red with the reason until it
is closed or the jobs panel is opened. A click opens the panel.

It has no timer: the window updates it with the queue signals (each progress event that arrives), and the bar
repaints only when the whole percentage changes.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QFontMetrics, QPainter
from PySide6.QtWidgets import QHBoxLayout, QToolButton, QWidget

from zapada.app.tasks.error_messages import error_message
from zapada.app.tasks.jobs import Job, last_log_line
from zapada.app.tasks.step_groups import job_drums_kind
from zapada.app.tasks.step_labels import active_job_name
from zapada.app.ui import theme
from zapada.app.ui.controls import IconButton, set_property
from zapada.app.ui.display_format import format_percent, percent_of
from zapada.app.ui.live_text import on_language_change, translate

MAX_BUTTON_WIDTH = 300
BAR_HEIGHT = 2
BAR_INSET = 10
TONE_ACTIVE = "active"
TONE_FAILED = "failed"


class ProgressChip(QToolButton):
    """Chip with a thin progress bar on its bottom edge; the bar is painted by hand so it does not add a widget."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("JobIndicator")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMaximumWidth(MAX_BUTTON_WIDTH)
        self.setProperty("tone", TONE_ACTIVE)
        self.bar_percent: int | None = None

    def set_tone(self, tone: str) -> None:
        set_property(self, "tone", tone)

    def set_bar_percent(self, percent: int | None) -> None:
        if percent == self.bar_percent:
            return
        self.bar_percent = percent
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.bar_percent is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        width = self.width() - 2 * BAR_INSET
        top = self.height() - BAR_HEIGHT - 3
        painter.setBrush(theme.with_alpha(theme.ACCENT, 50))
        painter.drawRoundedRect(QRectF(BAR_INSET, top, width, BAR_HEIGHT), BAR_HEIGHT / 2, BAR_HEIGHT / 2)
        painter.setBrush(theme.ACCENT)
        painter.drawRoundedRect(QRectF(BAR_INSET, top, width * self.bar_percent / 100, BAR_HEIGHT),
                                BAR_HEIGHT / 2, BAR_HEIGHT / 2)
        painter.end()


class JobIndicator(QWidget):
    """The chip and, only with a failure, the button that closes it. Hidden while there is nothing to show."""

    open_requested = Signal()
    dismissed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("JobIndicatorRow")
        self.chip = ProgressChip()
        self.close_button = IconButton("ph.x", lambda: translate("JobIndicator", "Dismiss"), size=22)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_1)
        layout.addWidget(self.chip)
        layout.addWidget(self.close_button)
        self.chip.clicked.connect(self.open_requested)
        self.close_button.clicked.connect(self.dismissed)
        self.hide()
        self._state: tuple | None = None
        self._last: tuple[str, Job, float | None, int] | None = None
        on_language_change(self, self._retranslate)

    def show_active(self, job: Job, fraction: float | None, waiting_count: int) -> None:
        """The running job (or, with none running, the first queued) with its overall progress; `waiting_count` is the
        other active ones."""
        self._last = (TONE_ACTIVE, job, fraction, waiting_count)
        percent = None if fraction is None else percent_of(fraction)
        state = (TONE_ACTIVE, job.id, percent, waiting_count)
        if state == self._state:
            return
        self._state = state
        name = active_job_name(job.stage, job.arguments, job.label, job_drums_kind(job))
        suffix = "".join((f" {format_percent(fraction)}" if fraction is not None else "",
                          f" +{waiting_count}" if waiting_count else ""))
        tooltip = translate("JobIndicator", "{name}{suffix}: click to show the jobs").format(name=name, suffix=suffix)
        self._apply(TONE_ACTIVE, name, suffix, percent, tooltip, is_closable=False)

    def show_failure(self, job: Job) -> None:
        self._last = (TONE_FAILED, job, None, 0)
        state = (TONE_FAILED, job.id)
        if state == self._state:
            return
        self._state = state
        name = active_job_name(job.stage, job.arguments, job.label, job_drums_kind(job))
        reason = " ".join(failure_reason(job).split())
        text = translate("JobIndicator", "{name} failed").format(name=name)
        message = f"{text}: {reason}" if reason else text
        self._apply(TONE_FAILED, message, "", None, message, is_closable=True)

    def clear(self) -> None:
        if self._state is None:
            return
        self._state = None
        self._last = None
        self.hide()

    def _retranslate(self) -> None:
        if self._last is None:
            return
        tone, job, fraction, waiting_count = self._last
        self._state = None
        if tone == TONE_FAILED:
            self.show_failure(job)
        else:
            self.show_active(job, fraction, waiting_count)

    def _apply(self, tone: str, name: str, suffix: str, percent: int | None, tooltip: str, is_closable: bool) -> None:
        chip = self.chip
        chip.set_tone(tone)
        chip.set_bar_percent(percent)
        metrics = QFontMetrics(chip.font())
        available = MAX_BUTTON_WIDTH - 2 * theme.SPACE_3 - metrics.horizontalAdvance(suffix)
        chip.setText(metrics.elidedText(name, Qt.TextElideMode.ElideRight, available) + suffix)
        chip.setToolTip(tooltip)
        self.close_button.setVisible(is_closable)
        self.show()


def failure_reason(job: Job) -> str:
    """Why it failed: the translated message of the job's error, or the last thing the program said."""
    if job.error.code:
        return error_message(job.error)
    return job.error.detail or last_log_line(job.log)
