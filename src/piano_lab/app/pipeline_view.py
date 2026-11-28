"""Estado del pipeline de una obra en el panel de trabajos: cada paso con su estado leído del disco (hecho y
cuándo, falta, desactualizado, no corresponde), lo que la cola agrega (en cola, corriendo, falló la última vez)
y sus acciones: correr, rehacer (con confirmación en el lugar que dice qué se reemplaza), reintentar o cancelar.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QCoreApplication, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget,
)

from piano_lab import pipeline
from piano_lab.app import theme
from piano_lab.app.controls import ElidedLabel
from piano_lab.app.job_widgets import ColumnHeader, StepList, make_label, set_property, set_text, small_button
from piano_lab.app.live_text import bind_text, bind_tooltip, on_language_change
from piano_lab.app.jobs import Job, JobQueue, JobStatus
from piano_lab.app.pipeline_runner import PipelineRunner
from piano_lab.app.progress_track import ProgressTrack, StatusGlyph
from piano_lab.app.step_labels import (
    format_clock, format_progress_detail, format_remaining, group_title, stage_label, step_label,
)
from piano_lab.media import MediaKind
from piano_lab.pipeline import STAGES, StageState, StageStatus
from piano_lab.work import WorkPaths

MAX_LISTED_FILES = 4
STAGE_ICONS = {
    StageStatus.DONE: ("ph.check-circle-fill", theme.SUCCESS),
    StageStatus.OUTDATED: ("ph.warning-circle-fill", theme.ACCENT),
    StageStatus.NOT_APPLICABLE: ("ph.minus-circle", theme.TEXT_FAINT),
    "failed": ("ph.x-circle-fill", theme.DANGER),
}


def translate(context: str, text: str) -> str:
    """QCoreApplication.translate abreviado: lupdate extrae las llamadas translate("Contexto", "texto")."""
    return QCoreApplication.translate(context, text)


def ask_score_pdf(parent: QWidget) -> Path | None:
    """Pide el PDF de una partitura impresa para pdf2midi."""
    pdf, _filter = QFileDialog.getOpenFileName(parent, translate("PipelineView", "Import PDF score"), str(Path.home()),
                                               "PDF (*.pdf)")
    return Path(pdf) if pdf else None


def format_when(moment: datetime, today: datetime | None = None) -> str:
    today = today or datetime.now()
    if moment.date() == today.date():
        return translate("PipelineView", "today at {time}").format(time=moment.strftime("%H:%M"))
    return moment.strftime("%d/%m/%Y %H:%M")


def describe_files(paths: list[Path], root: Path) -> str:
    names = [str(path.relative_to(root)) if path.is_relative_to(root) else path.name for path in paths]
    if len(names) > MAX_LISTED_FILES:
        extra = len(names) - MAX_LISTED_FILES
        names = names[:MAX_LISTED_FILES] + [translate("PipelineView", "{count} more").format(count=extra)]
    return ", ".join(names)


def not_applicable_texts(reason: str) -> tuple[str, str]:
    """(estado, ayuda) de un paso que esta obra no puede correr, según por qué."""
    if reason == pipeline.REASON_NOT_VIDEO:
        return (translate("PipelineView", "Only for videos"),
                translate("PipelineView", "This work has no video, so there are no falling notes to read"))
    if reason == pipeline.REASON_MIDI_NOTES:
        return (translate("PipelineView", "The notes come from the MIDI file"),
                translate("PipelineView", "A MIDI work already has its notes: there is nothing to transcribe"))
    if reason == pipeline.REASON_MIDI_NO_AUDIO:
        return (translate("PipelineView", "This MIDI has no rendered audio"),
                translate("PipelineView", "Install fluidsynth and a General MIDI soundfont, then import the file again"))
    return (translate("PipelineView", "Only for videos with falling notes"),
            translate("PipelineView", "Turn on \"Video with falling notes\" to use this step"))


def describe_requirements(missing: list[str]) -> str:
    steps = ", ".join(stage_label(stage) for stage in missing)
    return translate("PipelineView", "Needs {steps} first").format(steps=steps)


def redo_message(paths: WorkPaths, stage: str) -> str:
    impact = pipeline.redo_impact(paths, stage)
    parts = []
    if impact.backed_up:
        parts.append(translate("PipelineView", "Replaces {files}. A copy goes to Transcripcion/backups first.").format(
            files=describe_files(list(impact.backed_up), paths.root)))
    if impact.replaced_without_backup:
        parts.append(translate("PipelineView", "{files} are made again from the source, without a copy.").format(
            files=describe_files(list(impact.replaced_without_backup), paths.root)))
    return " ".join(parts) or translate("PipelineView", "There is nothing to replace.")


class StageRow(QFrame):
    """Un paso del pipeline de la obra; mientras corre muestra los pasos de su trabajo con sus barras."""

    run_requested = Signal(str)
    cancel_requested = Signal(object)
    log_requested = Signal(object)

    def __init__(self, stage: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StageRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.stage = stage
        self.job: Job | None = None
        self.failed_job: Job | None = None
        self.glyph = StatusGlyph(18)
        self.label = ElidedLabel()
        self.label.setText(stage_label(stage))
        self.label.setObjectName("StageLabel")
        self.status = ElidedLabel()
        self.status.setObjectName("StageStatus")
        self.action = small_button(translate("PipelineView", "Run"))
        self.action.setMinimumWidth(self._widest_action_width())
        self.action.clicked.connect(self._on_action)
        self.log_button = small_button(lambda: translate("PipelineView", "Log"), "ph.terminal-window", "ghost")
        bind_tooltip(self.log_button, lambda: translate("PipelineView", "Show the log of the last run"))
        self.log_button.clicked.connect(lambda: self.log_requested.emit(self.job or self.failed_job))
        titles = QVBoxLayout()
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(1)
        titles.addWidget(self.label)
        titles.addWidget(self.status)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(theme.SPACE_2)
        header.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addLayout(titles, 1)
        header.addWidget(self.log_button)
        header.addWidget(self.action)
        self.track = ProgressTrack(3)
        self.steps = StepList()
        self.running_box = QWidget()
        running_layout = QVBoxLayout(self.running_box)
        running_layout.setContentsMargins(18 + theme.SPACE_2, theme.SPACE_1, 0, 0)
        running_layout.setSpacing(theme.SPACE_2)
        running_layout.addWidget(self.track)
        running_layout.addWidget(self.steps)
        self.confirm_box = QFrame()
        self.confirm_box.setObjectName("ConfirmStrip")
        self.confirm_box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.confirm_text = QLabel()
        self.confirm_text.setObjectName("ConfirmText")
        self.confirm_text.setWordWrap(True)
        self.keep_button = small_button(lambda: translate("PipelineView", "Keep"), variant="ghost")
        self.confirm_button = small_button(lambda: translate("PipelineView", "Redo"), "ph.arrow-counter-clockwise",
                                           "primary")
        self.keep_button.clicked.connect(self.hide_confirmation)
        self.confirm_button.clicked.connect(self._confirm_redo)
        confirm_buttons = QHBoxLayout()
        confirm_buttons.addStretch(1)
        confirm_buttons.addWidget(self.keep_button)
        confirm_buttons.addWidget(self.confirm_button)
        confirm_layout = QVBoxLayout(self.confirm_box)
        confirm_layout.setContentsMargins(theme.SPACE_3, theme.SPACE_2, theme.SPACE_2, theme.SPACE_2)
        confirm_layout.setSpacing(theme.SPACE_2)
        confirm_layout.addWidget(self.confirm_text)
        confirm_layout.addLayout(confirm_buttons)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_2, theme.SPACE_2, theme.SPACE_2, theme.SPACE_2)
        layout.setSpacing(theme.SPACE_2)
        layout.addLayout(header)
        layout.addWidget(self.running_box)
        layout.addWidget(self.confirm_box)
        self.running_box.hide()
        self.confirm_box.hide()
        self.mode = "run"
        self.paths: WorkPaths | None = None
        on_language_change(self, self._retranslate)

    def _retranslate(self) -> None:
        """El título del paso, el ancho de la columna de acciones y el aviso de rehacer, en el idioma nuevo; el
        estado y la acción los reescribe `show_state` cuando la vista se refresca."""
        self.label.setText(stage_label(self.stage))
        self.label.update()
        self.action.setMinimumWidth(self._widest_action_width())
        if self.confirm_box.isVisible() and self.paths is not None:
            self.confirm_text.setText(redo_message(self.paths, self.stage))

    def _widest_action_width(self) -> int:
        """Ancho de la columna de acciones: el del texto más largo (Run..., Redo, Retry, Cancel), para que los
        botones de todas las filas queden alineados contra el borde derecho aunque cambie su texto."""
        self.action.ensurePolished()
        widths = []
        for text in (translate("PipelineView", "Run..."), translate("PipelineView", "Redo"),
                     translate("PipelineView", "Retry"), translate("PipelineView", "Cancel")):
            self.action.setText(text)
            widths.append(self.action.sizeHint().width())
        self.action.setText(translate("PipelineView", "Run"))
        return max(widths)

    def show_state(self, paths: WorkPaths, state: StageState, job: Job | None, failed_job: Job | None,
                   blocked_reason: str, now: float) -> None:
        """job es el trabajo en cola o corriendo de este paso; failed_job, la última corrida si falló después
        de la última salida en disco; blocked_reason, por qué no se puede correr todavía ("" si se puede)."""
        self.paths, self.job, self.failed_job = paths, job, failed_job
        is_running = job is not None and job.status == JobStatus.RUNNING
        if job is not None:
            self.hide_confirmation()
        if job is not None:
            self._show_job(job, now)
        elif failed_job is not None:
            self.glyph.set_icon(*STAGE_ICONS["failed"])
            failed_step = failed_job.failed_step
            where = f"{step_label(failed_step.id)}: " if failed_step is not None else ""
            text = translate("PipelineView", "Failed {when}").format(when=format_when(failed_job.finished_wall))
            if failed_job.error:
                text += f"  ·  {where}{failed_job.error}"
            set_text(self.status, text)
            self._set_tone("failed")
        else:
            self._show_disk_state(state, blocked_reason)
        self.running_box.setVisible(is_running)
        self.log_button.setVisible(failed_job is not None and job is None)
        self._set_action(state, job, failed_job, blocked_reason)
        self.status.update()
        self.label.update()

    def _show_job(self, job: Job, now: float) -> None:
        if job.status == JobStatus.QUEUED:
            self.glyph.set_state(JobStatus.QUEUED)
            set_text(self.status, translate("PipelineView", "Queued"))
            self._set_tone("queued")
            return
        fraction = job.overall_fraction()
        self.glyph.set_state(JobStatus.RUNNING, fraction)
        self.track.set_state(fraction if job.steps else None)
        current = job.current_step
        parts = [step_label(current.id) if current is not None else translate("PipelineView", "Starting...")]
        if current is not None:
            detail = format_progress_detail(current.done, current.total, current.unit, current.rate, True)
            parts.append(detail)
        elapsed = job.elapsed(now)
        parts.append(format_clock(elapsed) if elapsed is not None else "")
        parts.append(format_remaining(job.remaining(now)))
        set_text(self.status, "  ·  ".join(part for part in parts if part))
        self._set_tone("running")
        self.steps.refresh(job, now)

    def _show_disk_state(self, state: StageState, blocked_reason: str) -> None:
        if state.status in STAGE_ICONS:
            self.glyph.set_icon(*STAGE_ICONS[state.status])
        else:
            self.glyph.set_state(None)
        if state.status == StageStatus.DONE:
            text = translate("PipelineView", "Done {when}").format(when=format_when(state.produced_at))
            if state.note_source:
                text += "  ·  " + translate("PipelineView", "from the {source} notes").format(source=state.note_source)
        elif state.status == StageStatus.OUTDATED:
            name = state.newer_input.name if state.newer_input else ""
            text = translate("PipelineView", "Outdated: {file} changed after it").format(file=name)
        elif state.status == StageStatus.NOT_APPLICABLE:
            text = not_applicable_texts(state.reason)[0]
        elif blocked_reason:
            text = blocked_reason
        else:
            text = translate("PipelineView", "Not done yet")
        set_text(self.status, text)
        self._set_tone(state.status.value)

    def _set_action(self, state: StageState, job: Job | None, failed_job: Job | None, blocked_reason: str) -> None:
        self.action.setEnabled(True)
        self.action.setToolTip("")
        if job is not None:
            self.mode = "cancel"
            set_text(self.action, translate("PipelineView", "Cancel"))
            set_property(self.action, "variant", "danger")
            return
        has_outputs = state.status in (StageStatus.DONE, StageStatus.OUTDATED)
        if failed_job is not None:
            self.mode = "redo" if has_outputs else "run"
            set_text(self.action, translate("PipelineView", "Retry"))
        elif has_outputs:
            self.mode = "redo"
            set_text(self.action, translate("PipelineView", "Redo"))
        else:
            self.mode = "run"
            is_asking = self.stage == "pdf2midi"
            set_text(self.action, translate("PipelineView", "Run...") if is_asking else translate("PipelineView", "Run"))
        set_property(self.action, "variant", "")
        if state.status == StageStatus.NOT_APPLICABLE:
            self.action.setEnabled(False)
            self.action.setToolTip(not_applicable_texts(state.reason)[1])
        elif blocked_reason and (not has_outputs or self.stage == "fetch"):
            self.action.setEnabled(False)
            self.action.setToolTip(blocked_reason)
        elif self.mode == "redo":
            self.action.setToolTip(translate("PipelineView", "Runs it again; you confirm first what gets replaced"))

    def _set_tone(self, tone: str) -> None:
        set_property(self, "tone", tone)
        set_property(self.label, "tone", tone)

    def _on_action(self) -> None:
        if self.mode == "cancel":
            self.cancel_requested.emit(self.job)
        elif self.mode == "redo":
            self.show_confirmation()
        else:
            self.run_requested.emit(self.stage)

    def show_confirmation(self) -> None:
        if self.paths is None:
            return
        self.confirm_text.setText(redo_message(self.paths, self.stage))
        self.confirm_box.show()
        self.action.setEnabled(False)

    def hide_confirmation(self) -> None:
        if self.confirm_box.isVisible() or not self.action.isEnabled():
            self.confirm_box.hide()
            self.action.setEnabled(True)

    def _confirm_redo(self) -> None:
        self.hide_confirmation()
        self.run_requested.emit(self.stage)


class PipelineView(QWidget):
    """Los pasos del pipeline de una obra: la abierta o la elegida en la biblioteca."""

    log_requested = Signal(object)
    job_queued = Signal(str)

    def __init__(self, queue: JobQueue, runner: PipelineRunner, clock, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self.runner = runner
        self.clock = clock
        self.root: Path | None = None
        self.title_label = ElidedLabel()
        self.title_label.setObjectName("JobTitle")
        self.video_check = QCheckBox()
        bind_text(self.video_check, lambda: translate("PipelineView", "Video with falling notes"))
        bind_tooltip(self.video_check,
                     lambda: translate("PipelineView", "Adds the video transcription and the fuse step for this work"))
        self.video_check.toggled.connect(self._on_video_toggled)
        self.remaining_button = small_button(lambda: translate("PipelineView", "Run remaining steps"), "ph.play", "primary")
        self.remaining_button.clicked.connect(self.run_remaining)
        actions = QWidget()
        actions_layout = QHBoxLayout(actions)
        actions_layout.setContentsMargins(0, 0, 0, 0)
        actions_layout.setSpacing(theme.SPACE_3)
        actions_layout.addWidget(self.video_check)
        actions_layout.addStretch(1)
        actions_layout.addWidget(self.remaining_button)
        self.header = ColumnHeader(lambda: translate("PipelineView", "PIPELINE"), self.title_label, actions)
        self.rows = {stage.id: StageRow(stage.id) for stage in STAGES}
        rows_box = QWidget()
        rows_layout = QVBoxLayout(rows_box)
        rows_layout.setContentsMargins(0, 0, theme.SPACE_2, 0)
        rows_layout.setSpacing(2)
        for row in self.rows.values():
            rows_layout.addWidget(row)
            row.run_requested.connect(self.run_stage)
            row.cancel_requested.connect(self._cancel)
            row.log_requested.connect(self.log_requested)
        rows_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(rows_box)
        self.content = QWidget()
        content_layout = QVBoxLayout(self.content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(theme.SPACE_3)
        content_layout.addWidget(self.header)
        content_layout.addWidget(scroll, 1)
        self.empty = make_label("Muted")
        bind_text(self.empty, lambda: translate("PipelineView", "Open a work, or choose \"Show pipeline status\" on a "
                                                "work in the library, to see its steps here."))
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.content, 1)
        layout.addWidget(self.empty, 1)
        self.content.hide()
        queue.job_added.connect(self._on_job_event)
        queue.job_finished.connect(self._on_job_event)
        queue.jobs_removed.connect(lambda _jobs: self.refresh())
        queue.job_changed.connect(self._on_job_changed)
        runner.includes_video_changed.connect(self._on_runner_includes_video)
        on_language_change(self, self.refresh)

    def set_work(self, root: Path | None, title: str = "") -> None:
        self.root = root
        self.content.setVisible(root is not None)
        self.empty.setVisible(root is None)
        if root is None:
            return
        set_text(self.title_label, title or root.name)
        self.title_label.update()
        self.header.refresh_layout()
        self.video_check.blockSignals(True)
        self.video_check.setChecked(self.runner.includes_video(root))
        self.video_check.setEnabled(self.runner.work_kind(root) == MediaKind.VIDEO)
        self.video_check.blockSignals(False)
        for row in self.rows.values():
            row.hide_confirmation()
        self.refresh()

    def refresh(self) -> None:
        """Vuelve a leer el estado del disco (unas decenas de stat) y lo combina con la cola."""
        if self.root is None:
            return
        paths = WorkPaths(self.root)
        has_source = bool(pipeline.read_work_document(paths).get("source_url"))
        states = self.runner.states(self.root)
        scheduled = self.queue.active_stages(self.root)
        now = self.clock()
        for stage_id, row in self.rows.items():
            state = states[stage_id]
            job = self.queue.active_job(self.root, stage_id)
            last = self.queue.last_job(self.root, stage_id)
            is_failure = last is not None and last.status == JobStatus.FAILED and (
                state.produced_at is None or (last.finished_wall is not None and
                                              last.finished_wall > state.produced_at))
            missing = pipeline.missing_requirements(stage_id, states, scheduled)
            reason = describe_requirements(missing) if missing else ""
            if stage_id == "fetch" and not has_source:
                reason = translate("PipelineView", "The work does not say where its video came from")
            row.show_state(paths, state, job, last if is_failure else None, reason, now)
        plan = pipeline.plan_remaining(states, scheduled)
        self.remaining_button.setEnabled(bool(plan.steps))
        if plan.steps:
            steps = ", ".join(stage_label(step) for step in plan.steps)
            tip = translate("PipelineView", "Runs in order: {steps}").format(steps=steps)
        elif plan.blocked:
            tip = translate("PipelineView", "Nothing can run yet: {reason}").format(reason=describe_requirements(
                next(iter(plan.blocked.values()))))
        else:
            tip = translate("PipelineView", "Every step is done or already queued")
        self.remaining_button.setToolTip(tip)

    def tick(self) -> None:
        """Una vez por segundo con el panel a la vista: tiempos de lo que corre."""
        if self.root is None:
            return
        now = self.clock()
        for row in self.rows.values():
            if row.job is not None and row.job.status == JobStatus.RUNNING:
                row._show_job(row.job, now)

    def _on_job_event(self, job: Job) -> None:
        if self.root is not None and job.work_root == self.root:
            self.refresh()

    def _on_job_changed(self, job: Job) -> None:
        if self.root is None or job.work_root != self.root:
            return
        row = self.rows.get(job.stage)
        if row is None:
            return
        if row.job is not job or job.status != JobStatus.RUNNING:
            self.refresh()
            return
        row._show_job(job, self.clock())
        row.running_box.setVisible(True)

    def _on_runner_includes_video(self, root: Path, value: bool) -> None:
        if root == self.root and self.video_check.isChecked() != value:
            self.video_check.blockSignals(True)
            self.video_check.setChecked(value)
            self.video_check.blockSignals(False)
            self.refresh()

    def _on_video_toggled(self, is_checked: bool) -> None:
        if self.root is not None:
            self.runner.set_includes_video(self.root, is_checked)
            self.refresh()

    def run_stage(self, stage: str) -> None:
        if self.root is None:
            return
        pdf = None
        if stage == "pdf2midi":
            pdf = ask_score_pdf(self)
            if pdf is None:
                return
        job = self.runner.run_stage(self.root, stage, pdf=pdf)
        self.job_queued.emit(job.label)
        self.refresh()

    def run_remaining(self) -> None:
        if self.root is None:
            return
        group = self.runner.run_remaining(self.root)
        if group is not None:
            self.job_queued.emit(group_title(group.label))
        self.refresh()

    def _cancel(self, job: Job | None) -> None:
        if job is not None:
            self.queue.cancel(job)
