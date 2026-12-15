"""Dialog of the Reprocess notice: the steps that leave the work up to date (those made by an older version, with one
line on what the current version does better, and those outdated, missing or depending on a step that is redone), to
pick all or some."""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QLabel, QVBoxLayout, QWidget

from zapada.app.tasks.step_labels import (
    stage_description,
    stage_group_label,
    stage_label,
    stages_by_group,
    step_improvement,
)
from zapada.app.ui import theme
from zapada.app.ui.content_height import ContentHeight
from zapada.app.ui.live_text import bind_call, translate

CONTEXT = "ReprocessDialog"


class ReprocessDialog(QDialog):
    """A check per step (all checked); `chosen_stages()` keeps the order they were given in. The steps in `improved`
    were made by an older version and show what the current one does better."""

    def __init__(self, stages: list[str], improved: set[str] | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ReprocessDialog")
        self.setMinimumWidth(460)
        bind_call(self, lambda: self.setWindowTitle(translate(CONTEXT, "Reprocess")))
        heading = QLabel(translate(CONTEXT, "Choose the steps to reprocess"))
        heading.setObjectName("Title")
        hint = QLabel(translate(
            CONTEXT, "These steps bring the work up to date: those made by an older version and those that depend on "
                     "them or are missing. Reprocessing replaces their result; the previous one is copied to the "
                     "backups folder first."))
        hint.setObjectName("Caption")
        hint.setWordWrap(True)
        self.checks: dict[str, QCheckBox] = {stage: self._make_check(stage) for stage in stages}
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(heading)
        layout.addWidget(hint)
        for group, members in stages_by_group(stages):
            header = QLabel(stage_group_label(group))
            header.setObjectName("SectionTitle")
            layout.addWidget(header)
            for stage in members:
                layout.addWidget(self.checks[stage])
                improvement = step_improvement(stage) if improved is None or stage in improved else ""
                lines = QLabel("\n".join(filter(None, (stage_description(stage), improvement))))
                lines.setObjectName("Caption")
                lines.setWordWrap(True)
                lines.setContentsMargins(theme.SPACE_6, 0, 0, 0)
                layout.addWidget(lines)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.accept_button = self.buttons.addButton(translate(CONTEXT, "Reprocess"),
                                                    QDialogButtonBox.ButtonRole.AcceptRole)
        self.accept_button.setObjectName("ReprocessAccept")
        self.accept_button.setProperty("variant", "primary")
        layout.addWidget(self.buttons)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.content_height = ContentHeight(self)

    def _make_check(self, stage: str) -> QCheckBox:
        check = QCheckBox(stage_label(stage))
        check.setObjectName(f"ReprocessCheck-{stage}")
        check.setChecked(True)
        check.toggled.connect(self._update_accept)
        return check

    def chosen_stages(self) -> list[str]:
        return [stage for stage, check in self.checks.items() if check.isChecked()]

    def _update_accept(self) -> None:
        self.accept_button.setEnabled(bool(self.chosen_stages()))
