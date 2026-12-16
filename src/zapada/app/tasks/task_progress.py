"""Progress dialog of an action (importing a work, generating the score, redoing a step...): all its steps with their
state. It is the same for all; its title says what the user asked for.

It does not block the main window. The rows come from the TaskSession (which follows the plan events of each job), so
a source with other steps shows without touching this file. Closing it stops nothing: the jobs stay in the queue and
it can be reopened from the library card or from the jobs panel.

Every step stays listed, under the header of its phase (Prepare, Separate, Listen, Transcribe), in one compact line
with a muted line under its name that says what it does; the running one adds its bar and what it is working on now,
and a failed one its error and Retry. The dialog grows to show every row at once and only scrolls when the screen is
too short.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from pathlib import PurePath
from urllib.parse import parse_qsl, urlencode, urlsplit

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from zapada.app.tasks import step_labels
from zapada.app.tasks.error_messages import error_message
from zapada.app.tasks.job_widgets import group_progress_detail, group_skip_reason, make_label, up_to_date_note
from zapada.app.tasks.jobs import FINISHED_STEP_STATUSES, StepStatus
from zapada.app.tasks.progress_track import ProgressTrack, StatusGlyph
from zapada.app.tasks.step_groups import StepGroup
from zapada.app.tasks.step_labels import (
    DRUMS_STAGE,
    format_drums_found,
    format_found,
    format_pass,
    format_remaining,
    format_subject,
)
from zapada.app.tasks.task_sections import (
    PhaseHeader,
    StageGroup,
    ToggleFrame,
    WrappedLabel,
    dialog_height_limit,
    is_stage_done,
    is_stage_open,
    stage_duration,
    stage_status,
    summarize_tracks,
)
from zapada.app.tasks.task_session import JOB_STATUS_TO_STEP, TaskRow, TaskSession, has_failed_row
from zapada.app.ui import theme
from zapada.app.ui.controls import set_property, set_text, small_button
from zapada.app.ui.display_format import format_clock, format_percent
from zapada.app.ui.live_text import bind_text, on_language_change, translate
from zapada.app.window_placement import clamp_to_screen
from zapada.errors import CodedError
from zapada.transcription.tracks_transcription import GROUP_PREFIX
from zapada.works.work import WorkPaths, read_work_document

logger = logging.getLogger(__name__)

REFRESH_MILLISECONDS = 1000
DEFAULT_WIDTH = 560
MINIMUM_WIDTH = 380
GLYPH_SIZE = 16
ROW_TRACK_HEIGHT = 3
OVERALL_TRACK_HEIGHT = 6
# Vertical padding of a row: tight, so 15 steps with their descriptions and 4 phase headers fit a 1000 px screen.
ROW_PADDING = 3
# How a row sits in the list: a step, a step that works track by track, or one of its tracks.
STEP_LEVEL, TRACKS_LEVEL, TRACK_LEVEL = "step", "tracks", "track"
WEB_SCHEMES = ("http", "https")
# Query parameters that say nothing about which work it is (a playlist around it, where it was shared from, tracking):
# they are dropped from the address the header shows.
NOISE_PARAMETERS = frozenset({"list", "index", "start_radio", "pp", "si", "feature", "t", "ab_channel", "fbclid",
                              "gclid", "igshid", "rco"})
NOISE_PREFIXES = ("utm_",)
# Rows of a step not queued yet (task_session): pending, announced and expected after a decision, or held.
UNQUEUED_ROW_PREFIXES = ("pending:", "expected:", "held:")
# Subjects already finished that the running step still names before the current one ("Bass ✓ · Guitar ✓ · Piano…").
TRAIL_LENGTH = 3
DONE_MARK = "\u2713"
ONGOING_MARK = "\u2026"


def is_web_address(text: str) -> bool:
    parts = urlsplit(text.strip())
    return parts.scheme in WEB_SCHEMES and bool(parts.netloc)


def display_address(address: str) -> str:
    """A web address as the header shows it while the work's title is unknown: without the scheme, "www.", the
    fragment and the playlist or tracking parameters ("youtube.com/watch?v=abc")."""
    parts = urlsplit(address.strip())
    kept = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if key not in NOISE_PARAMETERS and not key.startswith(NOISE_PREFIXES)]
    text = parts.netloc.removeprefix("www.") + parts.path.rstrip("/")
    return f"{text}?{urlencode(kept)}" if kept else text


def work_heading(title: str, known_title: str = "") -> tuple[str, bool]:
    """(what the header says about the work, whether it is an address): the work's title once it is known, else the
    cleaned address or the file name of the source. An import without a name starts titled with its source."""
    if known_title:
        return known_title, False
    if is_web_address(title):
        return display_address(title), True
    if os.path.isabs(title):
        return PurePath(title).name, False
    return title, False


def is_source_title(title: str) -> bool:
    """The session is titled with its source (a URL or a local path), not with the work's name."""
    return is_web_address(title) or os.path.isabs(title)


