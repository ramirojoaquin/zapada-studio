"""The steps of a work in the jobs panel, in a single column: each step with its state read from disk (done and when,
missing, stale, does not apply), what the queue adds (queued, running, failed last time) and its action: run, redo
(with an in-place confirmation that says what is replaced), retry or cancel. Clicking a step expands what it did last
time: its substeps and the log, which can be downloaded."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from zapada.app.dialogs.file_folders import FileKind, ask_open_file
from zapada.app.settings import AppSettings
from zapada.app.tasks.error_messages import error_text
from zapada.app.tasks.import_quality import read_quality
from zapada.app.tasks.job_widgets import LogView, StepList, make_label
from zapada.app.tasks.jobs import Job, JobQueue, JobStatus
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.progress_track import ProgressTrack, StatusGlyph
from zapada.app.tasks.stall_reasons import describe_reason
from zapada.app.tasks.step_labels import (
    REMAINING_STEPS_LABEL,
    format_device,
    format_remaining,
    stage_label,
    work_stage_label,
)
from zapada.app.ui import theme
from zapada.app.ui.controls import ElidedLabel, IconButton, set_property, set_text, small_button
from zapada.app.ui.display_format import format_clock, format_percent
from zapada.app.ui.file_filters import score_file_filters
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import bind_text, on_language_change, translate
from zapada.lyrics.document import ALIGNMENT_VERSE, read_alignment
from zapada.runtime import engine_options
from zapada.works import pipeline
from zapada.works.pipeline import ON_DEMAND_STAGES, STAGES, StageState, StageStatus
from zapada.works.stages import (
    FETCH_STAGE,
    IMPORT_SCORE_STAGE,
    LYRICS_STAGE,
    SEPARATE_DRUMS_STAGE,
    SEPARATE_OTHERS_STAGE,
    SEPARATE_STEMS_STAGE,
    SEPARATE_VOCALS_STAGE,
)
from zapada.works.work import WorkPaths

MAX_LISTED_FILES = 4
STAGE_ICONS = {
    StageStatus.DONE: ("ph.check-circle-fill", theme.SUCCESS),
    StageStatus.OUTDATED: ("ph.warning-circle-fill", theme.ACCENT_TEXT),
    StageStatus.NOT_APPLICABLE: ("ph.minus-circle", theme.TEXT_FAINT),
    "failed": ("ph.x-circle-fill", theme.DANGER),
}


def ask_score_file(parent: QWidget, settings: AppSettings) -> Path | None:
    """Asks for the file of a score (printed or in digital notation) for import-score."""
    return ask_open_file(parent, settings, FileKind.SCORE, translate("PipelineView", "Import score"),
                         score_file_filters())


def format_when(moment: datetime, today: datetime | None = None) -> str:
    today = today or datetime.now()
    if moment.date() == today.date():
        return translate("PipelineView", "today at {time}").format(time=moment.strftime("%H:%M"))
    return moment.strftime("%d/%m/%Y %H:%M")


def describe_files(paths: list[Path], root: Path) -> str:
    names = [str(path.relative_to(root)) if path.is_relative_to(root) else path.name for path in paths]
    if len(names) > MAX_LISTED_FILES:
        extra = len(names) - MAX_LISTED_FILES
        names = [*names[:MAX_LISTED_FILES], translate("PipelineView", "{count} more").format(count=extra)]
    return ", ".join(names)


def not_applicable_texts(reason: str) -> tuple[str, str]:
    """(state, help) of a step this work cannot run, by why."""
    if reason in (pipeline.REASON_MIDI_NO_AUDIO, pipeline.REASON_SCORE_NO_AUDIO):
        return (translate("PipelineView", "This work has no rendered audio"),
                translate("PipelineView",
                          "Install fluidsynth and a General MIDI soundfont, then import the file again"))
    if reason == pipeline.REASON_SCORE_NOTES:
        return (translate("PipelineView", "The notes come from the score"),
                translate("PipelineView", "A score work already has its notes and its score: there is nothing to "
                                          "transcribe or draw"))
    if reason == pipeline.REASON_PIANO_DISCARDED:
        return (translate("PipelineView", "The separated piano is in Discarded"),
                translate("PipelineView", "There is no piano to transcribe in this recording. Recover the track in "
                                          "the Tracks panel if it has one"))
    if reason == pipeline.REASON_NOT_AUDIO:
        return (translate("PipelineView", "This work has no audio to separate"),
                translate("PipelineView", "Only works with a recording can be separated"))
    if reason == pipeline.REASON_OTHER_DISCARDED:
        return (translate("PipelineView", "The other instruments track is in Discarded"),
                translate("PipelineView", "There are no other instruments to separate in this recording. Recover the "
                                          "track in the Tracks panel if it has some"))
    if reason == pipeline.REASON_VOCALS_DISCARDED:
        return (translate("PipelineView", "The vocals track is in Discarded"),
                translate("PipelineView", "There are no vocals in this recording. Recover the track in the Tracks "
                                          "panel if it has some"))
    if reason == pipeline.REASON_DRUMS_DISCARDED:
        return (translate("PipelineView", "The drums track is in Discarded"),
                translate("PipelineView", "There are no drums to split in this recording. Recover the track in the "
                                          "Tracks panel if it has some"))
    if reason == pipeline.REASON_DRUMS_DOUBTFUL:
        return (translate("PipelineView", "Waiting for your answer about the drums"),
                translate("PipelineView", "Answer in the Tracks panel whether the drums are a drum kit or percussion: "
                                          "a drum kit is split into its pieces, percussion into its instruments"))
    if reason == pipeline.REASON_NO_LEAD_VOCALS:
        return (translate("PipelineView", "This work has no lead vocals track"),
                translate("PipelineView", "Separate the lead and backing vocals first to get the lead vocals"))
    if reason == pipeline.REASON_NO_AUDIBLE_TRACKS:
        return (translate("PipelineView", "No separated track has sound"),
                translate("PipelineView", "There are no notes to read in the separated tracks of this recording"))
    if reason == pipeline.REASON_SINGING_LANGUAGE:
        return (translate("PipelineView", "The synthetic voice does not sing this language"),
                translate("PipelineView", "The CHiAKi voice has no phonetics for the language of these lyrics"))
    if reason == pipeline.REASON_LEAD_VOCALS_SILENT:
        return (translate("PipelineView", "The lead vocals are silent"),
                translate("PipelineView", "There are no lyrics to transcribe in this recording"))
    return (translate("PipelineView", "The notes come from the MIDI file"),
            translate("PipelineView", "A MIDI work already has its notes: there is nothing to transcribe"))


def lyrics_by_verse_texts() -> tuple[str, str]:
    """(note, help) of lyrics made by lines: the language has no free model that gives the time of each word."""
    return (translate("PipelineView", "by verse"),
            translate("PipelineView", "There is no word timing model with a free license for this language: the "
                                      "lyrics follow the verse times of Whisper, without the time of each word"))


def describe_requirements(paths: WorkPaths, missing: list[str]) -> str:
    steps = ", ".join(work_stage_label(paths, stage) for stage in missing)
    return translate("PipelineView", "Needs {steps} first").format(steps=steps)


def redo_message(paths: WorkPaths, stage: str) -> str:
    impact = pipeline.redo_impact(paths, stage)
    parts = []
    if impact.backed_up:
        parts.append(translate("PipelineView", "Replaces {files}. A copy goes to Transcription/backups first.").format(
            files=describe_files(list(impact.backed_up), paths.root)))
    if impact.replaced_without_backup:
        parts.append(translate("PipelineView", "{files} are made again from the source, without a copy.").format(
            files=describe_files(list(impact.replaced_without_backup), paths.root)))
    return " ".join(parts) or translate("PipelineView", "There is nothing to replace.")


class ClickArea(QWidget):
    """Area that reports a plain left click on it or on its labels; the buttons inside consume it."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


