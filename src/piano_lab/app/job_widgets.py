"""Piezas del panel de trabajos: la fila de un paso, la lista de pasos de un trabajo y la sección de un trabajo
(encabezado con estado, barra general, tiempos y, al desplegarla, sus pasos, el error y el log).

Todo se actualiza con `refresh(now)`: los textos solo se reasignan si cambiaron y las barras solo se repintan
si cambia su píxel, para no forzar cuadros de más en la ventana dibujada por GPU.
"""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, QSize, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from piano_lab.app import theme
from piano_lab.app.controls import ElidedLabel, IconButton
from piano_lab.app.error_messages import error_html
from piano_lab.app.icons import icon
from piano_lab.app.live_text import Text, bind_call, bind_text, on_language_change
from piano_lab.app.jobs import Job, JobGroup, JobStatus, StepProgress, StepStatus
from piano_lab.app.step_groups import StepGroup, job_groups
from piano_lab.errors import NO_ERROR, ErrorInfo
from piano_lab.app.progress_track import ProgressTrack, StatusGlyph
from piano_lab.app.step_labels import (
    byte_scale, format_bytes, format_clock, format_device, format_progress_detail, format_remaining, group_label,
    group_title, job_title, step_label,
)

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


class ColumnHeader(QWidget):
    """Encabezado de una columna del panel de trabajos: a la izquierda el título (rótulo y texto) y a la derecha sus
    acciones, pegadas al borde de la columna. Si el título no entra entero junto a las acciones, estas pasan a una
    segunda fila, también contra el borde derecho; así nada se pisa ni con la columna angosta."""

    def __init__(self, eyebrow: Text, detail: QLabel, actions: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.caption = make_label("SectionTitle")
        bind_text(self.caption, eyebrow)
        self.detail = detail
        self.actions = actions
        self.lead = QWidget()
        lead_layout = QHBoxLayout(self.lead)
        lead_layout.setContentsMargins(0, 0, 0, 0)
        lead_layout.setSpacing(theme.SPACE_2)
        lead_layout.addWidget(self.caption)
        lead_layout.addWidget(detail, 1)
        self.is_wrapped = False
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(theme.SPACE_3)
        self._grid.setVerticalSpacing(theme.SPACE_2)
        self._grid.setColumnStretch(0, 1)
        self._place(False)
        on_language_change(self, self.refresh_layout)

    def refresh_layout(self) -> None:
        """Decide la disposición según el ancho; también tras cambiar el texto del título."""
        lead_width = (self.caption.sizeHint().width() + theme.SPACE_2
                      + self.detail.fontMetrics().horizontalAdvance(self.detail.text()))
        needs_wrap = lead_width + self._grid.horizontalSpacing() + self.actions.sizeHint().width() > self.width()
        if needs_wrap != self.is_wrapped:
            self._place(needs_wrap)

    def _place(self, is_wrapped: bool) -> None:
        self.is_wrapped = is_wrapped
        self._grid.removeWidget(self.lead)
        self._grid.removeWidget(self.actions)
        if is_wrapped:
            self._grid.addWidget(self.lead, 0, 0, 1, 2)
            self._grid.addWidget(self.actions, 1, 0, 1, 2)
        else:
            self._grid.addWidget(self.lead, 0, 0, Qt.AlignmentFlag.AlignVCenter)
            self._grid.addWidget(self.actions, 0, 1, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
        self.updateGeometry()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.refresh_layout()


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
    """Detalle de una fila de grupo: los bytes de las descargas juntas, o el avance del paso que corre."""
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


def job_times(elapsed: float | None, remaining: float | None, is_running: bool) -> str:
    if elapsed is None:
        return ""
    if not is_running:
        return format_clock(elapsed)
    left = format_remaining(remaining)
    return f"{format_clock(elapsed)}  ·  {left}" if left else format_clock(elapsed)


def job_tone(status: JobStatus) -> str:
    return {JobStatus.DONE: "success", JobStatus.FAILED: "danger", JobStatus.CANCELLED: "muted"}.get(
        status, "active")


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
        self._apply(group.status, group.fraction, group_label(group.id), group_detail(group, now),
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
        self.header = StepRow(group.id, self, label=group_label(group.id))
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
        for row, step in zip(self.step_rows, group.visible_steps):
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
        for row, group in zip(self.rows, groups):
            row.refresh(group, now)
            set_property(row, "current", group is current)


class LogView(QWidget):
    """El log crudo del trabajo, plegado: el QPlainTextEdit se crea recién al abrirlo."""

    def __init__(self, job: Job, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.job = job
        self.toggle = small_button("", "ph.terminal-window", "ghost")
        self.toggle.setCheckable(True)
        bind_call(self, self._apply_toggle_text)
        self.toggle.toggled.connect(self.set_open)
        self.editor: QPlainTextEdit | None = None
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(theme.SPACE_1)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.toggle)
        row.addStretch(1)
        self._layout.addLayout(row)

    @property
    def is_open(self) -> bool:
        return self.editor is not None and self.editor.isVisible()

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


class JobSection(QWidget):
    """Un trabajo: encabezado (estado, título, subtítulo, tiempos, cancelar, desplegar), barra general y, al
    desplegarlo, sus pasos, el error y el log. `is_nested` es la variante compacta dentro de un grupo."""

    cancel_requested = Signal(object)
    import_requested = Signal(object)
    expanded_changed = Signal()

    def __init__(self, job: Job, is_nested: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.job = job
        self.is_nested = is_nested
        self.user_expanded: bool | None = None
        self.glyph = StatusGlyph(16 if is_nested else 20)
        self.title = ElidedLabel()
        self.title.setText(job_title(job.stage, job.label))
        self.title.setObjectName("JobTitleNested" if is_nested else "JobTitle")
        self.subtitle = ElidedLabel()
        self.subtitle.setObjectName("JobSubtitle")
        self.times = make_label("JobTimes", theme.tabular_font(theme.FONT_SIZE_SMALL, QFont.Weight.Normal))
        self.times.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.cancel_button = IconButton("ph.x", lambda: translate("Jobs", "Cancel this job"), size=26)
        self.cancel_button.clicked.connect(lambda: self.cancel_requested.emit(self.job))
        self.import_button = IconButton("ph.arrow-line-down", lambda: translate("Jobs", "Show import progress"),
                                        size=26)
        self.import_button.clicked.connect(lambda: self.import_requested.emit(self.job))
        self.import_button.setVisible(job.stage == "fetch" and not is_nested)
        self._expanded = False
        self.expand_button = IconButton("ph.caret-down", size=26)
        bind_call(self, self._apply_expand_tooltip)
        self.expand_button.clicked.connect(self.toggle_expanded)
        titles = QVBoxLayout()
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(1)
        titles.addWidget(self.title)
        titles.addWidget(self.subtitle)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(theme.SPACE_2)
        header.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignTop if not is_nested else Qt.AlignmentFlag.AlignVCenter)
        header.addLayout(titles, 1)
        header.addWidget(self.times)
        header.addWidget(self.import_button)
        header.addWidget(self.cancel_button)
        header.addWidget(self.expand_button)
        self.track = ProgressTrack(3 if is_nested else 4)
        self.steps = StepList()
        self.error = make_label("JobError")
        self.error.setTextFormat(Qt.TextFormat.RichText)
        self.error.setWordWrap(True)
        self.error.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.log = LogView(job)
        self.body = QWidget()
        body_layout = QVBoxLayout(self.body)
        body_layout.setContentsMargins(0 if is_nested else theme.SPACE_1, theme.SPACE_1, 0, 0)
        body_layout.setSpacing(theme.SPACE_2)
        body_layout.addWidget(self.steps)
        body_layout.addWidget(self.error)
        body_layout.addWidget(self.log)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2 if not is_nested else theme.SPACE_1)
        layout.addLayout(header)
        layout.addWidget(self.track)
        layout.addWidget(self.body)
        self.error.hide()
        self.body.hide()
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)

    @property
    def is_expanded(self) -> bool:
        return self._expanded

    def toggle_expanded(self) -> None:
        self.user_expanded = not self._expanded
        self._apply_expanded(self.user_expanded)

    def reveal(self, open_log: bool = False) -> None:
        self.user_expanded = True
        self._apply_expanded(True)
        if open_log:
            self.log.set_open(True)

    def _apply_expanded(self, is_expanded: bool) -> None:
        if is_expanded == self._expanded:
            return
        self._expanded = is_expanded
        self.body.setVisible(is_expanded)
        self.expand_button.setIcon(icon("ph.caret-up" if is_expanded else "ph.caret-down"))
        self._apply_expand_tooltip()
        self.expanded_changed.emit()

    def _apply_expand_tooltip(self) -> None:
        self.expand_button.setToolTip(
            translate("Jobs", "Hide steps") if self._expanded else translate("Jobs", "Show steps"))

    def refresh(self, now: float, work_prefix: str = "") -> None:
        job = self.job
        fraction = job.overall_fraction()
        is_running = job.status == JobStatus.RUNNING
        self.glyph.set_state(job.status, fraction if is_running else None)
        if job.status == JobStatus.QUEUED:
            self.track.set_state(0.0, "muted")
        elif is_running:
            self.track.set_state(fraction if job.steps else None)
        else:
            self.track.set_state(fraction if fraction is not None else 1.0, job_tone(job.status))
        set_text(self.title, job_title(job.stage, job.label))
        self.title.update()
        subtitle = describe_job_state(job, now)
        set_text(self.subtitle, f"{work_prefix}  ·  {subtitle}" if work_prefix and subtitle else
                 work_prefix or subtitle)
        self.subtitle.update()
        set_text(self.times, job_times(job.elapsed(now), job.remaining(now), is_running))
        self.cancel_button.setVisible(job.is_active)
        error = job.error if job.status in (JobStatus.FAILED, JobStatus.CANCELLED) and (
            job.failed_step is None or job.failed_step.error != job.error) else NO_ERROR
        set_text(self.error, error_html(error))
        self.error.setVisible(bool(error))
        if self.user_expanded is None:
            self._apply_expanded(job.status in (JobStatus.RUNNING, JobStatus.FAILED))
        if self._expanded:
            self.steps.refresh(job, now)

    def append_log(self, text: str) -> None:
        self.log.append(text)


def describe_job_state(job: Job, now: float) -> str:
    """Subtítulo de un trabajo: el paso en curso con su avance, o cómo y cuándo terminó."""
    if job.status == JobStatus.QUEUED:
        return translate("Jobs", "Queued")
    if job.status == JobStatus.RUNNING:
        current = job.current_step
        if current is None:
            return translate("Jobs", "Starting...")
        detail = "  ·  ".join(part for part in (
            format_progress_detail(current.done, current.total, current.unit, current.rate, True),
            format_device(next((step.device for step in job.steps if step.device), ""))) if part)
        return f"{step_label(current.id)}  ·  {detail}" if detail else step_label(current.id)
    finished = job.finished_wall.strftime("%H:%M") if job.finished_wall else ""
    if job.status == JobStatus.DONE:
        return translate("Jobs", "Finished at {time}").format(time=finished)
    if job.status == JobStatus.FAILED:
        failed = job.failed_step
        if failed is not None:
            return translate("Jobs", "Failed at {step} ({time})").format(step=step_label(failed.id), time=finished)
        return translate("Jobs", "Failed ({time})").format(time=finished)
    return translate("Jobs", "Cancelled ({time})").format(time=finished)


class Card(QFrame):
    """Marco de tarjeta del panel; el borde se tiñe según el estado (corriendo, falló)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("JobCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.content = QVBoxLayout(self)
        self.content.setContentsMargins(theme.SPACE_3, theme.SPACE_3, theme.SPACE_2, theme.SPACE_3)
        self.content.setSpacing(theme.SPACE_2)

    def set_state(self, status: JobStatus) -> None:
        set_property(self, "state", status.value)


class JobCard(Card):
    def __init__(self, job: Job, title_for: Callable[[Job], str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.job = job
        self.title_for = title_for
        self.section = JobSection(job)
        self.content.addWidget(self.section)

    def sections(self) -> list[JobSection]:
        return [self.section]

    def refresh(self, now: float) -> None:
        self.set_state(self.job.status)
        self.section.refresh(now, self.title_for(self.job))


class GroupCard(Card):
    """Varios pasos de una obra encolados juntos: barra general entre todos y cada trabajo como sección."""

    cancel_requested = Signal(object)

    def __init__(self, group: JobGroup, title_for: Callable[[Job], str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.group = group
        self.title_for = title_for
        self.glyph = StatusGlyph(20)
        self.title = ElidedLabel()
        self.title.setText(group_title(group.label))
        self.title.setObjectName("JobTitle")
        self.subtitle = ElidedLabel()
        self.subtitle.setObjectName("JobSubtitle")
        self.times = make_label("JobTimes", theme.tabular_font(theme.FONT_SIZE_SMALL, QFont.Weight.Normal))
        self.times.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.cancel_button = IconButton("ph.x", lambda: translate("Jobs", "Cancel the remaining steps"), size=26)
        self.cancel_button.clicked.connect(lambda: self.cancel_requested.emit(self.group))
        titles = QVBoxLayout()
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(1)
        titles.addWidget(self.title)
        titles.addWidget(self.subtitle)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(theme.SPACE_2)
        header.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignTop)
        header.addLayout(titles, 1)
        header.addWidget(self.times)
        header.addWidget(self.cancel_button)
        header.addSpacing(26)
        self.track = ProgressTrack(4)
        nested = QFrame()
        nested.setObjectName("GroupSteps")
        nested.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        nested_layout = QVBoxLayout(nested)
        nested_layout.setContentsMargins(theme.SPACE_3, theme.SPACE_1, 0, 0)
        nested_layout.setSpacing(theme.SPACE_3)
        self.job_sections = [JobSection(job, is_nested=True) for job in group.jobs]
        for section in self.job_sections:
            nested_layout.addWidget(section)
        self.content.addLayout(header)
        self.content.addWidget(self.track)
        self.content.addSpacing(theme.SPACE_1)
        self.content.addWidget(nested)

    def sections(self) -> list[JobSection]:
        return self.job_sections

    def refresh(self, now: float) -> None:
        group = self.group
        status = group.status
        self.set_state(status)
        fraction = group.overall_fraction()
        is_running = status == JobStatus.RUNNING
        self.glyph.set_state(status, fraction if is_running else None)
        if status == JobStatus.QUEUED:
            self.track.set_state(0.0, "muted")
        else:
            self.track.set_state(fraction, job_tone(status) if not is_running else "active")
        set_text(self.title, group_title(group.label))
        self.title.update()
        work = self.title_for(group.jobs[0]) if group.jobs else ""
        set_text(self.subtitle, "  ·  ".join(part for part in (work, describe_group_state(group)) if part))
        self.subtitle.update()
        set_text(self.times, job_times(group.elapsed(now), group.remaining(now), is_running))
        self.cancel_button.setVisible(group.is_active)
        for section in self.job_sections:
            section.refresh(now)


def describe_group_state(group: JobGroup) -> str:
    total = len(group.jobs)
    status = group.status
    if status in (JobStatus.RUNNING, JobStatus.QUEUED):
        current = next((job for job in group.jobs if job.status == JobStatus.RUNNING), None) or next(
            (job for job in group.jobs if job.status == JobStatus.QUEUED), None)
        position = group.jobs.index(current) + 1 if current is not None else total
        text = translate("Jobs", "Step {number} of {total}").format(number=position, total=total)
        return f"{text}: {job_title(current.stage, current.label)}" if current is not None else text
    finished = [job.finished_wall for job in group.jobs if job.finished_wall is not None]
    when = max(finished).strftime("%H:%M") if finished else ""
    if status == JobStatus.DONE:
        return translate("Jobs", "Finished at {time}").format(time=when)
    failed = next((job for job in group.jobs if job.status == JobStatus.FAILED), None)
    if failed is not None:
        return translate("Jobs", "{step} failed ({time})").format(step=job_title(failed.stage, failed.label), time=when)
    return translate("Jobs", "Cancelled ({time})").format(time=when)