def row_duration(row: TaskRow, now: float) -> float | None:
    if row.tracks:
        spans = [duration for track in row.tracks if (duration := row_duration(track, now)) is not None]
        return sum(spans) if spans else None
    if row.group is not None:
        return row.group.duration(now)
    return row.job.elapsed(now) if row.job is not None else None


def meta_text(row: TaskRow, now: float) -> str:
    """The right side of a row: how long a done step took (and the running one so far), or a short state."""
    status = row.status
    if status in (StepStatus.DONE, StepStatus.RUNNING):
        duration = row_duration(row, now)
        if duration is not None:
            return format_clock(duration)
        return translate("TaskProgress", "Done") if status == StepStatus.DONE else ""
    return {
        StepStatus.PENDING: translate("TaskProgress", "Pending"),
        StepStatus.SKIPPED: translate("TaskProgress", "Skipped"),
        StepStatus.FAILED: translate("TaskProgress", "Failed"),
        StepStatus.CANCELLED: translate("TaskProgress", "Not run"),
        StepStatus.WAITING: translate("TaskProgress", "Waiting for you"),
    }[status]


def found_text(group: StepGroup) -> str:
    """What the group's step found so far ("Found: Organ, Violin"), or empty if it reports nothing found."""
    step = group.found_step
    if step is None:
        return ""
    if group.id == DRUMS_STAGE:
        return format_drums_found(step.found, group.drums_kind)
    return format_found(step.found, step.found_earlier)


def subject_trail(group: StepGroup) -> str:
    """What the running step is working on, after the last pieces it finished: "Bass ✓ · Guitar ✓ · Piano…". The
    Mega, whose passes try heads the song mostly lacks, and the drums, whose model lists pieces the song may lack, say
    instead what they found (the Mega's pass goes on the progress line)."""
    if group.subject.get("kind") == "heads" or group.id == DRUMS_STAGE:
        return found_text(group)
    current = format_subject(group.subject)
    if not current:
        return ""
    finished = [format_subject(subject) for step in group.steps for subject in step.finished_subjects]
    marked = [f"{text} {DONE_MARK}" for text in finished[-TRAIL_LENGTH:] if text]
    return " · ".join([*marked, f"{current}{ONGOING_MARK}"])


def running_detail(row: TaskRow, now: float) -> str:
    """Under the running step's name, after the piece it is on: the Mega's pass, its percentage (when it knows its
    total) and how the work goes (bytes, blocks, device, time left): "Pass 1 of 2 · 36 % · Block 20 of 72 · on GPU"."""
    if row.group is None:
        return ""
    if row.note and row.group.status != StepStatus.RUNNING:
        # The run ended and the step waits for another: its percentage would read as finished.
        return row.note
    fraction = row.group.fraction
    parts = [format_pass(row.group.subject), format_percent(fraction) if fraction is not None else "",
             group_progress_detail(row.group, now), row.note]
    return "  ·  ".join(part for part in parts if part)


def finished_detail(row: TaskRow) -> str:
    """Under a step that is not running: why an optional step was skipped, that a step was already up to date, what the
    Mega kept once it is done, or the row's note."""
    if row.group is None:
        return row.note
    skipped_because = group_skip_reason(row.group)
    if skipped_because:
        return skipped_because
    if row.group.is_up_to_date:
        return up_to_date_note()
    return found_text(row.group) if row.status == StepStatus.DONE else ""


def row_stage_keys(row: TaskRow) -> tuple[str, ...]:
    """What names a row's step, most specific first: its group id, its job's stage or the stage it waits for."""
    keys = []
    if row.group is not None:
        keys.append(row.group.id)
    if row.job is not None:
        keys.append(row.job.stage)
    keys.extend(row.key.removeprefix(prefix) for prefix in UNQUEUED_ROW_PREFIXES if row.key.startswith(prefix))
    return tuple(keys)


def stage_description(keys: tuple[str, ...], drums_kind: str = "") -> str:
    """The line that says what a step gives the user, for the first of `keys` that has one."""
    return next((text for key in keys if (text := step_labels.stage_description(key, drums_kind))), "")


def phased_rows(rows: list[TaskRow]) -> list[tuple[str, TaskRow]]:
    """The rows with their phase, grouped by phase in the order of the phases (stable within each); a row without a
    phase of its own stays with the row before it."""
    phases, order = step_labels.STAGE_GROUPS, list(step_labels.GROUP_LABELS)
    phased, previous = [], ""
    for row in rows:
        previous = next((phases[key] for key in row_stage_keys(row) if key in phases), previous)
        phased.append((previous, row))
    return sorted(phased, key=lambda pair: order.index(pair[0]) if pair[0] in order else -1)