def describe_done(state: StageState, last_job: Job | None, now: float) -> str:
    """"Done today at 13:50 in 0:22": when the last run ended and how long it took, if the queue knows it."""
    text = translate("PipelineView", "Done {when}").format(when=format_when(state.produced_at))
    elapsed = last_job.elapsed(now) if last_job is not None and last_job.status == JobStatus.DONE else None
    if elapsed is not None:
        text += " " + translate("PipelineView", "in {duration}").format(duration=format_clock(elapsed))
    if state.note_source:
        text += "  ·  " + translate("PipelineView", "from the {source} notes").format(source=state.note_source)
    return text


def describe_running(job: Job, now: float, has_stall: bool = True) -> str:
    """"Running 45% · 0:12 left"; without measured progress, only "Running". The stall notice goes at the end unless
    the caller shows it apart (`has_stall` False): it is long, so the row gives it its own wrapped line."""
    fraction = job.overall_fraction() if job.steps else None
    if job.is_cancel_requested:
        text = translate("PipelineView", "Cancelling...")
    elif fraction is None:
        text = translate("PipelineView", "Running")
    else:
        text = translate("PipelineView", "Running {percent}").format(percent=format_percent(fraction))
    device = format_device(next((step.device for step in job.steps if step.device), ""))
    remaining = format_remaining(job.remaining(now))
    stall = describe_stall(job, now) if has_stall else ""
    return "  ·  ".join(part for part in (text, device, remaining, stall) if part)


