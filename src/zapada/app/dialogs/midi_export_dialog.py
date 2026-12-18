"""Export MIDI dialog: which tracks go in the file, as the track tree of `TrackChecklist`. Those with notes start
checked; a track without notes cannot be checked. On accept `selected_tracks()` is what the `export-work` job gets as
`--track`."""
from __future__ import annotations

from PySide6.QtWidgets import QDialogButtonBox, QLabel, QVBoxLayout, QWidget

from zapada.app.dialogs.export_common import ValidatedDialog
from zapada.app.dialogs.track_checklist import TrackChecklist
from zapada.app.ui import theme
from zapada.app.ui.live_text import bind_call, bind_text, translate
from zapada.works.midi_export import MidiTracks


class MidiExportDialog(ValidatedDialog):
    """Export MIDI: the track list; the work view asks where to save once it is accepted."""

    def __init__(self, tracks: MidiTracks, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("MidiExportDialog")
        self.tracks = tracks
        self.setMinimumWidth(420)
        bind_call(self, lambda: self.setWindowTitle(translate("MidiExportDialog", "Export MIDI")))
        title = QLabel()
        title.setObjectName("Title")
        bind_text(title, lambda: translate("MidiExportDialog", "Export MIDI"))
        hint = QLabel()
        hint.setObjectName("Caption")
        hint.setWordWrap(True)
        bind_text(hint, lambda: translate("MidiExportDialog", "Each checked track with notes becomes a track of the "
                                                              "MIDI file."))
        scope = QLabel()
        scope.setObjectName("Caption")
        scope.setWordWrap(True)
        bind_text(scope, lambda: translate(
            "MidiExportDialog", "It carries the transcribed notes, with their glides as pitch bend. "
                                "For a score, use the score export."))
        self.checklist = TrackChecklist(tracks)
        self.checklist.changed.connect(self.validate)
        self.track_checks = self.checklist.track_checks
        self.track_rows = self.checklist.track_rows
        self.track_carets = self.checklist.track_carets
        self.error_label = QLabel()
        self.error_label.setObjectName("Error")
        self.error_label.setWordWrap(True)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.export_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.export_button.setProperty("variant", "primary")
        bind_text(self.export_button, lambda: translate("MidiExportDialog", "Export"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_4)
        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addWidget(scope)
        layout.addWidget(self.checklist)
        layout.addWidget(self.error_label)
        layout.addStretch(1)
        layout.addWidget(self.buttons)
        bind_call(self, self.validate)

    def selected_tracks(self) -> tuple[str, ...]:
        """The checked tracks with notes, in the tree's order."""
        return self.checklist.selected_tracks()

    def problem(self) -> str:
        if not self.selected_tracks():
            return translate("MidiExportDialog", "Check at least one track with notes")
        return ""