def is_track_row(row: TaskRow) -> bool:
    """A row of one track inside a step that works track by track (the transcription of each part)."""
    return row.group_id.startswith(GROUP_PREFIX)


def step_parent_row(row: TaskRow) -> TaskRow:
    """The row of the whole step a track row belongs to: its stage name and description, the state of its job."""
    job = row.job
    status = JOB_STATUS_TO_STEP[job.status]
    return TaskRow(row.key.removesuffix(f":{row.group_id}"), step_labels.stage_label(job.stage, row.drums_kind),
                   status, job=job, drums_kind=row.drums_kind)


def nested_rows(phased: list[tuple[str, TaskRow]]) -> list[tuple[str, TaskRow, str]]:
    """The rows with their phase and their level (STEP_LEVEL, TRACKS_LEVEL or TRACK_LEVEL): the tracks of a step go
    indented under one row named after the step, so a step reads the same before and after it plans its tracks."""
    nested, parent_key, parent, tracks = [], "", None, []
    for phase, row in phased:
        if is_track_row(row):
            if step_parent_row(row).key != parent_key:
                parent = step_parent_row(row)
                tracks = []
                parent_key = parent.key
                nested.append((phase, parent, TRACKS_LEVEL))
            tracks.append(row)
            parent.tracks = tuple(tracks)
            nested.append((phase, row, TRACK_LEVEL))
        else:
            nested.append((phase, row, STEP_LEVEL))
            parent_key = ""
    for _phase, row, level in nested:
        if level == TRACKS_LEVEL:
            row.status = tracks_status(row)
    return nested


def tracks_status(parent: TaskRow) -> StepStatus:
    """The state of a step that works track by track in several waves (the notes of the parts come as their separations
    end): it runs while any of its tracks waits or is transcribing, however its last run ended."""
    if parent.status == StepStatus.DONE and any(track.status == StepStatus.PENDING for track in parent.tracks):
        return StepStatus.RUNNING
    return parent.status