def describe_stall(job: Job, now: float) -> str:
    """"Still working, no news for 2:10. Loading the model into the graphics card (2.1 GB)...": a step that sends
    nothing for STALL_THRESHOLD_SECONDS is alive, and the notice says how long it has been silent and, in concrete
    words, what it is doing (stall_reasons). The choice stays with the person, who can also report it."""
    if not job.is_stalled(now):
        return ""
    duration = format_clock(job.seconds_without_news(now) or 0.0)
    text = translate("PipelineView", "Still working, no news for {duration}.").format(duration=duration)
    reason = describe_reason(job) or translate("PipelineView", "Some steps go quiet for minutes, wait or report it")
    return f"{text} {reason}"


# The steps whose quality is the separation quality of Settings: the fast one is offered after they run out of memory.
SEPARATION_QUALITY_STAGES = frozenset({SEPARATE_STEMS_STAGE, SEPARATE_VOCALS_STAGE, SEPARATE_DRUMS_STAGE,
                                       SEPARATE_OTHERS_STAGE})


def describe_failure(job: Job) -> str:
    if job.error:
        return translate("PipelineView", "Failed: {error}").format(error=error_text(job.error))
    return translate("PipelineView", "Failed")


class StageRow(QFrame):
    """A step of the work: state icon, name, a state line, the bar while it runs and its action. A click on the row
    expands the substeps and the log of the last run."""

    run_requested = Signal(str)
    cpu_requested = Signal(str)
    fast_requested = Signal(str)
    cancel_requested = Signal(object)
    report_requested = Signal(object)
    expanded_changed = Signal(bool)

    def __init__(self, stage: str, parent: QWidget | None = None, is_on_demand: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("StageRow")
        self.is_on_demand = is_on_demand
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.stage = stage
        self.job: Job | None = None
        self.failed_job: Job | None = None
        self.detail_job: Job | None = None
        self.last_now = 0.0
        # The fast separation quality is offered after a GPU memory error when it is not in use (the view sets it).
        self.is_fast_offered = False
        self.glyph = StatusGlyph(18)
        self.label = ElidedLabel()
        self.label.setText(stage_label(stage))
        self.label.setObjectName("StageLabel")
        self.status = ElidedLabel()
        self.status.setObjectName("StageStatus")
        self.action = small_button(translate("PipelineView", "Run"))
        self.action.setMinimumWidth(self._widest_action_width())
        self.action.clicked.connect(self._on_action)
        self.chevron = IconButton("ph.caret-right", lambda: translate("PipelineView", "Show what the last run did"),
                                  size=22)
        self.chevron.clicked.connect(self.toggle_expanded)
        titles = QVBoxLayout()
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(1)
        titles.addWidget(self.label)
        titles.addWidget(self.status)
        self.stall_label = QLabel()
        self.stall_label.setObjectName("StageStall")
        self.stall_label.setWordWrap(True)
        self.stall_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.stall_label.hide()
        titles.addWidget(self.stall_label)
        self.header_area = ClickArea()
        self.header_area.clicked.connect(self.toggle_expanded)
        header = QHBoxLayout(self.header_area)
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(theme.SPACE_2)
        header.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addLayout(titles, 1)
        header.addWidget(self.action)
        header.addWidget(self.chevron)
        self.cpu_button = small_button(lambda: translate("PipelineView", "Run this step on the CPU (slower)"),
                                       "ph.cpu", "ghost")
        self.fast_button = small_button(lambda: translate("PipelineView", "Use Fast quality and retry"),
                                        "ph.lightning", "ghost")
        self.report_button = small_button(lambda: translate("PipelineView", "Report a problem"), "ph.bug", "ghost")
        self.report_button.setObjectName("ReportJobProblemButton")
        self.report_button.clicked.connect(self._request_report)
        self.cpu_button.setObjectName("RunOnCpuButton")
        self.fast_button.setObjectName("UseFastQualityButton")
        self.cpu_button.clicked.connect(lambda: self.cpu_requested.emit(self.stage))
        self.fast_button.clicked.connect(lambda: self.fast_requested.emit(self.stage))
        self.fallback_box = QWidget()
        fallback_layout = QHBoxLayout(self.fallback_box)
        fallback_layout.setContentsMargins(18 + theme.SPACE_2, 0, 0, 0)
        fallback_layout.setSpacing(theme.SPACE_2)
        fallback_layout.addWidget(self.cpu_button)
        fallback_layout.addWidget(self.fast_button)
        fallback_layout.addWidget(self.report_button)
        fallback_layout.addStretch(1)
        self.track = ProgressTrack(3)
        self.track_box = QWidget()
        track_layout = QVBoxLayout(self.track_box)
        track_layout.setContentsMargins(18 + theme.SPACE_2, 0, 22 + theme.SPACE_2, 0)
        track_layout.addWidget(self.track)
        self.steps = StepList()
        self.log: LogView | None = None
        self.no_run_label = make_label("Caption")
        bind_text(self.no_run_label, lambda: translate("PipelineView", "This step has not run since the app opened."))
        self.detail_box = QWidget()
        self.detail_layout = QVBoxLayout(self.detail_box)
        self.detail_layout.setContentsMargins(18 + theme.SPACE_2, theme.SPACE_1, 0, 0)
        self.detail_layout.setSpacing(theme.SPACE_2)
        self.quality_label = make_label("Caption")
        self.quality_label.setWordWrap(True)
        self.detail_layout.addWidget(self.quality_label)
        self.detail_layout.addWidget(self.no_run_label)
        self.detail_layout.addWidget(self.steps)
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
        layout.addWidget(self.header_area)
        layout.addWidget(self.fallback_box)
        layout.addWidget(self.track_box)
        layout.addWidget(self.confirm_box)
        layout.addWidget(self.detail_box)
        self.track_box.hide()
        self.fallback_box.hide()
        self.confirm_box.hide()
        self.detail_box.hide()
        self.mode = "run"
        self.paths: WorkPaths | None = None
        on_language_change(self, self._retranslate)

    @property
    def is_expanded(self) -> bool:
        return not self.detail_box.isHidden()

    def toggle_expanded(self) -> None:
        self.set_expanded(not self.is_expanded)

    def set_expanded(self, is_expanded: bool) -> None:
        if is_expanded == self.is_expanded:
            return
        self.detail_box.setVisible(is_expanded)
        self.chevron.setIcon(icon("ph.caret-down" if is_expanded else "ph.caret-right"))
        if is_expanded:
            self._show_detail(self.last_now)
        self.expanded_changed.emit(is_expanded)

    def open_log(self) -> None:
        """Expands the row and opens the log of the last run."""
        self.set_expanded(True)
        if self.log is not None:
            self.log.set_open(True)

    def append_log(self, job: Job, text: str) -> None:
        if self.log is not None and self.log.job is job:
            self.log.append(text)

    def _show_detail(self, now: float) -> None:
        """The substeps and the log of the current job of the step or, if there is none, of the last run."""
        job = self.detail_job
        self._show_quality()
        self.no_run_label.setVisible(job is None)
        self.steps.setVisible(job is not None)
        if self.log is not None:
            self.log.setVisible(job is not None)
        if job is None:
            return
        self.steps.refresh(job, now)
        if self.log is None:
            self.log = LogView(job)
            self.detail_layout.addWidget(self.log)
            self.log.show()
        self.log.set_job(job)

    def _show_quality(self) -> None:
        """In the score import step, the optical reading report (repaired bars, triplets, notes)."""
        quality = read_quality(self.paths) if self.stage == IMPORT_SCORE_STAGE and self.paths is not None else None
        self.quality_label.setVisible(quality is not None and quality.has_repairs)
        if quality is not None and quality.has_repairs:
            self.quality_label.setText(quality.detail() + ("\n" + quality.warning() if quality.warning() else ""))

    def _retranslate(self) -> None:
        """The step title, the width of the actions column and the redo notice, in the new language; `show_state`
        rewrites the state and the action when the view refreshes."""
        self.label.setText(stage_label(self.stage) if self.paths is None else work_stage_label(self.paths, self.stage))
        self.label.update()
        self.action.setMinimumWidth(self._widest_action_width())
        if self.confirm_box.isVisible() and self.paths is not None:
            self.confirm_text.setText(redo_message(self.paths, self.stage))

    def _widest_action_width(self) -> int:
        """Width of the actions column: that of the longest text (Run..., Redo, Retry, Cancel), so the buttons of all
        rows line up against the right edge even when their text changes."""
        self.action.ensurePolished()
        widths = []
        for text in (translate("PipelineView", "Run..."), translate("PipelineView", "Redo"),
                     translate("PipelineView", "Retry"), translate("PipelineView", "Cancel")):
            self.action.setText(text)
            widths.append(self.action.sizeHint().width())
        self.action.setText(translate("PipelineView", "Run"))
        return max(widths)

    def show_state(self, paths: WorkPaths, state: StageState, job: Job | None, failed_job: Job | None,
                   blocked_reason: str, now: float, last_job: Job | None = None) -> None:
        """job is the queued or running job of this step; failed_job, the last run if it failed after the last output on
        disk; last_job, the last run whatever it was; blocked_reason, why it cannot run yet ("" if it can)."""
        self.paths, self.job, self.failed_job = paths, job, failed_job
        self.label.setText(work_stage_label(paths, self.stage))
        self.detail_job = job or last_job
        self.last_now = now
        self.show_stall("")
        if job is not None:
            self.hide_confirmation()
            self.show_job(job, now)
        elif failed_job is not None:
            self.glyph.set_icon(*STAGE_ICONS["failed"])
            set_text(self.status, describe_failure(failed_job))
            self.status.setToolTip(self.status.text())
            self._set_tone("failed")
        else:
            self._show_disk_state(state, blocked_reason, last_job, now)
        self.track_box.setVisible(job is not None and job.status == JobStatus.RUNNING)
        self._show_fallbacks(job, failed_job)
        self._set_action(state, job, failed_job, blocked_reason)
        if self.is_expanded:
            self._show_detail(now)
        self.status.update()
        self.label.update()

    def _show_fallbacks(self, job: Job | None, failed_job: Job | None) -> None:
        """After a step ran out of memory and the queue had no lighter way left: run it on the CPU (if it ran out of GPU
        memory and did not run there yet), or (the separation) with the fast quality, besides the advice to close the
        programs that use the memory."""
        has_memory_error = job is None and failed_job is not None and failed_job.error.is_out_of_memory
        self.cpu_button.setVisible(has_memory_error and failed_job.error.is_gpu_memory
                                   and not failed_job.is_forced_cpu)
        self.fast_button.setVisible(has_memory_error and self.is_fast_offered
                                    and self.stage in SEPARATION_QUALITY_STAGES)
        self._show_report_button(self.last_now)

    def _reported_job(self, now: float) -> Job | None:
        """The job "Report a problem" is offered for: the last run if it failed, or the running one that has sent
        nothing for a while."""
        if self.job is None:
            return self.failed_job
        return self.job if self.job.is_stalled(now) else None

    def _show_report_button(self, now: float) -> None:
        self.report_button.setVisible(self._reported_job(now) is not None)
        self.fallback_box.setVisible(any(button.isVisibleTo(self.fallback_box) for button in
                                         (self.cpu_button, self.fast_button, self.report_button)))

    def _request_report(self) -> None:
        job = self._reported_job(self.last_now)
        if job is not None:
            self.report_requested.emit(job)

    def show_stall(self, text: str) -> None:
        """The reason a quiet step gives, in full on its own wrapped line under the status line (never elided)."""
        self.stall_label.setText(text)
        self.stall_label.setVisible(bool(text))

    def show_job(self, job: Job, now: float) -> None:
        """The state of the step's queued or running job: what the queue says, without reading the disk."""
        self.action.setEnabled(not job.is_cancel_requested)
        if job.status == JobStatus.QUEUED:
            self.glyph.set_state(JobStatus.QUEUED)
            if job.is_waiting_for_memory:
                set_text(self.status, translate("PipelineView", "Waiting for memory"))
                self.status.setToolTip(translate(
                    "PipelineView", "It ran out of memory. It starts again on its own as soon as the computer has "
                                    "enough free memory."))
            else:
                set_text(self.status, translate("PipelineView", "Queued"))
                self.status.setToolTip("")
            self._set_tone("queued")
            return
        fraction = job.overall_fraction()
        self.glyph.set_state(JobStatus.RUNNING, fraction)
        self.track.set_state(fraction if job.steps else None)
        self.last_now = now
        set_text(self.status, describe_running(job, now, has_stall=False))
        self.status.setToolTip("")
        self.show_stall(describe_stall(job, now))
        self._set_tone("running")
        self._show_report_button(now)
        if self.is_expanded:
            self.steps.refresh(job, now)

    def _show_disk_state(self, state: StageState, blocked_reason: str, last_job: Job | None, now: float) -> None:
        if state.status in STAGE_ICONS:
            self.glyph.set_icon(*STAGE_ICONS[state.status])
        else:
            self.glyph.set_state(None)
        self.status.setToolTip("")
        if state.status == StageStatus.DONE:
            text = describe_done(state, last_job, now)
            if self.stage == LYRICS_STAGE and read_alignment(self.paths.lyrics_file) == ALIGNMENT_VERSE:
                note, help_text = lyrics_by_verse_texts()
                text += f"  ·  {note}"
                self.status.setToolTip(help_text)
        elif state.outdated_reason == pipeline.OUTDATED_LYRICS_LANGUAGE:
            text = translate("PipelineView", "Outdated: the lyrics language changed")
        elif state.outdated_reason == pipeline.OUTDATED_TRACK_INSTRUMENT:
            text = translate("PipelineView", "Outdated: a track was renamed to an instrument of another kind")
        elif state.outdated_reason == pipeline.OUTDATED_FORMAT:
            text = translate("PipelineView", "Outdated: made by an older version of the app")
        elif state.status == StageStatus.OUTDATED:
            name = state.newer_input.name if state.newer_input else ""
            text = translate("PipelineView", "Outdated: {file} changed after it").format(file=name)
        elif state.status == StageStatus.NOT_APPLICABLE:
            text = not_applicable_texts(state.reason)[0]
        else:
            text = translate("PipelineView", "Not run")
            if blocked_reason:
                text += f"  ·  {blocked_reason}"
        set_text(self.status, text)
        self._set_tone(state.status.value)

    def _set_action(self, state: StageState, job: Job | None, failed_job: Job | None, blocked_reason: str) -> None:
        self.action.setVisible(job is not None or not self.is_on_demand)
        self.action.setEnabled(True)
        self.action.setToolTip("")
        if job is not None:
            self.mode = "cancel"
            set_text(self.action, translate("PipelineView", "Cancel"))
            set_property(self.action, "variant", "danger")
            self.action.setEnabled(not job.is_cancel_requested)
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
            is_asking = self.stage == IMPORT_SCORE_STAGE
            set_text(self.action,
                     translate("PipelineView", "Run...") if is_asking else translate("PipelineView", "Run"))
        set_property(self.action, "variant", "")
        if state.status == StageStatus.NOT_APPLICABLE:
            self.action.setEnabled(False)
            self.action.setToolTip(not_applicable_texts(state.reason)[1])
        elif blocked_reason and (not has_outputs or self.stage == FETCH_STAGE):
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
    """The steps of a work, in a column: the open one or the one chosen in the library."""

    task_requested = Signal(object)
    import_requested = Signal(object)
    report_requested = Signal(object)

    def __init__(self, queue: JobQueue, runner: PipelineRunner, clock, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self.runner = runner
        self.clock = clock
        self.root: Path | None = None
        self.title = ""
        # A job event while the view is hidden only marks it stale: the disk is read again when it shows.
        self.is_stale = False
        self.title_label = ElidedLabel()
        self.title_label.setObjectName("JobTitle")
        self.caption = make_label("Muted")
        bind_text(self.caption, lambda: translate("PipelineView", "Steps of this work"))
        self.remaining_button = small_button(lambda: translate("PipelineRunner", REMAINING_STEPS_LABEL), "ph.play",
                                             "primary")
        self.remaining_button.clicked.connect(self.run_remaining)
        self.progress_button = small_button(lambda: translate("PipelineView", "Show progress"), "ph.arrow-line-down",
                                            "ghost")
        self.progress_button.clicked.connect(self._show_import_progress)
        titles = QVBoxLayout()
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(1)
        titles.addWidget(self.title_label)
        titles.addWidget(self.caption)
        self.header = QWidget()
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(theme.SPACE_3)
        header_layout.addLayout(titles, 1)
        header_layout.addWidget(self.progress_button, 0, Qt.AlignmentFlag.AlignVCenter)
        header_layout.addWidget(self.remaining_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.rows = {stage.id: StageRow(stage.id) for stage in STAGES}
        # The on-demand steps show their progress, their log and Cancel; they are not run or redone from here.
        self.rows.update({stage.id: StageRow(stage.id, is_on_demand=True) for stage in ON_DEMAND_STAGES})
        rows_box = QWidget()
        rows_layout = QVBoxLayout(rows_box)
        rows_layout.setContentsMargins(0, 0, theme.SPACE_2, 0)
        rows_layout.setSpacing(2)
        for row in self.rows.values():
            rows_layout.addWidget(row)
            row.run_requested.connect(self.run_stage)
            row.cpu_requested.connect(self.run_stage_on_cpu)
            row.fast_requested.connect(self.run_stage_with_fast_quality)
            row.cancel_requested.connect(self._cancel)
            row.report_requested.connect(self.report_requested)
        rows_layout.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(rows_box)
        self.content = QWidget()
        content_layout = QVBoxLayout(self.content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(theme.SPACE_3)
        content_layout.addWidget(self.header)
        content_layout.addWidget(self.scroll, 1)
        self.empty = make_label("Muted")
        bind_text(self.empty, lambda: translate("PipelineView", "Open a work, or choose \"Show steps\" on a work in "
                                                "the library, to see its steps here."))
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.content, 1)
        layout.addWidget(self.empty, 1)
        self.content.hide()
        queue.job_added.connect(self._on_job_event)
        queue.job_finished.connect(self._on_job_event)
        queue.job_changed.connect(self._on_job_changed)
        queue.log_appended.connect(self._on_log_appended)
        on_language_change(self, self.refresh)

    def set_work(self, root: Path | None, title: str = "") -> None:
        is_same_work = root == self.root
        self.root = root
        self.title = title or (root.name if root is not None else "")
        self.content.setVisible(root is not None)
        self.empty.setVisible(root is None)
        if root is None:
            return
        set_text(self.title_label, self.title)
        self.title_label.update()
        for row in self.rows.values():
            row.hide_confirmation()
            if not is_same_work:
                row.set_expanded(False)
        self.refresh()

    def refresh(self) -> None:
        """Reads the state from the disk again (a few dozen stat calls) and combines it with the queue."""
        self.is_stale = False
        if self.root is None:
            return
        paths = WorkPaths(self.root)
        has_source = bool(pipeline.read_work_document(paths).get("source_url"))
        states = self.runner.states(self.root)
        scheduled = self.queue.active_stages(self.root)
        now = self.clock()
        for stage in ON_DEMAND_STAGES:
            self._show_on_demand(paths, stage.id, now)
        for stage_id, state in states.items():
            row = self.rows[stage_id]
            job = self.queue.active_job(self.root, stage_id)
            last = self.queue.last_job(self.root, stage_id)
            is_failure = last is not None and last.status == JobStatus.FAILED and (
                state.produced_at is None or (last.finished_wall is not None and
                                              last.finished_wall > state.produced_at))
            missing = pipeline.missing_requirements(stage_id, states, scheduled)
            reason = describe_requirements(paths, missing) if missing else ""
            if stage_id == FETCH_STAGE and not has_source:
                reason = translate("PipelineView", "The work does not say where its video came from")
            row.is_fast_offered = self.runner.settings.separation_quality != engine_options.FAST
            row.show_state(paths, state, job, last if is_failure else None, reason, now, last)
        plan = pipeline.plan_remaining(states, scheduled)
        self.remaining_button.setVisible(bool(plan.steps))
        if plan.steps:
            steps = ", ".join(work_stage_label(paths, step) for step in plan.steps)
            self.remaining_button.setToolTip(translate("PipelineView", "Runs in order: {steps}").format(steps=steps))
        self.progress_button.setVisible(self.queue.active_job(self.root, FETCH_STAGE) is not None)

    def _show_on_demand(self, paths: WorkPaths, stage_id: str, now: float) -> None:
        """The row of a job asked for from the work: hidden if the queue had none for this work."""
        row = self.rows[stage_id]
        job = self.queue.active_job(self.root, stage_id)
        last = self.queue.last_job(self.root, stage_id)
        row.setVisible(last is not None)
        if last is None:
            return
        is_done = last.status == JobStatus.DONE
        state = StageState(stage_id, StageStatus.DONE if is_done else StageStatus.MISSING, last.finished_wall)
        failed = last if last.status == JobStatus.FAILED else None
        row.show_state(paths, state, job, failed, "", now, last)

    def tick(self) -> None:
        """Once a second with the panel in view: times of what runs."""
        if self.root is None:
            return
        now = self.clock()
        for row in self.rows.values():
            if row.job is not None and row.job.status == JobStatus.RUNNING:
                row.show_job(row.job, now)

    def reveal_job(self, job: Job, open_log: bool = False) -> None:
        """Expands the step of this job (with its log open if asked) and brings it into view."""
        row = self.rows.get(job.stage)
        if self.root is None or job.work_root != self.root or row is None:
            return
        if open_log:
            row.open_log()
        else:
            row.set_expanded(True)
        QTimer.singleShot(0, lambda: self.scroll.ensureWidgetVisible(row, 0, theme.SPACE_3))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.is_stale:
            self.refresh()

    def _refresh_when_visible(self) -> None:
        if self.isVisible():
            self.refresh()
        else:
            self.is_stale = True

    def _on_job_event(self, job: Job) -> None:
        if self.root is not None and job.work_root == self.root:
            self._refresh_when_visible()

    def _on_job_changed(self, job: Job) -> None:
        if self.root is None or job.work_root != self.root:
            return
        if not self.isVisible():
            self.is_stale = True
            return
        row = self.rows.get(job.stage)
        if row is None:
            return
        if row.job is not job or job.status != JobStatus.RUNNING:
            self.refresh()
            return
        row.show_job(job, self.clock())
        row.track_box.setVisible(True)

    def _on_log_appended(self, job: Job, text: str) -> None:
        row = self.rows.get(job.stage)
        if row is not None and job.work_root == self.root:
            row.append_log(job, text)

    def _show_import_progress(self) -> None:
        job = self.queue.active_job(self.root, FETCH_STAGE) if self.root is not None else None
        if job is not None:
            self.import_requested.emit(job)

    def run_stage(self, stage: str) -> None:
        if self.root is None:
            return
        score_file = None
        if stage == IMPORT_SCORE_STAGE:
            score_file = ask_score_file(self, self.runner.settings)
            if score_file is None:
                return
        self.task_requested.emit(self.runner.stage_task(self.root, stage, self.title, score_file=score_file))
        self.refresh()

    def run_stage_on_cpu(self, stage: str) -> None:
        """The step ran out of GPU memory: runs it again on the processor (slower, but it does not need the card)."""
        if self.root is None:
            return
        self.task_requested.emit(self.runner.stage_task(self.root, stage, self.title, is_forced_cpu=True))
        self.refresh()

    def run_stage_with_fast_quality(self, stage: str) -> None:
        """The step ran out of GPU memory: the fast separation quality (also the memory-saving way) becomes the setting,
        and the step runs again."""
        self.runner.settings.separation_quality = engine_options.FAST
        self.runner.settings.store.sync()
        self.run_stage(stage)

    def run_remaining(self) -> None:
        if self.root is None:
            return
        self.task_requested.emit(self.runner.remaining_task(self.root, self.title))
        self.refresh()

    def _cancel(self, job: Job | None) -> None:
        if job is not None:
            self.queue.cancel(job)
