"""Piezas del panel de trabajos: la fila de un paso del plan, la lista de pasos de un trabajo y su log.

Todo se actualiza con `refresh(now)`: los textos solo se reasignan si cambiaron y las barras solo se repintan
si cambia su píxel, para no forzar cuadros de más en la ventana dibujada por GPU.
"""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QSize, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from zapada.app.tasks.error_messages import error_html, exception_text
from zapada.app.tasks.jobs import Job, JobStatus, StepProgress, StepStatus
from zapada.app.tasks.progress_track import ProgressTrack, StatusGlyph
from zapada.app.tasks.step_groups import StepGroup, job_groups
from zapada.app.tasks.step_labels import (
    byte_scale,
    format_bytes,
    format_clock,
    format_device,
    format_progress_detail,
    format_remaining,
    format_subject,
    step_label,
)
from zapada.app.ui import theme
from zapada.app.ui.controls import ElidedLabel, IconButton
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import Text, bind_call, bind_text
from zapada.errors import ErrorInfo

logger = logging.getLogger(__name__)
LOG_MAX_BLOCKS = 5000
LOG_HEIGHT = 180
DURATION_WIDTH = 46


def translate(context: str, text: str) -> str:
    """QCoreApplication.translate abreviado: lupdate extrae las llamadas translate("Contexto", "texto")."""
    return QCoreApplication.translate(context, text)


def set_text(label: QLabel, text: str) -> None:
    if label.text() != text:
        label.setText(text)


def set_property(widget: QWidget, name: str, value) -> None:
    """Cambia una propiedad que usa la hoja de estilo y vuelve a aplicar el estilo solo si cambió."""
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def make_label(object_name: str = "", font: QFont | None = None) -> QLabel:
    label = QLabel()
    if object_name:
        label.setObjectName(object_name)
    if font is not None:
        label.setFont(font)
    return label


def small_button(text: Text, icon_name: str = "", variant: str = "") -> QPushButton:
    button = QPushButton()
    bind_text(button, text)
    button.setProperty("size", "small")
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if variant:
        button.setProperty("variant", variant)
    if icon_name:
        is_primary = variant == "primary"
        button.setIcon(icon(icon_name, theme.ON_ACCENT if is_primary else theme.TEXT_MUTED,
                            theme.ON_ACCENT if is_primary else theme.TEXT))
        button.setIconSize(QSize(14, 14))
    return button


def step_detail(step: StepProgress, now: float) -> str:
    if step.status == StepStatus.RUNNING:
        detail = format_progress_detail(step.done, step.total, step.unit, step.rate, True)
        remaining = format_remaining(step.remaining_at(now))
        return "  ·  ".join(part for part in (detail, format_device(step.device), remaining) if part)
    if step.status == StepStatus.DONE and step.unit == "bytes" and step.total:
        return format_bytes(step.total, byte_scale(step.total))
    if step.status == StepStatus.SKIPPED:
        return translate("Jobs", "Already done")
    if step.status == StepStatus.CANCELLED:
        return translate("Jobs", "Not run")
    return ""


def group_detail(group: StepGroup, now: float) -> str:
    """Detalle de una fila de grupo: lo que separa o lee (su subject), y los bytes de las descargas juntas o el avance
    del paso que corre."""
    subject = format_subject(group.subject)
    return "  ·  ".join(part for part in (subject, group_progress_detail(group, now)) if part)


def group_progress_detail(group: StepGroup, now: float) -> str:
    status = group.status
    if status == StepStatus.RUNNING:
        pooled = group.pooled_bytes()
        current = group.current_step
        if pooled is not None:
            detail = format_progress_detail(pooled.done, pooled.total, "bytes", pooled.rate, True)
        elif current is not None:
            detail = format_progress_detail(current.done, current.total, current.unit, current.rate, True)
        else:
            detail = ""
        device = format_device(next((step.device for step in group.steps if step.device), ""))
        remaining = format_remaining(group.remaining_at(now))
        return "  ·  ".join(part for part in (detail, device, remaining) if part)
    if status == StepStatus.SKIPPED:
        return translate("Jobs", "Already done")
    if status == StepStatus.CANCELLED:
        return translate("Jobs", "Not run")
    return ""