class TaskStepRow(ToggleFrame):
    """A step in one line: glyph, name and, at the right, its time or state. The running one adds its thin bar and its
    detail under the name; a failed one, its error and a retry button. The row of a step that works track by track folds
    its tracks: folded, it says how many are done, which ones run and the progress of all of them together."""

    retry_requested = Signal(object)
    # (stage, choice) of an answer button of a held step.
    answer_requested = Signal(str, str)

    def __init__(self, row: TaskRow, level: str = STEP_LEVEL, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TaskRow")
        # A track goes indented under its step's row, without a description; the step's row leaves the error and
        # Retry to the track that failed.
        self.level = level
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        # As tall as its content asks, never squeezed: when the rows do not fit the dialog scrolls instead.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.row = row
        self.glyph = StatusGlyph(GLYPH_SIZE)
        self.label = WrappedLabel(row.label)
        self.label.setObjectName("TaskLabel")
        self.description = WrappedLabel()
        self.description.setObjectName("TaskDescription")
        self.description.setFont(theme.ui_font(theme.FONT_SIZE_CAPTION))
        self.meta = QLabel()
        self.meta.setObjectName("TaskMeta")
        self.meta.setFont(theme.tabular_font(theme.FONT_SIZE_SMALL, QFont.Weight.Normal))
        self.meta.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.retry_button = small_button(lambda: self.tr("Retry"), "ph.arrow-clockwise")
        self.retry_button.clicked.connect(lambda: self.retry_requested.emit(self.row.job))
        self.track = ProgressTrack(ROW_TRACK_HEIGHT)
        self.trail = WrappedLabel()
        self.trail.setObjectName("TaskDetail")
        self.trail.setFont(theme.ui_font(theme.FONT_SIZE_CAPTION))
        self.detail = WrappedLabel()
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
        top.addWidget(self.meta)
        top.addWidget(self.retry_button)
        self.answers_layout = QHBoxLayout()
        self.answers_layout.setContentsMargins(0, 2, 0, 0)
        self.answers_layout.setSpacing(theme.SPACE_2)
        self.answer_buttons: list[QPushButton] = []
        self._shown_answers: tuple[tuple[str, str], ...] = ()
        top.addWidget(self.caret)
        self.summary_count = make_label("TaskDetail", theme.tabular_font(theme.FONT_SIZE_CAPTION, QFont.Weight.Normal))
        self.summary_names = WrappedLabel()
        self.summary_names.setObjectName("TaskDetail")
        self.summary_names.setFont(theme.ui_font(theme.FONT_SIZE_CAPTION))
        self.summary_track = ProgressTrack(ROW_TRACK_HEIGHT)
        summary_line = QHBoxLayout()
        summary_line.setContentsMargins(0, 0, 0, 0)
        summary_line.setSpacing(theme.SPACE_2)
        summary_line.addWidget(self.summary_count)
        summary_line.addWidget(self.summary_names, 1)
        self.summary_box = QWidget()
        summary_layout = QVBoxLayout(self.summary_box)
        summary_layout.setContentsMargins(0, 0, 0, 0)
        summary_layout.setSpacing(2)
        summary_layout.addLayout(summary_line)
        summary_layout.addWidget(self.summary_track)
        self.summary_box.hide()
        below = QVBoxLayout()
        below.setContentsMargins(GLYPH_SIZE + theme.SPACE_2, 0, 0, 0)
        below.setSpacing(2)
        below.addWidget(self.description)
        below.addWidget(self.trail)
        below.addWidget(self.detail)
        below.addWidget(self.track)
        below.addWidget(self.summary_box)
        below.addWidget(self.error)
        below.addLayout(self.answers_layout)
        layout = QVBoxLayout(self)
        indent = GLYPH_SIZE + theme.SPACE_2 if level == TRACK_LEVEL else 0
        layout.setContentsMargins(theme.SPACE_2 + indent, ROW_PADDING, theme.SPACE_2, ROW_PADDING)
        layout.setSpacing(1)
        layout.addLayout(top)
        layout.addLayout(below)
        for widget in (self.error, self.retry_button, self.trail, self.detail, self.track):
            widget.hide()
        self.description.setVisible(False)

    def refresh(self, row: TaskRow, now: float) -> None:
        self.row = row
        description = "" if self.level == TRACK_LEVEL else stage_description(row_stage_keys(row), row.drums_kind)
        set_text(self.description, description)
        self.description.setVisible(bool(description))
        status = row.status
        is_running = status == StepStatus.RUNNING
        fraction = row.group.fraction if row.group is not None else None
        self.glyph.set_state(status, fraction if is_running else None)
        for widget in (self, self.label, self.meta):
            set_property(widget, "state", status.value)
        set_text(self.meta, meta_text(row, now))
        self.meta.setVisible(bool(self.meta.text()))
        if is_running:
            self.track.set_state(fraction)
        self.track.setVisible(is_running)
        trail = subject_trail(row.group) if is_running and row.group is not None else ""
        set_text(self.trail, trail)
        self.trail.setVisible(bool(trail))
        detail = running_detail(row, now) if is_running else finished_detail(row)
        set_text(self.detail, detail)
        self.detail.setVisible(bool(detail))
        is_failed = status == StepStatus.FAILED and self.level != TRACKS_LEVEL
        # The translated message of the error code; the raw text of the engine stays in the tooltip and the log.
        set_text(self.error, error_message(row.error) if is_failed else "")
        self.error.setToolTip(row.error.detail if is_failed else "")
        self.error.setVisible(is_failed and bool(row.error))
        self.retry_button.setVisible(is_failed)
        self._show_answers(row)

    def _show_answers(self, row: TaskRow) -> None:
        """The answer buttons of a held step, one per candidate (the row of a step that is not held has none)."""
        if row.answers == self._shown_answers:
            return
        self._shown_answers = row.answers
        for button in self.answer_buttons:
            self.answers_layout.removeWidget(button)
            button.deleteLater()
        self.answer_buttons = []
        stage = row.key.removeprefix("held:")
        for choice, text in row.answers:
            button = small_button(text)
            button.clicked.connect(lambda _checked=False, choice=choice: self.answer_requested.emit(stage, choice))
            self.answers_layout.addWidget(button)
            self.answer_buttons.append(button)
        self.answers_layout.addStretch(1)


    def refresh_summary(self, tracks: list[TaskRow]) -> None:
        """The line of a folded step that works track by track (hidden while its tracks show)."""
        summary = summarize_tracks(tracks)
        names = ", ".join(summary.running_names)
        set_text(self.summary_count, self.tr("{done} of %n tracks done", None, summary.total).format(
            done=summary.done))
        set_text(self.summary_names, names)
        self.summary_names.setVisible(bool(names))
        is_running = self.row.status == StepStatus.RUNNING
        if is_running:
            self.summary_track.set_state(summary.fraction)
        self.summary_track.setVisible(is_running)
        is_summarized = self.is_toggleable and not self.is_expanded
        self.summary_box.setVisible(is_summarized)
        # The summary carries the bar of all the tracks together, so the step's own bar is not shown twice.
        self.track.setVisible(is_running and not is_summarized)


class RowsHost(QWidget):
    """The widget the step list scrolls: its hints are the height its rows really take at its current width. A wrapped
    label's own hint is taller (it is measured for a squarer shape), and a scroll area that trusts it keeps a band of
    empty space under the last row, scrolled to when the stages fold."""

    def sizeHint(self) -> QSize:
        layout = self.layout()
        if layout is None:
            return super().sizeHint()
        width = max(self.width(), layout.minimumSize().width())
        return QSize(width, layout.totalHeightForWidth(width))

    def minimumSizeHint(self) -> QSize:
        layout = self.layout()
        if layout is None:
            return super().minimumSizeHint()
        return QSize(layout.minimumSize().width(), layout.totalHeightForWidth(max(self.width(),
                                                                                  layout.minimumSize().width())))


class FittingScrollArea(QScrollArea):
    """Asks for the whole height of its rows (a plain QScrollArea caps its hint at 24 lines), so the dialog grows to
    show every step; its scroll bar only appears when the screen is too short for them."""

    def sizeHint(self) -> QSize:
        widget = self.widget()
        frame = 2 * self.frameWidth()
        content = widget.sizeHint() if widget is not None else QSize()
        return QSize(content.width() + frame, content.height() + frame)


@dataclass
class RowEntry:
    """A step row of the dialog with where it sits: its phase and, for a track, the key of the step it belongs to."""

    phase: str
    level: str
    widget: TaskStepRow
    parent_key: str = ""


class TaskProgressDialog(QDialog):
    """The final button depends on the action (open the work, see the score, save the export or close): it does what the
    session offers (`TaskSession.finish`) and closes the dialog."""

    def __init__(self, session: TaskSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self.setObjectName("TaskDialog")
        self.setModal(False)
        self.setMinimumWidth(MINIMUM_WIDTH)
        self.title_label = WrappedLabel()
        self.title_label.setObjectName("TaskTitle")
        self.work_label = WrappedLabel()
        self.work_label.setObjectName("TaskWork")
        self.overall = ProgressTrack(OVERALL_TRACK_HEIGHT)
        self.counter_label = make_label("TaskCounter", theme.tabular_font(theme.FONT_SIZE_SMALL, QFont.Weight.Normal))
        self.remaining_label = make_label("TaskCounter",
                                          theme.tabular_font(theme.FONT_SIZE_SMALL, QFont.Weight.Normal))
        self.remaining_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.rows_host = RowsHost()
        self.rows_host.setObjectName("TaskRows")
        self.rows_layout = QVBoxLayout(self.rows_host)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(1)
        self.rows_layout.addStretch(1)
        self.scroll = FittingScrollArea()
        self.scroll.setObjectName("TaskScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.rows_host)
        self.rows_host.installEventFilter(self)
        # `actionTriggered` only comes from the user (wheel, bar, keys), never from the dialog's own scrolling.
        self.scroll.verticalScrollBar().actionTriggered.connect(self._on_scrolled_by_user)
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
        counters = QHBoxLayout()
        counters.setContentsMargins(0, 0, 0, 0)
        counters.setSpacing(theme.SPACE_3)
        counters.addWidget(self.counter_label)
        counters.addStretch(1)
        counters.addWidget(self.remaining_label)
        header = QVBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(theme.SPACE_1)
        header.addWidget(self.title_label)
        header.addWidget(self.work_label)
        header.addSpacing(theme.SPACE_2)
        header.addWidget(self.overall)
        header.addLayout(counters)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_3)
        layout.addLayout(header)
        layout.addWidget(self.scroll, 1)
        layout.addWidget(self.status_label)
        layout.addLayout(buttons)
        self.row_keys: list[str] = []
        self.step_rows: list[TaskStepRow] = []
        self.phase_headers: list[PhaseHeader] = []
        self._widgets: list[QWidget] = []
        self._top_level: list[QWidget] = []
        self._entries: list[RowEntry] = []
        self._headers_by_phase: dict[str, PhaseHeader] = {}
        # What the user chose (True is open); it overrides what the dialog decides on its own.
        self._step_choice: dict[str, bool] = {}
        self._phase_choice: dict[str, bool] = {}
        self._failed_tracks: set[str] = set()
        self._fitted_hint = QSize()
        self._is_scrolled_by_user = False
        self._work_file_stamp: tuple[str, int] | None = None
        self._work_title = ""
        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_MILLISECONDS)
        self._timer.timeout.connect(self.refresh)
        session.changed.connect(self.refresh)
        on_language_change(self, self._retranslate)
        self.resize(DEFAULT_WIDTH, self.height())
        self.refresh()
        self._fit_to_screen()

    def _retranslate(self) -> None:
        """When the language changes the rows (step names and retry buttons) are rebuilt with the new texts."""
        self.row_keys = []
        self.refresh()

    def retry_failed(self) -> None:
        failed = self.session.failed_row()
        if failed is not None:
            self.session.retry(failed.job)

    def finish_task(self) -> None:
        self.session.finish()
        self.close()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._fitted_hint = QSize()
        self.refresh()
        self._fit_to_screen()
        self._focus_default_button()

    def _focus_default_button(self) -> None:
        """The keyboard starts on the dialog's main action, never on a stage row (the rows are reached with Tab)."""
        buttons = (self.final_button, self.retry_button, self.close_button, self.background_button)
        button = next((button for button in buttons if button.isDefault() and button.isVisibleTo(self)), None)
        if button is None:
            button = next((button for button in buttons if button.isVisibleTo(self)), None)
        if button is not None and button.isEnabled():
            button.setFocus(Qt.FocusReason.OtherFocusReason)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """The rows changed their size (one more, a running or failed row that grew): once laid out, the dialog fits
        them again."""
        if watched is self.rows_host and event.type() == QEvent.Type.LayoutRequest:
            QTimer.singleShot(0, self, self._on_rows_laid_out)
        return super().eventFilter(watched, event)

    def _on_rows_laid_out(self) -> None:
        self._fit_to_screen()
        self._scroll_to_running()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._timer.stop()

    def available_area(self) -> QRect:
        """The part of the dialog's screen not taken by panels."""
        screen = self.screen() or QGuiApplication.primaryScreen()
        return screen.availableGeometry()

    def refresh(self) -> None:
        """Rebuilds the rows only if the step list changed; otherwise it only reassigns what changed."""
        session = self.session
        now = time.monotonic()
        phased = nested_rows(phased_rows(session.rows()))
        rows = [row for _phase, row, _level in phased]
        keys = [row.key for row in rows]
        if keys != self.row_keys:
            self._rebuild(phased)
            self.row_keys = keys
        for widget, row in zip(self.step_rows, rows, strict=False):
            widget.refresh(row, now)
        self._refresh_sections()
        # A step that works track by track counts once, as its own row.
        steps = [row for _phase, row, level in phased if level != TRACK_LEVEL]
        self._refresh_header(steps, now)
        self._refresh_footer(steps)
        QTimer.singleShot(0, self, self._scroll_to_running)
        should_tick = self.isVisible() and session.is_active
        if should_tick and not self._timer.isActive():
            self._timer.start()
        elif not should_tick and self._timer.isActive():
            self._timer.stop()

    def _rebuild(self, phased: list[tuple[str, TaskRow, str]]) -> None:
        """Every step in its own row; when they span more than one phase, each phase opens with its header."""
        for widget in self._top_level:
            self.rows_layout.removeWidget(widget)
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        self._widgets, self.step_rows, self.phase_headers, self._top_level = [], [], [], []
        self._entries, self._headers_by_phase = [], {}
        has_headers = len({phase for phase, _row, _level in phased if phase}) > 1
        self.rows_layout.setSpacing(theme.SPACE_1 if has_headers else 1)
        previous = None
        group: StageGroup | None = None
        for phase, row, level in phased:
            if has_headers and phase and phase != previous:
                header = PhaseHeader()
                header.toggle_requested.connect(lambda phase=phase: self._toggle_phase(phase))
                header.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
                group = StageGroup(header)
                self.phase_headers.append(header)
                self._headers_by_phase[phase] = header
                self._widgets.append(header)
                self._top_level.append(group)
                self.rows_layout.insertWidget(len(self._top_level) - 1, group)
            previous = phase
            widget = TaskStepRow(row, level)
            widget.retry_requested.connect(self.session.retry)
            widget.answer_requested.connect(self.session.answer_held)
            if level == TRACKS_LEVEL:
                widget.toggle_requested.connect(lambda key=row.key: self._toggle_step(key))
            self.step_rows.append(widget)
            self._widgets.append(widget)
            self._entries.append(RowEntry(phase if has_headers else "", level, widget,
                                          step_parent_row(row).key if level == TRACK_LEVEL else ""))
            if group is not None and has_headers:
                group.body_layout.addWidget(widget)
            else:
                self._top_level.append(widget)
                self.rows_layout.insertWidget(len(self._top_level) - 1, widget)

    def _toggle_step(self, key: str) -> None:
        self._step_choice[key] = not self._is_step_open(key)
        self._refresh_sections()

    def _toggle_phase(self, phase: str) -> None:
        self._phase_choice[phase] = not self._is_phase_open(phase)
        self._refresh_sections()

    def _is_step_open(self, key: str) -> bool:
        return self._step_choice.get(key, False)

    def _phase_rows(self, phase: str) -> list[TaskRow]:
        """The steps of a phase (a step that works track by track counts once)."""
        return [entry.widget.row for entry in self._entries if entry.phase == phase and entry.level != TRACK_LEVEL]

    def _is_phase_open(self, phase: str) -> bool:
        """Without headers everything shows; otherwise the rule of `is_stage_open`."""
        return not self._headers_by_phase or is_stage_open(self._phase_rows(phase), self._phase_choice.get(phase))

    def _decide_folds(self) -> None:
        """A step whose track fails opens by itself (once)."""
        tracks: dict[str, list[TaskRow]] = {}
        for entry in self._entries:
            if entry.level == TRACK_LEVEL:
                tracks.setdefault(entry.parent_key, []).append(entry.widget.row)
        for key, rows in tracks.items():
            failed = {row.key for row in rows if row.status == StepStatus.FAILED}
            if failed - self._failed_tracks:
                self._step_choice[key] = True
            self._failed_tracks |= failed

    def _refresh_sections(self) -> None:
        """Brings the folding controls, the summaries and the visibility of every row up to date."""
        self._decide_folds()
        now = time.monotonic()
        tracks: dict[str, list[TaskRow]] = {}
        for entry in self._entries:
            if entry.level == TRACK_LEVEL:
                tracks.setdefault(entry.parent_key, []).append(entry.widget.row)
        for entry in self._entries:
            if entry.level == TRACKS_LEVEL:
                row = entry.widget.row
                is_open = self._is_step_open(row.key)
                entry.widget.show_toggle(True, is_open, self.tr("Expand {name}").format(name=row.label),
                                         self.tr("Collapse {name}").format(name=row.label))
                entry.widget.refresh_summary(tracks.get(row.key, []))
        for phase, header in self._headers_by_phase.items():
            rows = self._phase_rows(phase)
            name = step_labels.stage_group_label(phase)
            is_done, is_open = is_stage_done(rows), self._is_phase_open(phase)
            duration = stage_duration(rows) if is_done else None
            header.set_content(name, self._stage_summary(rows, tracks, is_open, now),
                               format_clock(duration) if duration is not None else "", stage_status(rows))
            header.show_toggle(True, is_open, self.tr("Expand {name}").format(name=name),
                               self.tr("Collapse {name}").format(name=name))
        for entry in self._entries:
            is_visible = self._is_phase_open(entry.phase)
            if is_visible and entry.level == TRACK_LEVEL:
                is_visible = self._is_step_open(entry.parent_key) or entry.widget.row.status == StepStatus.FAILED
            entry.widget.setVisible(is_visible)

    def _stage_summary(self, rows: list[TaskRow], tracks: dict[str, list[TaskRow]], is_open: bool, now: float) -> str:
        """What a stage header says beside its name: how many steps are done or, folded with a step running, that step's
        percentage and time left, so nothing important hides."""
        if is_stage_done(rows):
            return self.tr("%n steps done", None, len(rows))
        running = next((row for row in rows if row.status == StepStatus.RUNNING), None)
        if not is_open and running is not None:
            fraction = running.group.fraction if running.group is not None else None
            if fraction is None and running.key in tracks:
                fraction = summarize_tracks(tracks[running.key]).fraction
            remaining = format_remaining(running.group.remaining_at(now)) if running.group is not None else ""
            progress = "  \u00b7  ".join(part for part in (format_percent(fraction) if fraction is not None else "",
                                                           remaining) if part)
            if progress:
                return progress
        done = sum(row.status in FINISHED_STEP_STATUSES for row in rows)
        return self.tr("{done} of %n steps", None, len(rows)).format(done=done)

    def _fit_to_screen(self) -> None:
        """Grows (or shrinks) the dialog to the height its rows ask for whenever that changes, never taller than a share
        of the available area of its screen (`dialog_height_limit`): the header and the footer stay and the step list
        scrolls in between. The width the user chose is kept unless the content needs more."""
        self.scroll.updateGeometry()
        self.layout().activate()
        hint = self.sizeHint()
        if hint == self._fitted_hint:
            return
        self._fitted_hint = hint
        area = self.available_area()
        frame_height = self.frameGeometry().height() - self.geometry().height() if self.isVisible() else 0
        limit = dialog_height_limit(area.height(), frame_height)
        self.setMaximumHeight(max(limit, self.minimumSizeHint().height()))
        size = QSize(min(max(self.width(), hint.width()), area.width()), min(hint.height(), self.maximumHeight()))
        if not self.isVisible():
            self.resize(size)
            return
        geometry = clamp_to_screen(QRect(self.geometry().topLeft(), size),
                                   area.adjusted(0, 0, 0, -frame_height), self.minimumSize())
        self.setGeometry(geometry)

    def _running_widget(self) -> TaskStepRow | None:
        """The row of the step that runs now (the last one shown if several do): a folded step stands for its tracks."""
        shown = [entry.widget for entry in self._entries
                 if entry.widget.row.status == StepStatus.RUNNING and not entry.widget.isHidden()]
        return shown[-1] if shown else None

    def _on_scrolled_by_user(self, _action: int) -> None:
        """Once the user scrolls, the dialog stops following the running step until it is in view again."""
        self._is_scrolled_by_user = True
        QTimer.singleShot(0, self, self._release_scroll_if_running_in_view)

    def _release_scroll_if_running_in_view(self) -> None:
        running = self._running_widget()
        if running is None:
            return
        viewport = self.scroll.viewport()
        if viewport.rect().contains(QRect(running.mapTo(viewport, QPoint(0, 0)), running.size())):
            self._is_scrolled_by_user = False

    def _scroll_to_running(self) -> None:
        """Keeps the running step in view while the rows do not fit, unless the user scrolled by hand."""
        if self._is_scrolled_by_user or self.scroll.verticalScrollBar().maximum() <= 0:
            return
        running = self._running_widget()
        if running is not None:
            self.scroll.ensureWidgetVisible(running, 0, theme.SPACE_2)

    def _known_work_title(self) -> str:
        """The title fetch saved in work.json, read again only when that file changes (the session keeps its source as
        title until an import without a name becomes a project)."""
        paths = WorkPaths(self.session.root)
        try:
            stamp = (str(paths.work_file), paths.work_file.stat().st_mtime_ns)
        except FileNotFoundError:
            return ""
        except OSError as error:
            logger.warning("Could not read the title of %s: %s", paths.work_file, error)
            return ""
        if stamp != self._work_file_stamp:
            self._work_file_stamp = stamp
            try:
                self._work_title = str(read_work_document(paths).get("title") or "")
            except CodedError as error:
                logger.warning("Could not read the title of %s: %s", paths.work_file, error)
                self._work_title = ""
        return self._work_title

    def _refresh_header(self, rows: list[TaskRow], now: float) -> None:
        session = self.session
        set_text(self.title_label, session.heading_text)
        known_title = self._known_work_title() if is_source_title(session.title) else ""
        set_text(self.work_label, work_heading(session.title, known_title)[0])
        finished, total = session.counts(rows)
        counter = self.tr("{done} of %n steps", None, total).format(done=finished)
        elapsed = session.elapsed(now)
        set_text(self.counter_label, counter if elapsed is None else f"{counter}  ·  {format_clock(elapsed)}")
        remaining = format_remaining(session.remaining(now))
        set_text(self.remaining_label, remaining)
        self.remaining_label.setVisible(bool(remaining))
        self.setWindowTitle(session.heading_text)
        if has_failed_row(rows):
            self.overall.set_state(session.overall_fraction(), "danger")
        elif session.is_active:
            self.overall.set_state(session.overall_fraction())
        elif session.is_blocked:
            self.overall.set_state(session.overall_fraction(), "muted")
        else:
            self.overall.set_state(1.0, "success")

    def _refresh_footer(self, rows: list[TaskRow]) -> None:
        session = self.session
        is_active, has_failure = session.is_active, has_failed_row(rows)
        finished, total = session.counts(rows)
        if has_failure:
            text, tone = self.tr("Something failed. Retry the step or close this window."), "danger"
            if session.has_final_action and session.can_finish:
                text = self.tr("Something failed. Retry the step or open the work as it is.")
        elif not is_active and any(row.status == StepStatus.WAITING for row in rows):
            text, tone = self.tr("Everything else is done. Answer the question to split the drums."), ""
        elif is_active and total > finished:
            text, tone = self.tr("Not finished yet: %n steps left. You can keep using the app while they run in the "
                                 "background.", None, total - finished), ""
        elif is_active:
            text, tone = self.tr("Working. You can keep using the app: the jobs run in the background."), ""
        elif session.is_blocked:
            text, tone = self.tr("The task was cancelled."), ""
        else:
            text, tone = self.tr("Finished: every step is done."), "success"
        set_text(self.status_label, text)
        set_property(self.status_label, "tone", tone)
        has_final = session.has_final_action
        is_final = not is_active and not has_failure and session.can_finish
        self.background_button.setVisible(is_active)
        self.close_button.setVisible(not is_active)
        self.retry_button.setVisible(has_failure)
        self.final_button.setVisible(has_final and (session.can_finish or not has_failure))
        self.final_button.setEnabled(session.can_finish)
        set_property(self.final_button, "variant", "primary" if is_final and has_final else "")
        set_property(self.retry_button, "variant", "primary" if has_failure else "")
        set_property(self.close_button, "variant", "primary" if is_final and not has_final else "")
        self.final_button.setDefault(is_final and has_final)
        self.retry_button.setDefault(has_failure)
        self.close_button.setDefault(is_final and not has_final)

    def closeEvent(self, event) -> None:
        self._timer.stop()
        super().closeEvent(event)
