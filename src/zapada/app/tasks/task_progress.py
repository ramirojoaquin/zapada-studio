"""Diálogo de progreso de una acción (importar una obra, generar la partitura, rehacer un paso...): todos sus pasos
con su estado y su barra. Es el mismo para todas; su título dice lo que el usuario pidió.

No bloquea la ventana principal. Las filas salen del TaskSession (que sigue los eventos de plan de cada
trabajo), así que una fuente con otros pasos se ve sin tocar este archivo. Cerrarlo no frena nada: los
trabajos siguen en la cola y se puede reabrir desde la tarjeta de la biblioteca o desde el panel de trabajos.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QCoreApplication, QTimer, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from zapada.app.ui import theme
from zapada.app.ui.controls import ElidedLabel
from zapada.app.tasks.error_messages import error_html
from zapada.app.library.import_session import ImportSession
from zapada.app.tasks.job_widgets import make_label, set_property, set_text, small_button, group_detail
from zapada.app.tasks.jobs import StepStatus
from zapada.app.ui.live_text import bind_text, on_language_change
from zapada.app.library.mode_decision_panel import ModeDecisionPanel
from zapada.app.tasks.progress_track import ProgressTrack, StatusGlyph
from zapada.app.tasks.step_labels import format_clock, format_remaining
from zapada.app.tasks.task_session import TaskRow, TaskSession

REFRESH_MILLISECONDS = 1000
DEFAULT_WIDTH = 560
MINIMUM_WIDTH = 380
DEFAULT_HEIGHT = 520
GLYPH_SIZE = 16

TRACK_TONES = {
    StepStatus.PENDING: (0.0, "muted"),
    StepStatus.DONE: (1.0, "success"),
    StepStatus.SKIPPED: (1.0, "muted"),
    StepStatus.FAILED: (1.0, "danger"),
    StepStatus.CANCELLED: (0.0, "muted"),
}


def translate(context: str, text: str) -> str:
    """QCoreApplication.translate abreviado: lupdate extrae las llamadas translate("Contexto", "texto")."""
    return QCoreApplication.translate(context, text)


def badge_text(row: TaskRow) -> str:
    """OK al terminar, el porcentaje si el paso sabe su total, y un texto corto en los otros estados."""
    if row.status == StepStatus.RUNNING:
        fraction = row.group.fraction if row.group is not None else None
        return translate("TaskProgress", "Running") if fraction is None else f"{round(fraction * 100)}%"
    return {
        StepStatus.PENDING: translate("TaskProgress", "Pending"),
        StepStatus.DONE: translate("TaskProgress", "OK"),
        StepStatus.SKIPPED: translate("TaskProgress", "Skipped"),
        StepStatus.FAILED: translate("TaskProgress", "Failed"),
        StepStatus.CANCELLED: translate("TaskProgress", "Not run"),
    }[row.status]


class TaskStepRow(QFrame):
    """Un paso: glifo, nombre, estado (insignia) y botón de reintento; debajo su barra, su detalle y su error."""

    retry_requested = Signal(object)

    def __init__(self, row: TaskRow, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TaskRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.row = row
        self.glyph = StatusGlyph(GLYPH_SIZE)
        self.label = ElidedLabel(row.label)
        self.label.setObjectName("TaskLabel")
        self.badge = QLabel()
        self.badge.setObjectName("TaskBadge")
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.retry_button = small_button(lambda: self.tr("Retry"), "ph.arrow-clockwise")
        self.retry_button.clicked.connect(lambda: self.retry_requested.emit(self.row.job))
        self.track = ProgressTrack(4)
        self.detail = ElidedLabel()
        self.detail.setObjectName("TaskDetail")
        self.detail.setFont(theme.tabular_font(theme.FONT_SIZE_CAPTION, QFont.Weight.Normal))
        self.error = make_label("StepError")
        self.error.setWordWrap(True)
        self.error.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(theme.SPACE_2)
        top.addWidget(self.glyph)
        top.addWidget(self.label, 1)
        top.addWidget(self.badge)
        top.addWidget(self.retry_button)
        below = QVBoxLayout()
        below.setContentsMargins(GLYPH_SIZE + theme.SPACE_2, 0, 0, 0)
        below.setSpacing(theme.SPACE_1)
        below.addWidget(self.track)
        below.addWidget(self.detail)
        below.addWidget(self.error)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_2, theme.SPACE_3, theme.SPACE_2)
        layout.setSpacing(theme.SPACE_1)
        layout.addLayout(top)
        layout.addLayout(below)
        self.error.hide()
        self.retry_button.hide()
        self.detail.hide()

    def refresh(self, row: TaskRow, now: float) -> None:
        self.row = row
        status = row.status
        is_running = status == StepStatus.RUNNING
        fraction = row.group.fraction if row.group is not None else None
        self.glyph.set_state(status, fraction if is_running else None)
        for widget in (self, self.label, self.badge):
            set_property(widget, "state", status.value)
        set_text(self.badge, badge_text(row))
        if is_running:
            self.track.set_state(fraction)
        else:
            self.track.set_state(*TRACK_TONES[status])
        detail = group_detail(row.group, now) if row.group is not None and is_running else ""
        set_text(self.detail, detail)
        self.detail.setVisible(bool(detail))
        set_text(self.error, error_html(row.error) if status == StepStatus.FAILED else "")
        self.error.setVisible(status == StepStatus.FAILED and bool(row.error))
        self.retry_button.setVisible(status == StepStatus.FAILED)


class TaskProgressDialog(QDialog):
    """El botón final depende de la acción (abrir la obra, ver la partitura, guardar la exportación o cerrar): hace
    lo que la sesión ofrece (`TaskSession.finish`) y cierra el diálogo."""

    def __init__(self, session: TaskSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self.setObjectName("TaskDialog")
        self.setModal(False)
        self.setMinimumWidth(MINIMUM_WIDTH)
        self.resize(DEFAULT_WIDTH, DEFAULT_HEIGHT)
        self.title_label = ElidedLabel()
        self.title_label.setObjectName("TaskTitle")
        self.summary = ElidedLabel()
        self.summary.setObjectName("Caption")
        self.overall = ProgressTrack(6)
        self.rows_host = QWidget()
        self.rows_host.setObjectName("TaskRows")
        self.rows_layout = QVBoxLayout(self.rows_host)
        self.rows_layout.setContentsMargins(0, 0, theme.SPACE_1, 0)
        self.rows_layout.setSpacing(2)
        self.rows_layout.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("TaskScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.rows_host)
        self.status_label = make_label("TaskStatus")
        self.status_label.setWordWrap(True)
        self.background_button = QPushButton()
        bind_text(self.background_button, lambda: self.tr("Run in background"))
        self.close_button = QPushButton()
        bind_text(self.close_button, lambda: self.tr("Close"))
        self.retry_button = QPushButton()
        bind_text(self.retry_button, lambda: self.tr("Retry"))
        self.final_button = QPushButton()
        bind_text(self.final_button, lambda: session.final_text)
        self.background_button.clicked.connect(self.close)
        self.close_button.clicked.connect(self.close)
        self.retry_button.clicked.connect(self.retry_failed)
        self.final_button.clicked.connect(self.finish_task)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(theme.SPACE_2)
        buttons.addStretch(1)
        for button in (self.background_button, self.close_button, self.retry_button, self.final_button):
            buttons.addWidget(button)
        header = QVBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(theme.SPACE_1)
        header.addWidget(self.title_label)
        header.addWidget(self.summary)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_3)
        layout.addLayout(header)
        layout.addWidget(self.overall)
        # La importación espera la decisión del modo (IMP-04): el diálogo se trae al frente y abre el cuadro.
        self.mode_panel: ModeDecisionPanel | None = None
        if isinstance(session, ImportSession):
            self.mode_panel = ModeDecisionPanel(session)
            layout.addWidget(self.mode_panel)
            session.mode_question_raised.connect(self._ask_mode)
        layout.addWidget(self.scroll, 1)
        layout.addWidget(self.status_label)
        layout.addLayout(buttons)
        self.row_keys: list[str] = []
        self.step_rows: list[TaskStepRow] = []
        self._widgets: list[QWidget] = []
        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_MILLISECONDS)
        self._timer.timeout.connect(self.refresh)
        session.changed.connect(self.refresh)
        on_language_change(self, self._retranslate)
        self.refresh()

    def _retranslate(self) -> None:
        """Al cambiar el idioma se rearman las filas (nombres de pasos y botones de reintento) con los textos nuevos."""
        self.row_keys = []
        self.refresh()

    def _ask_mode(self) -> None:
        """La detección terminó: el diálogo (aunque estuviera cerrado, con la importación en segundo plano) se trae al
        frente y abre el cuadro con la decisión del modo; si estaba cerrado lo abre `showEvent`."""
        was_visible = self.isVisible()
        self.show()
        self.raise_()
        self.activateWindow()
        if was_visible:
            self._open_pending_decision()

    def _open_pending_decision(self) -> None:
        if self.mode_panel is not None and self.mode_panel.isVisible():
            self.mode_panel.ask()

    def retry_failed(self) -> None:
        failed = self.session.failed_row()
        if failed is not None:
            self.session.retry(failed.job)

    def finish_task(self) -> None:
        self.session.finish()
        self.close()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh()
        if self.mode_panel is not None:
            QTimer.singleShot(0, self._open_pending_decision)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._timer.stop()

    def refresh(self) -> None:
        """Rearma las filas solo si cambió la lista de pasos; el resto solo reasigna lo que cambió."""
        session = self.session
        now = time.monotonic()
        rows = session.rows()
        keys = [row.key for row in rows]
        if keys != self.row_keys:
            self._rebuild(rows)
            self.row_keys = keys
        for widget, row in zip(self.step_rows, rows, strict=False):
            widget.refresh(row, now)
        self._refresh_header(now)
        self._refresh_footer()
        should_tick = self.isVisible() and session.is_active
        if should_tick and not self._timer.isActive():
            self._timer.start()
        elif not should_tick and self._timer.isActive():
            self._timer.stop()

    def _rebuild(self, rows: list[TaskRow]) -> None:
        for widget in self._widgets:
            self.rows_layout.removeWidget(widget)
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        self._widgets, self.step_rows = [], []
        for position, row in enumerate(rows):
            widget = TaskStepRow(row)
            widget.retry_requested.connect(self.session.retry)
            self.step_rows.append(widget)
            self._widgets.append(widget)
            self.rows_layout.insertWidget(position, widget)

    def _refresh_header(self, now: float) -> None:
        session = self.session
        set_text(self.title_label, session.heading_text)
        finished, total = session.counts()
        parts = [session.title, self.tr("{done} of {total} steps").format(done=finished, total=total)]
        elapsed = session.elapsed(now)
        if elapsed is not None:
            parts.append(format_clock(elapsed))
        remaining = format_remaining(session.remaining(now))
        if remaining:
            parts.append(remaining)
        set_text(self.summary, "  ·  ".join(parts))
        self.setWindowTitle(session.heading_text)
        if session.has_failure:
            self.overall.set_state(session.overall_fraction(), "danger")
        elif session.is_active:
            self.overall.set_state(session.overall_fraction())
        elif session.is_blocked:
            self.overall.set_state(session.overall_fraction(), "muted")
        else:
            self.overall.set_state(1.0, "success")

    def _refresh_footer(self) -> None:
        session = self.session
        is_active, has_failure = session.is_active, session.has_failure
        if has_failure:
            text, tone = self.tr("Something failed. Retry the step or close this window."), "danger"
            if session.has_final_action and session.can_finish:
                text = self.tr("Something failed. Retry the step or open the work as it is.")
        elif is_active:
            text, tone = self.tr("Working. You can keep using the app: the jobs run in the background."), ""
        elif session.is_blocked:
            text, tone = self.tr("The task was cancelled."), ""
        else:
            text, tone = self.tr("Ready."), "success"
        set_text(self.status_label, text)
        set_property(self.status_label, "tone", tone)
        has_final = session.has_final_action
        is_final = not is_active and not has_failure and session.can_finish
        self.background_button.setVisible(is_active)
        self.close_button.setVisible(not is_active)
        self.retry_button.setVisible(has_failure)
        self.final_button.setVisible(has_final and (session.can_finish or not has_failure))
        self.final_button.setEnabled(session.can_finish)
        self.final_button.setProperty("variant", "primary" if is_final and has_final else "")
        self.retry_button.setProperty("variant", "primary" if has_failure else "")
        self.close_button.setProperty("variant", "primary" if is_final and not has_final else "")
        for button in (self.final_button, self.retry_button, self.close_button):
            button.style().unpolish(button)
            button.style().polish(button)
        self.final_button.setDefault(is_final and has_final)
        self.retry_button.setDefault(has_failure)
        self.close_button.setDefault(is_final and not has_final)

    def closeEvent(self, event) -> None:
        self._timer.stop()
        super().closeEvent(event)