class StepRow(QFrame):
    """Un paso: glifo de estado, etiqueta, detalle del avance y su duración; el que corre lleva su barra fina y
    el que falló, su error debajo."""

    def __init__(self, step_id: str, parent: QWidget | None = None, label: str = "") -> None:
        super().__init__(parent)
        self.setObjectName("StepRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.step_id = step_id
        self.glyph = StatusGlyph(14)
        self.label = ElidedLabel()
        self.label.setText(label or step_label(step_id))
        self.label.setObjectName("StepLabel")
        self.detail = make_label("StepDetail", theme.tabular_font(theme.FONT_SIZE_CAPTION, QFont.Weight.Normal))
        self.detail.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.duration = make_label("StepDuration", theme.tabular_font(theme.FONT_SIZE_CAPTION, QFont.Weight.Normal))
        self.duration.setFixedWidth(DURATION_WIDTH)
        self.duration.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.track = ProgressTrack(3)
        self.error = make_label("StepError")
        self.error.setTextFormat(Qt.TextFormat.RichText)
        self.error.setWordWrap(True)
        self.error.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(theme.SPACE_2)
        top.addWidget(self.glyph)
        top.addWidget(self.label, 1)
        top.addWidget(self.detail)
        top.addWidget(self.duration)
        indent = 14 + theme.SPACE_2
        below = QVBoxLayout()
        below.setContentsMargins(indent, 0, DURATION_WIDTH + theme.SPACE_2, 0)
        below.setSpacing(theme.SPACE_1)
        below.addWidget(self.track)
        below.addWidget(self.error)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_2, 5, theme.SPACE_2, 5)
        layout.setSpacing(theme.SPACE_1)
        layout.addLayout(top)
        layout.addLayout(below)
        self.track.hide()
        self.error.hide()
        self._status: StepStatus | None = None

    def refresh(self, step: StepProgress, now: float) -> None:
        self._apply(step.status, step.fraction, step_label(self.step_id), step_detail(step, now),
                    step.duration(now), step.error)

    def refresh_group(self, group: StepGroup, now: float) -> None:
        self._apply(group.status, group.fraction, group.label, group_detail(group, now),
                    group.duration(now), group.error)

    def _apply(self, status: StepStatus, fraction: float | None, label: str, detail: str, duration: float | None,
               error: ErrorInfo) -> None:
        self.glyph.set_state(status, fraction if status == StepStatus.RUNNING else None)
        if status != self._status:
            self._status = status
            set_property(self, "state", status.value)
            set_property(self.label, "state", status.value)
            self.track.setVisible(status == StepStatus.RUNNING)
        self.error.setVisible(status == StepStatus.FAILED and bool(error))
        if status == StepStatus.RUNNING:
            self.track.set_state(fraction)
        set_text(self.label, label)
        self.label.update()
        set_text(self.detail, detail)
        is_finished = status in (StepStatus.DONE, StepStatus.FAILED)
        set_text(self.duration, format_clock(duration) if duration is not None and
                 (is_finished or status == StepStatus.RUNNING) else "")
        set_text(self.error, error_html(error))


