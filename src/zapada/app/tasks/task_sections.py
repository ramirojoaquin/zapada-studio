"""Pieces that keep the progress dialog short: the rows that can fold (a stage that is done, a step that works track
by track), the summary line a folded step leaves, and the height the dialog may take on its screen."""
from __future__ import annotations

import re
from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from zapada.app.tasks.jobs import FINISHED_STEP_STATUSES, StepStatus
from zapada.app.tasks.progress_track import StatusGlyph
from zapada.app.tasks.task_session import TaskRow
from zapada.app.ui import theme
from zapada.app.ui.controls import set_text
from zapada.app.ui.expand_caret import ExpandCaret
from zapada.app.ui.live_text import Text

# The share of the screen's available height the dialog may take: the rest is for the window frame and the breathing
# room around it.
SCREEN_SHARE = 0.85
PHASE_GLYPH_SIZE = 16
# How far the steps of a stage sit in from the header's edge.
STAGE_INDENT = theme.SPACE_3
BREAK_AFTER = re.compile(r"([/?&=_.\-])")
ZERO_WIDTH_SPACE = "\u200b"
TOGGLE_KEYS = (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter)


def dialog_height_limit(available_height: int, frame_height: int) -> int:
    """The tallest the dialog's client area may be: a share of the available screen height, minus the window frame."""
    return max(int(available_height * SCREEN_SHARE) - frame_height, 0)


def is_stage_done(rows: list[TaskRow]) -> bool:
    """A stage (a phase of the dialog) is done when it has steps and every one of them is done or skipped."""
    return bool(rows) and all(row.status in FINISHED_STEP_STATUSES for row in rows)


def stage_status(rows: list[TaskRow]) -> StepStatus:
    """The status a stage header shows: a failure first, then what runs, then a held question; all steps finished is
    done, some finished with the rest not started yet counts as running, and nothing started is pending."""
    statuses = {row.status for row in rows}
    for status in (StepStatus.FAILED, StepStatus.RUNNING, StepStatus.WAITING):
        if status in statuses:
            return status
    if is_stage_done(rows):
        return StepStatus.DONE
    if statuses & set(FINISHED_STEP_STATUSES):
        return StepStatus.RUNNING
    return StepStatus.CANCELLED if StepStatus.CANCELLED in statuses else StepStatus.PENDING


def is_stage_open(rows: list[TaskRow], user_choice: bool | None) -> bool:
    """What the user chose by hand (open or folded) wins at any moment, until the dialog closes. Without a choice a
    stage that is not done (running, waiting for an answer, failed or still to come) is open and a done one folded."""
    if user_choice is not None:
        return user_choice
    return not is_stage_done(rows)


@dataclass(frozen=True)
class TracksSummary:
    """What a folded step that works track by track says about its tracks."""

    done: int
    total: int
    running_names: tuple[str, ...]
    fraction: float


def summarize_tracks(tracks: list[TaskRow]) -> TracksSummary:
    """How many tracks are done, which ones are running and the progress of all of them together (a finished track
    counts whole, one that knows its progress by its fraction)."""
    progress = [1.0 if track.status in FINISHED_STEP_STATUSES else
                (track.group.fraction or 0.0) if track.group is not None else 0.0 for track in tracks]
    return TracksSummary(
        sum(track.status in FINISHED_STEP_STATUSES for track in tracks), len(tracks),
        tuple(track.label for track in tracks if track.status == StepStatus.RUNNING),
        sum(progress) / len(tracks) if tracks else 0.0)


def row_span(row: TaskRow) -> tuple[float, float] | None:
    """(start, end) of a finished row on the clock of the jobs, or None if it never ran."""
    source = row.group if row.group is not None else row.job
    if source is None or source.started_at is None or source.finished_at is None:
        return None
    return source.started_at, source.finished_at


def stage_duration(rows: list[TaskRow]) -> float | None:
    """From the first start to the last end of the steps of a stage (they can run side by side), or None if none ran."""
    spans = [span for row in rows if (span := row_span(row)) is not None]
    return max(end for _start, end in spans) - min(start for start, _end in spans) if spans else None


