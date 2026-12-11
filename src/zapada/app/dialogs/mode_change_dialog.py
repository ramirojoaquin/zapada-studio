"""Change the mode of a work already imported (IMP-08): the person picks piano solo, band or orchestra and, before
confirming, reads what is recomputed, what is kept and which of their corrections would no longer match. The plan
comes from `pipeline.plan_mode_change`; the work view records the mode and queues its steps."""
from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QRadioButton, QVBoxLayout, QWidget

from zapada.app.tasks.mode_decision_dialog import mode_name
from zapada.app.tasks.step_labels import stage_label
from zapada.app.ui import theme
from zapada.app.ui.data_names import note_source_name, track_name
from zapada.app.ui.live_text import bind_call, bind_text, translate
from zapada.audio.track_spectrogram import track_audio_files
from zapada.transcription.track_notes import SOURCE_PREFIX, UNIT_SEPARATOR, track_source
from zapada.works import pipeline
from zapada.works.media import MediaKind
from zapada.works.modes import MODES
from zapada.works.work import WorkPaths

DIALOG_WIDTH = 520
HANDS_SUFFIX = ".hands.json"


def hands_source_name(paths: WorkPaths, source: str) -> str:
    """The name of the notes source a hands file belongs to; a separated track (`track-<id>`) by its track's name."""
    if not source.startswith(SOURCE_PREFIX):
        return note_source_name(source)
    track = next((track for track in track_audio_files(paths) if track_source(track) == source),
                 source.removeprefix(SOURCE_PREFIX))
    return track_name(track.rsplit(UNIT_SEPARATOR, 1)[-1])


def edit_name(paths: WorkPaths, path: Path) -> str:
    """A correction of the user in words: the lyrics corrected by hand or the hands of a notes source."""
    if path == paths.lyrics_file:
        return translate("ModeChange", "the lyrics you corrected")
    return translate("ModeChange", "your hand corrections of {source}").format(
        source=hands_source_name(paths, path.name.removesuffix(HANDS_SUFFIX)))


def plan_summary(paths: WorkPaths, plan: pipeline.ModeChangePlan) -> str:
    """The plan as the dialog shows it (HTML): what runs, what stays and what the user loses, if anything."""
    def names(stages) -> str:
        return html.escape(", ".join(stage_label(stage) for stage in stages))

    lines = []
    if plan.steps:
        lines.append(translate("ModeChange", "<b>Recomputed:</b> {steps}.").format(steps=names(plan.steps)))
    else:
        lines.append(translate("ModeChange", "<b>Recomputed:</b> nothing, this work already has what the mode needs."))
    kept = translate("ModeChange", "the separated tracks and how they were sorted (they are not separated again), the "
                                   "markers, loops and annotations")
    if plan.kept:
        kept += translate("ModeChange", ", and the results of {steps}").format(steps=names(plan.kept))
    lines.append(translate("ModeChange", "<b>Kept:</b> {kept}.").format(kept=kept))
    if plan.dropped:
        lines.append(translate("ModeChange", "<b>Not done in this mode:</b> {steps}.").format(
            steps=names(plan.dropped)))
    if plan.replaced_edits:
        edits = html.escape(", ".join(edit_name(paths, path) for path in plan.replaced_edits))
        lines.append(translate("ModeChange", "<b>Lost:</b> {edits} no longer match the new results (a copy stays in "
                                             "backups).", None, len(plan.replaced_edits)).format(edits=edits))
    else:
        lines.append(translate("ModeChange", "<b>Lost:</b> nothing, your corrections of notes, hands, lyrics, markers "
                                             "and annotations stay."))
    return "<br>".join(lines)


class ModeChangeDialog(QDialog):
    """The 3 modes, the current one marked, and the plan of the chosen one. "Change the mode" is off until another
    mode is chosen."""

    def __init__(self, paths: WorkPaths, current_mode: str, kind: MediaKind = MediaKind.VIDEO,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ModeChangeDialog")
        self.setMinimumWidth(DIALOG_WIDTH)
        self.paths, self.current_mode, self.kind = paths, current_mode, kind
        self.plan: pipeline.ModeChangePlan | None = None
        bind_call(self, lambda: self.setWindowTitle(translate("ModeChange", "Change the mode")))
        title = QLabel()
        title.setObjectName("Title")
        bind_text(title, lambda: translate("ModeChange", "Change the mode"))
        intro = QLabel()
        intro.setObjectName("Caption")
        intro.setWordWrap(True)
        bind_text(intro, lambda: translate(
            "ModeChange", "Every mode separates the instruments the same way. The mode decides how the notes are "
                          "transcribed (from the mix or from each track), the lyrics and the score."))
        self.mode_radios: dict[str, QRadioButton] = {}
        for mode in MODES:
            radio = QRadioButton()
            bind_text(radio, lambda mode=mode: self._mode_text(mode))
            radio.toggled.connect(lambda checked, mode=mode: checked and self._show_plan(mode))
            self.mode_radios[mode] = radio
        self.summary_label = QLabel()
        self.summary_label.setObjectName("ModeChangeSummary")
        self.summary_label.setWordWrap(True)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.apply_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.apply_button.setProperty("variant", "primary")
        bind_text(self.apply_button, lambda: translate("ModeChange", "Change the mode"))
        self.apply_button.setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_3)
        layout.addWidget(title)
        layout.addWidget(intro)
        for radio in self.mode_radios.values():
            layout.addWidget(radio)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.buttons)
        bind_call(self, self._refresh_summary)
        if current_mode in self.mode_radios:
            self.mode_radios[current_mode].setChecked(True)

    def _mode_text(self, mode: str) -> str:
        if mode == self.current_mode:
            return translate("ModeChange", "{mode} (current)").format(mode=mode_name(mode))
        return mode_name(mode)

    def chosen_mode(self) -> str:
        return next((mode for mode, radio in self.mode_radios.items() if radio.isChecked()), "")

    def _show_plan(self, mode: str) -> None:
        self.plan = None if mode == self.current_mode else pipeline.plan_mode_change(self.paths, mode, self.kind)
        self.apply_button.setEnabled(self.plan is not None)
        self._refresh_summary()

    def _refresh_summary(self) -> None:
        if self.plan is None:
            self.summary_label.setText(translate("ModeChange", "Choose another mode to see what changes."))
            return
        self.summary_label.setText(plan_summary(self.paths, self.plan))
