"""Dialog of the Reprocess notice: the steps that leave the work up to date (those made by an older version, with one
line on what the current version does better, and those outdated or missing), checked, to pick all or some; and apart
the done steps that read them, unchecked, which are redone only if what they read changes."""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QFrame, QLabel, QVBoxLayout, QWidget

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
from zapada.works import pipeline


class ReprocessDialog(QDialog):
    """A check per step: the `stages` checked, the `conditional` ones (done steps that read them) unchecked, under their
    own heading; both lists are shown under the stage groups, in the order the pipeline runs them;
    `chosen_stages()` gives the checked ones in pipeline order. The steps in `improved` were made by an older version
    and show what the current one does better. While `is_checking` the work's files are being read in the background
    (`finish_checking` ends it) and Reprocess waits."""

    def __init__(self, stages: list[str], improved: set[str] | None = None, parent: QWidget | None = None,
                 conditional: list[str] | None = None, is_checking: bool = False, drums_kind: str = "") -> None:
        super().__init__(parent)
        self.drums_kind = drums_kind
        self.setObjectName("ReprocessDialog")
        self.setMinimumWidth(460)
        bind_call(self, lambda: self.setWindowTitle(translate("ReprocessDialog", "Reprocess")))
        heading = QLabel(translate("ReprocessDialog", "Choose the steps to reprocess"))
        heading.setObjectName("Title")
        hint = QLabel(translate(
            "ReprocessDialog",
            "These steps bring the work up to date: those made by an older version or missing. Reprocessing replaces "
            "their result; the previous one is copied to the backups folder first."))
        hint.setObjectName("Caption")
        hint.setWordWrap(True)
        self.required_stages = list(stages)
        self.conditional_stages = list(conditional or ())
        self.checks: dict[str, QCheckBox] = {stage: self._make_check(stage, is_checked=True) for stage in stages}
        self.checks.update({stage: self._make_check(stage, is_checked=False) for stage in self.conditional_stages})
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(heading)
        layout.addWidget(hint)
        self._add_groups(layout, stages, improved)
        if self.conditional_stages:
            separator = QFrame()
            separator.setObjectName("SectionSeparator")
            separator.setFixedHeight(1)
            layout.addSpacing(theme.SPACE_2)
            layout.addWidget(separator)
            self.conditional_header = QLabel(translate("ReprocessDialog", "Redone only if what comes before changes"))
            self.conditional_header.setObjectName("SubTitle")
            layout.addWidget(self.conditional_header)
            self._add_groups(layout, self.conditional_stages, set(), indent=theme.SPACE_6)
        self.checking_label = QLabel(translate("ReprocessDialog", "Checking the steps…"))
        self.checking_label.setObjectName("Caption")
        self.checking_label.setVisible(is_checking)
        layout.addWidget(self.checking_label)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.accept_button = self.buttons.addButton(translate("ReprocessDialog", "Reprocess"),
                                                    QDialogButtonBox.ButtonRole.AcceptRole)
        self.accept_button.setObjectName("ReprocessAccept")
        self.accept_button.setProperty("variant", "primary")
        layout.addWidget(self.buttons)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.is_checking = is_checking
        self._update_accept()
        self.content_height = ContentHeight(self)

    def _add_groups(self, layout: QVBoxLayout, stages: list[str], improved: set[str] | None, indent: int = 0) -> None:
        """The steps under their stage headings; `indent` moves the headings in, to read as part of a section."""
        for group, members in stages_by_group(stages):
            header = QLabel(stage_group_label(group))
            header.setObjectName("SectionTitle")
            header.setContentsMargins(indent, 0, 0, 0)
            layout.addWidget(header)
            for stage in members:
                layout.addWidget(self.checks[stage])
                improvement = step_improvement(stage) if improved is None or stage in improved else ""
                layout.addWidget(self._make_description(stage, improvement))

    def finish_checking(self) -> None:
        """The background reading ended: the steps can be reprocessed."""
        self.is_checking = False
        self.checking_label.setVisible(False)
        self._update_accept()

    def _make_description(self, stage: str, improvement: str) -> QLabel:
        lines = QLabel("\n".join(filter(None, (stage_description(stage, self.drums_kind), improvement))))
        lines.setObjectName("Caption")
        lines.setWordWrap(True)
        lines.setContentsMargins(theme.SPACE_6, 0, 0, 0)
        return lines

    def _make_check(self, stage: str, is_checked: bool) -> QCheckBox:
        check = QCheckBox(stage_label(stage, self.drums_kind))
        check.setObjectName(f"ReprocessCheck-{stage}")
        check.setChecked(is_checked)
        check.toggled.connect(self._update_accept)
        return check

    def chosen_stages(self) -> list[str]:
        return [stage.id for stage in pipeline.STAGES if stage.id in self.checks and self.checks[stage.id].isChecked()]

    def declined_stages(self) -> list[str]:
        """The outdated or missing steps the person unchecked."""
        return [stage for stage in self.required_stages if not self.checks[stage].isChecked()]

    def forced_stages(self) -> list[str]:
        """The done steps the person checked to redo whether or not what they read changed."""
        return [stage for stage in self.conditional_stages if self.checks[stage].isChecked()]

    def _update_accept(self) -> None:
        self.accept_button.setEnabled(bool(self.chosen_stages()) and not self.is_checking)