class WrappedLabel(QLabel):
    """A label that never elides: its text wraps to as many lines as it needs at the width the layout gives it, and a
    long run without spaces (an address, a path) may break after its separators. `text()` returns the text as set."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._plain_text = ""
        self.setWordWrap(True)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(40)
        self.setText(text)

    def setText(self, text: str) -> None:
        self._plain_text = text
        super().setText(BREAK_AFTER.sub(r"\1" + ZERO_WIDTH_SPACE, text))

    def text(self) -> str:
        return self._plain_text


class ToggleFrame(QFrame):
    """A row that folds: a caret at its right end, a click on the row or its caret, or Space and Enter on the focused
    row, ask to toggle it. The owner decides what folds and calls `show_toggle` with the state."""

    toggle_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.caret = ExpandCaret("", parent=self)
        self.caret.clicked.connect(self.toggle_requested)
        policy = self.caret.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.caret.setSizePolicy(policy)
        self.caret.hide()
        self.toggle_text = ""
        self.is_toggleable = False
        self.is_expanded = False

    def show_toggle(self, is_toggleable: bool, is_expanded: bool, expand_text: Text, collapse_text: Text) -> None:
        """Whether the row folds, whether it is open and what each of the two actions says (its name for a screen
        reader and its tooltip)."""
        self.is_toggleable, self.is_expanded = is_toggleable, is_expanded
        self.toggle_text = str(collapse_text if is_expanded else expand_text)
        self.caret.setVisible(is_toggleable)
        self.caret.setChecked(is_expanded)
        self.caret.setToolTip(self.toggle_text)
        self.caret.setAccessibleName(self.toggle_text)
        self.setAccessibleName(self.toggle_text if is_toggleable else "")
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus if is_toggleable else Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor if is_toggleable else Qt.CursorShape.ArrowCursor)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self.is_toggleable and event.button() == Qt.MouseButton.LeftButton:
            self.toggle_requested.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self.is_toggleable and event.key() in TOGGLE_KEYS and not event.isAutoRepeat():
            self.toggle_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)



class PhaseHeader(ToggleFrame):
    """The header of a stage (Prepare, Separate, Listen, Transcribe), a full-width row that folds the stage at any
    moment: the icon of how the stage stands at the left, its name, a short summary ("2 of 4 steps", or the progress of
    the running step while folded), the time it took and the caret, always visible, at the right."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TaskPhaseHeader")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.glyph = StatusGlyph(PHASE_GLYPH_SIZE)
        self.title = WrappedLabel()
        self.title.setObjectName("TaskPhase")
        self.title.setFont(theme.ui_font(theme.FONT_SIZE_SMALL, QFont.Weight.DemiBold))
        self.summary = QLabel()
        self.summary.setObjectName("TaskMeta")
        self.summary.setFont(theme.tabular_font(theme.FONT_SIZE_SMALL, QFont.Weight.Normal))
        self.meta = QLabel()
        self.meta.setObjectName("TaskMeta")
        self.meta.setFont(theme.tabular_font(theme.FONT_SIZE_SMALL, QFont.Weight.Normal))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_2, theme.SPACE_1, theme.SPACE_2, theme.SPACE_1)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.glyph)
        layout.addWidget(self.title, 1)
        layout.addWidget(self.summary)
        layout.addWidget(self.meta)
        layout.addWidget(self.caret)

    def text(self) -> str:
        return self.title.text()

    def set_content(self, title: str, summary: str, duration: str, status: StepStatus = StepStatus.PENDING) -> None:
        self.glyph.set_state(status)
        set_text(self.title, title)
        set_text(self.summary, summary)
        self.summary.setVisible(bool(summary))
        set_text(self.meta, duration)
        self.meta.setVisible(bool(duration))


class StageGroup(QFrame):
    """A stage as one visible unit: a panel with its header on top and its steps indented under it."""

    def __init__(self, header: PhaseHeader, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TaskStage")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.header = header
        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(STAGE_INDENT, 0, 0, 0)
        self.body_layout.setSpacing(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_1, theme.SPACE_1, theme.SPACE_1, theme.SPACE_1)
        layout.setSpacing(1)
        layout.addWidget(header)
        layout.addWidget(self.body)
