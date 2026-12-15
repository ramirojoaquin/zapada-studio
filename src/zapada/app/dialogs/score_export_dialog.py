"""Export score dialog: the whole score or the sheet of some parts, as PDF, MusicXML or both, into a folder with a name.
The parts are the track tree of `TrackChecklist` (a part sheet for the bass player is one check away). On accept
`request()` is the `export-score` job request (zapada.works.score_export): without parts the full score, with them one
file per part named `<name> - <part>`."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from zapada.app.dialogs.export_common import ValidatedDialog, documents_folder, is_home_folder, safe_file_stem
from zapada.app.dialogs.track_checklist import TrackChecklist
from zapada.app.ui import theme
from zapada.app.ui.controls import SegmentedControl
from zapada.app.ui.live_text import bind_call, bind_text, translate
from zapada.works.midi_export import MidiTracks
from zapada.works.score_export import FORMAT_MUSICXML, FORMAT_PDF, FORMATS, PART_NAME_SEPARATOR, ScoreExportRequest

SCOPE_ALL = "all"
SCOPE_PARTS = "parts"
MIN_PARTS_TO_CHOOSE = 2


@dataclass(frozen=True)
class ScoreExportContext:
    work_root: Path
    title: str
    tracks: MidiTracks
    output_folder: Path = field(default_factory=documents_folder)


def default_name(title: str, folder: Path) -> str:
    """The work title, with a number if the folder already has a score with that name."""
    name = safe_file_stem(title)
    candidate, number = name, 2
    while any((folder / f"{candidate}.{score_format}").exists() for score_format in FORMATS):
        candidate = f"{name} ({number})"
        number += 1
    return candidate


class ScoreExportDialog(ValidatedDialog):
    """Export score: builds the request and validates it; the work view makes the score if needed and queues it."""

    def __init__(self, context: ScoreExportContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ScoreExportDialog")
        self.context = context
        self.setMinimumWidth(460)
        bind_call(self, lambda: self.setWindowTitle(translate("ScoreExportDialog", "Export score")))
        title = QLabel()
        title.setObjectName("Title")
        bind_text(title, lambda: translate("ScoreExportDialog", "Export score"))
        self.scope = SegmentedControl()
        self.scope.add_option(SCOPE_ALL, lambda: translate("ScoreExportDialog", "All parts"),
                              lambda: translate("ScoreExportDialog", "The full score, with every part"))
        self.scope.add_option(SCOPE_PARTS, lambda: translate("ScoreExportDialog", "Chosen parts"),
                              lambda: translate("ScoreExportDialog", "A score of its own for each part you check, "
                                                                     "for example a sheet for the bass player"))
        can_choose_parts = len(context.tracks.with_notes) >= MIN_PARTS_TO_CHOOSE
        self.scope.button(SCOPE_PARTS).setEnabled(can_choose_parts)
        self.scope.set_current(SCOPE_ALL)
        self.checklist = TrackChecklist(context.tracks)
        self.checklist.setVisible(False)
        self.track_checks = self.checklist.track_checks
        self.track_carets = self.checklist.track_carets
        self.pdf_check = QCheckBox("PDF")
        self.pdf_check.setChecked(True)
        self.musicxml_check = QCheckBox("MusicXML")
        formats_box = QWidget()
        formats_layout = QHBoxLayout(formats_box)
        formats_layout.setContentsMargins(0, 0, 0, 0)
        formats_layout.setSpacing(theme.SPACE_4)
        formats_layout.addWidget(self.pdf_check)
        formats_layout.addWidget(self.musicxml_check)
        formats_layout.addStretch(1)
        self.folder_edit = QLineEdit(str(context.output_folder))
        self.choose_button = QPushButton()
        bind_text(self.choose_button, lambda: translate("ScoreExportDialog", "Choose..."))
        self.choose_button.clicked.connect(self.choose_folder)
        folder_row = QWidget()
        folder_layout = QHBoxLayout(folder_row)
        folder_layout.setContentsMargins(0, 0, 0, 0)
        folder_layout.setSpacing(theme.SPACE_2)
        folder_layout.addWidget(self.folder_edit, 1)
        folder_layout.addWidget(self.choose_button)
        self.name_edit = QLineEdit(default_name(context.title, context.output_folder))
        self.names_label = QLabel()
        self.names_label.setObjectName("Caption")
        self.names_label.setWordWrap(True)
        self.names_label.setVisible(False)
        bind_text(self.names_label, self._names_text)
        self.error_label = QLabel()
        self.error_label.setObjectName("Error")
        self.error_label.setWordWrap(True)
        form = QFormLayout()
        form.setSpacing(theme.SPACE_3)
        rows = (
            (lambda: translate("ScoreExportDialog", "Export"), self.scope),
            (lambda: translate("ScoreExportDialog", "Format"), formats_box),
            (lambda: translate("ScoreExportDialog", "Folder"), folder_row),
            (lambda: translate("ScoreExportDialog", "Name"), self.name_edit),
        )
        for text, widget in rows:
            label = QLabel()
            bind_text(label, text)
            form.addRow(label, widget)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.export_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.export_button.setProperty("variant", "primary")
        bind_text(self.export_button, lambda: translate("ScoreExportDialog", "Export"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_4)
        layout.addWidget(title)
        layout.addLayout(form)
        layout.addWidget(self.checklist)
        layout.addWidget(self.names_label)
        layout.addWidget(self.error_label)
        layout.addStretch(1)
        layout.addWidget(self.buttons)
        self.scope.selected.connect(self._on_scope_selected)
        self.checklist.changed.connect(self.validate)
        self.pdf_check.toggled.connect(self.validate)
        self.musicxml_check.toggled.connect(self.validate)
        self.folder_edit.textChanged.connect(self.validate)
        self.name_edit.textChanged.connect(self.validate)
        self.name_edit.textChanged.connect(lambda _text: self.names_label.setText(self._names_text()))
        bind_call(self, self.validate)

    def _on_scope_selected(self, scope: str) -> None:
        self.checklist.setVisible(scope == SCOPE_PARTS)
        self.names_label.setVisible(scope == SCOPE_PARTS)
        self.validate()

    def _names_text(self) -> str:
        name = self.name_edit.text().strip() or safe_file_stem(self.context.title)
        text = translate("ScoreExportDialog", "Each part is saved in its own file, named \"{name}{separator}part\".")
        return text.format(name=name, separator=PART_NAME_SEPARATOR)

    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, translate("ScoreExportDialog", "Save the score in"), self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)

    def output_folder(self) -> Path | None:
        """The destination folder; None while what is typed is not the full path of a folder."""
        text = self.folder_edit.text().strip()
        path = Path(text).expanduser()
        if not text or not path.is_absolute() or path.is_file():
            return None
        return path

    def selected_formats(self) -> tuple[str, ...]:
        return tuple(score_format for score_format, check in
                     ((FORMAT_PDF, self.pdf_check), (FORMAT_MUSICXML, self.musicxml_check)) if check.isChecked())

    def selected_tracks(self) -> tuple[str, ...]:
        """The parts to export on their own; empty for the whole score."""
        return self.checklist.selected_tracks() if self.scope.current() == SCOPE_PARTS else ()

    def problem(self) -> str:
        """Why it cannot be exported yet (empty if it can)."""
        if self.scope.current() == SCOPE_PARTS and not self.checklist.selected_tracks():
            return translate("ScoreExportDialog", "Check at least one part")
        if not self.selected_formats():
            return translate("ScoreExportDialog", "Choose PDF, MusicXML or both")
        folder = self.output_folder()
        if folder is None:
            return translate("ScoreExportDialog", "Choose the folder where to save the score")
        if is_home_folder(folder):
            return translate("ScoreExportDialog", "Choose a folder inside your home folder (for example documents), "
                                                  "not the home folder itself")
        if not safe_file_stem(self.name_edit.text(), fallback=""):
            return translate("ScoreExportDialog", "Write a name for the files")
        return ""

    def request(self) -> ScoreExportRequest:
        """The export-score job request with the chosen options, the parts named as the dialog shows them."""
        tracks = self.selected_tracks()
        return ScoreExportRequest(
            work_root=self.context.work_root, output_dir=self.output_folder(), name=self.name_edit.text().strip(),
            formats=self.selected_formats(), tracks=tracks,
            part_names={track: self.track_checks[track].text() for track in tracks} or None)


def score_job_label(title: str) -> str:
    return translate("ScoreExportDialog", "Export score: {work}").format(work=title)