class GroupRow(QFrame):
    """Una fila de grupo de pasos: glifo, nombre, detalle, duración, barra y error; si el grupo tiene más de un paso
    visible se despliega en ellos (StepRow). Un paso que falla muestra su error también en la fila del grupo."""

    def __init__(self, group: StepGroup, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("GroupRow")
        self.group_id = group.id
        self.step_ids = [step.id for step in group.visible_steps]
        self.header = StepRow(group.id, self, label=group.label)
        self.header.setObjectName("StepRow")
        self.expand_button = IconButton("ph.caret-down", size=22)
        self.expand_button.clicked.connect(self.toggle_expanded)
        self.expand_button.setVisible(len(self.step_ids) > 1)
        self.steps = QWidget()
        steps_layout = QVBoxLayout(self.steps)
        steps_layout.setContentsMargins(theme.SPACE_4, 0, 22, 0)
        steps_layout.setSpacing(1)
        self.step_rows = [StepRow(step_id, self.steps) for step_id in self.step_ids]
        for row in self.step_rows:
            steps_layout.addWidget(row)
        self.steps.hide()
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(0)
        top.addWidget(self.header, 1)
        top.addWidget(self.expand_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(top)
        layout.addWidget(self.steps)

    @property
    def is_expanded(self) -> bool:
        return self.steps.isVisible() or not self.steps.isHidden()

    def toggle_expanded(self) -> None:
        is_open = self.steps.isHidden()
        self.steps.setVisible(is_open)
        self.expand_button.setIcon(icon("ph.caret-up" if is_open else "ph.caret-down"))

    def refresh(self, group: StepGroup, now: float) -> None:
        self.header.refresh_group(group, now)
        for row, step in zip(self.step_rows, group.visible_steps, strict=False):
            row.refresh(step, now)


class StepList(QWidget):
    """Las filas de grupo del plan de un trabajo, en orden; se rearma solo si el plan cambia."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(1)
        self.rows: list[GroupRow] = []
        self.placeholder = make_label("Caption")
        self._layout.addWidget(self.placeholder)

    def refresh(self, job: Job, now: float) -> None:
        groups = [group for group in job_groups(job) if group.visible_steps]
        layout = [(group.id, [step.id for step in group.visible_steps]) for group in groups]
        if layout != [(row.group_id, row.step_ids) for row in self.rows]:
            for row in self.rows:
                row.deleteLater()
            self.rows = [GroupRow(group, self) for group in groups]
            for row in self.rows:
                self._layout.addWidget(row)
        self.placeholder.setVisible(not self.rows)
        set_text(self.placeholder, translate("Jobs", "Waiting to start") if job.status == JobStatus.QUEUED else
                 translate("Jobs", "Waiting for the step plan..."))
        current = next((group for group in reversed(groups) if group.status == StepStatus.RUNNING), None)
        for row, group in zip(self.rows, groups, strict=False):
            row.refresh(group, now)
            set_property(row, "current", group is current)


class LogView(QWidget):
    """El log crudo del último trabajo del paso, plegado (el QPlainTextEdit se crea recién al abrirlo), y el botón
    para guardarlo en un archivo."""

    def __init__(self, job: Job, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.job = job
        self.toggle = small_button("", "ph.terminal-window", "ghost")
        self.toggle.setCheckable(True)
        bind_call(self, self._apply_toggle_text)
        self.toggle.toggled.connect(self.set_open)
        self.download_button = small_button(lambda: translate("Jobs", "Download log"), "ph.download-simple", "ghost")
        self.download_button.clicked.connect(self.download)
        self.editor: QPlainTextEdit | None = None
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(theme.SPACE_1)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.toggle)
        row.addWidget(self.download_button)
        row.addStretch(1)
        self._layout.addLayout(row)

    @property
    def is_open(self) -> bool:
        return self.editor is not None and self.editor.isVisible()

    def set_job(self, job: Job) -> None:
        """Pasa a mostrar el log de otro trabajo (el paso corrió de nuevo)."""
        if job is self.job:
            return
        self.job = job
        if self.editor is not None:
            self.editor.setPlainText(job.log)
            self._scroll_to_end()

    def set_open(self, is_open: bool) -> None:
        if self.toggle.isChecked() != is_open:
            self.toggle.setChecked(is_open)
            return
        self._apply_toggle_text()
        if is_open and self.editor is None:
            self.editor = QPlainTextEdit()
            self.editor.setObjectName("JobLog")
            self.editor.setReadOnly(True)
            self.editor.setMaximumBlockCount(LOG_MAX_BLOCKS)
            self.editor.setFixedHeight(LOG_HEIGHT)
            self.editor.setFont(theme.tabular_font(theme.FONT_SIZE_CAPTION, QFont.Weight.Normal))
            bind_call(self.editor, self._apply_placeholder)
            self.editor.setPlainText(self.job.log)
            self._layout.addWidget(self.editor)
            self._scroll_to_end()
        if self.editor is not None:
            self.editor.setVisible(is_open)

    def download(self) -> Path | None:
        """Pide dónde guardar el log completo y lo escribe; devuelve el archivo, o None si se canceló o falló."""
        name = f"{self.job.stage}-{self.job.id}.log"
        chosen, _filter = QFileDialog.getSaveFileName(self, translate("Jobs", "Download log"),
                                                      str(Path.home() / name), "Log (*.log *.txt)")
        if not chosen:
            return None
        target = Path(chosen)
        try:
            target.write_text(self.job.log, encoding="utf-8")
        except OSError as error:
            logger.error("No se pudo guardar el log en %s: %s", target, error)
            QMessageBox.warning(self, translate("Jobs", "Download log"),
                                translate("Jobs", "Could not save the log:\n{error}").format(error=exception_text(error)))
            return None
        return target

    def _apply_toggle_text(self) -> None:
        self.toggle.setText(translate("Jobs", "Hide log") if self.toggle.isChecked() else translate("Jobs", "Show log"))

    def _apply_placeholder(self) -> None:
        if self.editor is not None:
            self.editor.setPlaceholderText(translate("Jobs", "The program has not written anything yet"))

    def append(self, text: str) -> None:
        if self.editor is None:
            return
        self.editor.appendPlainText(text.rstrip("\n"))
        self._scroll_to_end()

    def _scroll_to_end(self) -> None:
        if self.editor is not None:
            bar = self.editor.verticalScrollBar()
            bar.setValue(bar.maximum())
