"""The steps of the open work in the Work panel: each pipeline step with its state (done, when and with which engine;
missing; on demand; outdated) and a Do or Redo button that queues it (docs/app.md, "Work panel")."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from zapada.app.tasks.pipeline_view import STAGE_ICONS, format_when
from zapada.app.tasks.step_labels import (
    stage_description,
    stage_group_label,
    stage_label,
    stages_by_group,
    step_improvement,
)
from zapada.app.ui import theme
from zapada.app.ui.icons import solid_icon
from zapada.app.ui.live_text import on_language_change, translate
from zapada.progress import CPU_DEVICE, GPU_DEVICE
from zapada.works.pipeline import OUTDATED_FORMAT, OUTDATED_LYRICS_LANGUAGE, OUTDATED_TRACK_INSTRUMENT, StageStatus
from zapada.works.step_versions import OUTDATED_STEP_VERSION, StepReport

MISSING_ICON = ("ph.circle-dashed", theme.TEXT_FAINT)
QUEUED_ICON = ("ph.hourglass", theme.TEXT_MUTED)
ICON_SIZE = 16


def status_text(report: StepReport, is_active: bool) -> str:
    """One line with the state of a step: what it is doing now, when it was made and with which engine, or why it is
    outdated. A step made on demand (the score) that was never asked for is not missing: it says so."""
    if is_active:
        return translate("StepsSection", "In the queue or running")
    if report.status == StageStatus.MISSING:
        return translate("StepsSection", "On demand") if report.is_on_demand else translate("StepsSection", "Missing")
    when = format_when(report.produced_at) if report.produced_at else ""
    if report.status == StageStatus.DONE:
        return done_text(report, when)
    if report.outdated_reason == OUTDATED_LYRICS_LANGUAGE:
        return translate("StepsSection", "Outdated: the lyrics language changed")
    if report.outdated_reason == OUTDATED_TRACK_INSTRUMENT:
        return translate("StepsSection", "Outdated: a track was renamed to an instrument of another kind")
    if report.outdated_reason == OUTDATED_FORMAT:
        return translate("StepsSection", "Outdated: made {when} by an older version of the app").format(when=when)
    if report.outdated_reason == OUTDATED_STEP_VERSION:
        if report.engine:
            return translate("StepsSection", "Outdated: made {when} with {engine}").format(
                when=when, engine=report.engine)
        return translate("StepsSection", "Outdated: made {when}").format(when=when)
    return translate("StepsSection", "Outdated: its input changed after it was made")


def done_text(report: StepReport, when: str) -> str:
    """When a done step was made, with which engine and on which processor (whole sentences, each one translated)."""
    devices = set(report.devices)
    if report.engine:
        if devices == {GPU_DEVICE, CPU_DEVICE}:
            text = translate("StepsSection", "Done {when} with {engine} on GPU and CPU")
        elif devices == {GPU_DEVICE}:
            text = translate("StepsSection", "Done {when} with {engine} on GPU")
        elif devices == {CPU_DEVICE}:
            text = translate("StepsSection", "Done {when} with {engine} on CPU")
        else:
            text = translate("StepsSection", "Done {when} with {engine}")
        return text.format(when=when, engine=report.engine)
    if devices == {GPU_DEVICE, CPU_DEVICE}:
        text = translate("StepsSection", "Done {when} on GPU and CPU")
    elif devices == {GPU_DEVICE}:
        text = translate("StepsSection", "Done {when} on GPU")
    elif devices == {CPU_DEVICE}:
        text = translate("StepsSection", "Done {when} on CPU")
    else:
        text = translate("StepsSection", "Done {when}")
    return text.format(when=when)


def status_icon(report: StepReport, is_active: bool) -> tuple[str, object]:
    if is_active:
        return QUEUED_ICON
    return MISSING_ICON if report.status == StageStatus.MISSING else STAGE_ICONS[report.status]


class StepRow(QWidget):
    """A step: the icon of its state, its name, a line with its state and the button that runs it."""

    run_requested = Signal(str)

    def __init__(self, report: StepReport, is_active: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.stage = report.stage
        self.setObjectName(f"StepRow-{report.stage}")
        self._report, self._is_active = report, is_active
        self.icon_label = QLabel()
        self.icon_label.setFixedSize(ICON_SIZE, ICON_SIZE)
        self.name_label = QLabel(stage_label(report.stage, report.drums_kind))
        self.name_label.setWordWrap(True)
        self.description_label = QLabel(stage_description(report.stage, report.drums_kind))
        self.description_label.setObjectName("Caption")
        self.description_label.setWordWrap(True)
        self.status_label = QLabel()
        self.status_label.setObjectName("Caption")
        self.status_label.setWordWrap(True)
        self.button = QPushButton()
        self.button.setProperty("size", "small")
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(lambda: self.run_requested.emit(self.stage))
        texts = QVBoxLayout()
        texts.setContentsMargins(0, 0, 0, 0)
        texts.setSpacing(0)
        texts.addWidget(self.name_label)
        texts.addWidget(self.description_label)
        texts.addWidget(self.status_label)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_1, 0, theme.SPACE_1)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(texts, 1)
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignTop)
        self._render()
        on_language_change(self, self._render)

    def update_report(self, report: StepReport, is_active: bool) -> None:
        self._report, self._is_active = report, is_active
        self._render()

    def _render(self) -> None:
        report, is_active = self._report, self._is_active
        name, color = status_icon(report, is_active)
        self.icon_label.setPixmap(solid_icon(name, color).pixmap(QSize(ICON_SIZE, ICON_SIZE)))
        self.name_label.setText(stage_label(self.stage, report.drums_kind))
        self.description_label.setText(stage_description(self.stage, report.drums_kind))
        self.status_label.setText(status_text(report, is_active))
        improvement = step_improvement(self.stage)
        self.status_label.setToolTip(improvement if report.status == StageStatus.OUTDATED else "")
        is_missing = report.status == StageStatus.MISSING
        self.button.setText(translate("StepsSection", "Do") if is_missing else translate("StepsSection", "Redo"))
        self.button.setToolTip(
            translate("StepsSection", "Runs this step") if is_missing else
            translate("StepsSection", "Runs this step again; what it replaces is copied to the backups folder first"))
        self.button.setEnabled(not is_active)


class StepsSection(QWidget):
    """The list of steps; `set_steps` follows the disk and the queue."""

    run_step_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.rows: dict[str, StepRow] = {}
        self.group_headers: dict[str, QLabel] = {}
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

    def set_steps(self, reports: list[StepReport], active_stages: set[str]) -> None:
        """Shows these steps under their groups; rows are kept while the list of steps is the same, so a refresh does
        not take the focus from a button."""
        by_stage = {report.stage: report for report in reports}
        grouped = stages_by_group(list(by_stage))
        if list(self.rows) != [stage for _, members in grouped for stage in members]:
            self._rebuild(grouped, by_stage)
        for stage, row in self.rows.items():
            row.update_report(by_stage[stage], stage in active_stages)

    def _rebuild(self, grouped: list[tuple[str, list[str]]], by_stage: dict[str, StepReport]) -> None:
        for widget in (*self.rows.values(), *self.group_headers.values()):
            self._layout.removeWidget(widget)
            widget.deleteLater()
        self.rows, self.group_headers = {}, {}
        for group, stages in grouped:
            header = QLabel(stage_group_label(group))
            header.setObjectName("SectionTitle")
            header.setContentsMargins(0, theme.SPACE_2, 0, 0)
            on_language_change(header, lambda header=header, group=group: header.setText(stage_group_label(group)))
            self._layout.addWidget(header)
            self.group_headers[group] = header
            for stage in stages:
                row = StepRow(by_stage[stage], False, self)
                row.run_requested.connect(self.run_step_requested)
                self._layout.addWidget(row)
                self.rows[stage] = row
