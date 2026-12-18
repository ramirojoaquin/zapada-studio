"""The two Export score dialogs.

`ScoreExportDialog` (the work's Export panel): the parts the scores carry (all of them checked), and what to write with
them: the full score, one score per part (in a folder or a zip) or both, as PDF, MusicXML (3.0, the version Sibelius and
the other programs open), compressed MusicXML (.mxl) and/or MIDI (with a note on what MIDI does not carry).

`PartScoreExportDialog` (the bar of a viewer): the score of the part that viewer shows, written for its own instrument
or for another one of the catalog (the piano part for guitar, the vocals for flute), with tablature for a fretted
instrument, in the same formats.

On accept, `request()` is the `export-score` job request (zapada.works.score_export) with the names of the parts, the
instruments and the sections in the person's language and the paper of their country."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QLocale, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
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
from zapada.app.mixer.section_names import SECTION_LABELS
from zapada.app.ui import theme
from zapada.app.ui.controls import SegmentedControl
from zapada.app.ui.data_names import instrument_name, name_text
from zapada.app.ui.live_text import bind_call, bind_text, translate
from zapada.audio.track_tree import lane_name
from zapada.instruments.catalog import load_catalog
from zapada.instruments.percussion_sounds import load_lanes
from zapada.works.midi_export import MidiTracks
from zapada.works.score_export import (
    CONTAINER_FOLDER,
    CONTAINER_SINGLE,
    CONTAINER_ZIP,
    FORMAT_EXTENSIONS,
    FORMAT_MIDI,
    FORMAT_MUSICXML,
    FORMAT_MXL,
    FORMAT_PDF,
    LABEL_CREDIT,
    LABEL_PARTS,
    LABEL_SUBTITLE,
    LANE_LABEL_PREFIX,
    PART_NAME_SEPARATOR,
    SECTION_LABEL_PREFIX,
    ScoreExportRequest,
    paper_for_territory,
)

UNTARGETED_FAMILY = "generic"  # catalog sheets with no real instrument behind them (a melody line, a synth)


@dataclass(frozen=True)
class ScoreExportContext:
    work_root: Path
    title: str
    tracks: MidiTracks
    output_folder: Path = field(default_factory=documents_folder)


@dataclass(frozen=True)
class PartScoreContext:
    """The part a viewer shows: its track, its name in the person's language, its catalog instrument (empty when it
    has none) and whether it is percussion (written only for itself)."""

    work_root: Path
    title: str
    track: str
    part_name: str
    instrument: str
    is_percussion: bool
    output_folder: Path = field(default_factory=documents_folder)
    score_format: str = FORMAT_PDF


def default_name(title: str, folder: Path) -> str:
    """The work title, with a number if the folder already has a score with that name."""
    name = safe_file_stem(title)
    candidate, number = name, 2
    while any((folder / f"{candidate}.{extension}").exists() for extension in FORMAT_EXTENSIONS.values()):
        candidate = f"{name} ({number})"
        number += 1
    return candidate


def system_paper() -> str:
    """A4 or Letter, by the country of the system."""
    return paper_for_territory(QLocale.territoryToCode(QLocale.system().territory()))


def score_labels() -> dict[str, str]:
    """The texts of the score in the person's language: subtitle, credit, the names of the percussion instruments (as
    the track list names its lanes) and of the song sections."""
    labels = {
        LABEL_SUBTITLE: translate("ScoreExportDialog", "Full score"),
        LABEL_CREDIT: translate("ScoreExportDialog", "Transcribed with Zapada Studio"),
        LABEL_PARTS: translate("ScoreExportDialog", "Parts"),
    }
    for lane in load_lanes():
        labels[f"{LANE_LABEL_PREFIX}{lane.id}"] = name_text(lane_name(lane))
    for label, source in SECTION_LABELS.items():
        labels[f"{SECTION_LABEL_PREFIX}{label}"] = translate("Sections", source)
    return labels


class ScoreFileOptions:
    """The rows both dialogs share: the formats, the folder and the name of the files."""

    def __init__(self, dialog: ValidatedDialog, title: str, output_folder: Path, name: str) -> None:
        self.dialog = dialog
        self.title = title
        self.pdf_check = QCheckBox("PDF")
        self.musicxml_check = QCheckBox("MusicXML")
        self.mxl_check = QCheckBox()
        bind_call(self.mxl_check, self._refresh_mxl_texts)
        self.midi_check = QCheckBox("MIDI")
        self.pdf_note = caption_label(lambda: translate("ScoreExportDialog", "To print or read."))
        self.musicxml_note = caption_label(lambda: translate(
            "ScoreExportDialog", "To open and keep editing the score in Sibelius, Finale, Dorico or MuseScore, "
                                 "with all its notation."))
        self.mxl_note = caption_label(lambda: translate("ScoreExportDialog", "The same, in a smaller file."))
        self.midi_note = caption_label(lambda: translate(
            "ScoreExportDialog", "To listen to it or use it in a DAW. Glissandos, articulations, dynamics, lyrics and "
                                 "chords are heard, but a score editor does not turn them back into symbols."))
        self.formats_box = QWidget()
        formats_layout = QVBoxLayout(self.formats_box)
        formats_layout.setContentsMargins(0, 0, 0, 0)
        formats_layout.setSpacing(theme.SPACE_1)
        for check, note in ((self.pdf_check, self.pdf_note), (self.musicxml_check, self.musicxml_note),
                            (self.mxl_check, self.mxl_note), (self.midi_check, self.midi_note)):
            note.setContentsMargins(theme.SPACE_5, 0, 0, theme.SPACE_2)
            formats_layout.addWidget(check, 0, Qt.AlignmentFlag.AlignLeft)
            formats_layout.addWidget(note)
        self.folder_edit = QLineEdit(str(output_folder))
        self.choose_button = QPushButton()
        bind_text(self.choose_button, lambda: translate("ScoreExportDialog", "Choose..."))
        self.choose_button.clicked.connect(self.choose_folder)
        self.folder_row = QWidget()
        folder_layout = QHBoxLayout(self.folder_row)
        folder_layout.setContentsMargins(0, 0, 0, 0)
        folder_layout.setSpacing(theme.SPACE_2)
        folder_layout.addWidget(self.folder_edit, 1)
        folder_layout.addWidget(self.choose_button)
        self.name_edit = QLineEdit(name)

    def connect_changes(self) -> None:
        """Validates the dialog again on each change (once the dialog is built)."""
        for signal in (self.pdf_check.toggled, self.musicxml_check.toggled, self.mxl_check.toggled,
                       self.midi_check.toggled, self.folder_edit.textChanged, self.name_edit.textChanged):
            signal.connect(self.dialog.validate)

    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self.dialog, translate("ScoreExportDialog", "Save the score in"), self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)

    def output_folder(self) -> Path | None:
        """The destination folder; None while what is typed is not the full path of a folder."""
        text = self.folder_edit.text().strip()
        path = Path(text).expanduser()
        if not text or not path.is_absolute() or path.is_file():
            return None
        return path

    def _refresh_mxl_texts(self) -> None:
        self.mxl_check.setText(translate("ScoreExportDialog", "MusicXML (compressed)"))
        self.mxl_check.setToolTip(translate(
            "ScoreExportDialog", "Compressed MusicXML (.mxl): the same score in a smaller file. Sibelius, Finale, "
                                 "Dorico and MuseScore open it."))

    def selected_formats(self) -> tuple[str, ...]:
        return tuple(score_format for score_format, check in
                     ((FORMAT_PDF, self.pdf_check), (FORMAT_MUSICXML, self.musicxml_check),
                      (FORMAT_MXL, self.mxl_check), (FORMAT_MIDI, self.midi_check)) if check.isChecked())

    def name(self) -> str:
        return self.name_edit.text().strip()

    def problem(self) -> str:
        if not self.selected_formats():
            return translate("ScoreExportDialog", "Choose at least one format")
        folder = self.output_folder()
        if folder is None:
            return translate("ScoreExportDialog", "Choose the folder where to save the score")
        if is_home_folder(folder):
            return translate("ScoreExportDialog", "Choose a folder inside your home folder (for example documents), "
                                                  "not the home folder itself")
        if not safe_file_stem(self.name_edit.text(), fallback=""):
            return translate("ScoreExportDialog", "Write a name for the files")
        return ""

    def rows(self) -> list[tuple[Callable[[], str], QWidget]]:
        return [(lambda: translate("ScoreExportDialog", "Format"), self.formats_box),
                (lambda: translate("ScoreExportDialog", "Folder"), self.folder_row),
                (lambda: translate("ScoreExportDialog", "Name"), self.name_edit)]


def build_form(rows: list[tuple[Callable[[], str], QWidget]]) -> QFormLayout:
    form = QFormLayout()
    form.setSpacing(theme.SPACE_3)
    for text, widget in rows:
        label = QLabel()
        bind_text(label, text)
        form.addRow(label, widget)
    return form


def build_buttons(dialog: ValidatedDialog) -> QDialogButtonBox:
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    export_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
    export_button.setProperty("variant", "primary")
    bind_text(export_button, lambda: translate("ScoreExportDialog", "Export"))
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    return buttons


def caption_label(text: Callable[[], str]) -> QLabel:
    label = QLabel()
    label.setObjectName("Caption")
    label.setWordWrap(True)
    bind_text(label, text)
    return label


class ScoreExportDialog(ValidatedDialog):
    """Export score: the parts to include and what to write; the work view queues the job."""

    def __init__(self, context: ScoreExportContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ScoreExportDialog")
        self.context = context
        self.setMinimumWidth(640)
        bind_call(self, lambda: self.setWindowTitle(translate("ScoreExportDialog", "Export score")))
        title = QLabel()
        title.setObjectName("Title")
        bind_text(title, lambda: translate("ScoreExportDialog", "Export score"))
        self.full_score_check = QCheckBox()
        bind_text(self.full_score_check, lambda: translate("ScoreExportDialog", "Full score"))
        self.full_score_check.setChecked(True)
        self.part_files_check = QCheckBox()
        bind_text(self.part_files_check, lambda: translate("ScoreExportDialog", "One file per part"))
        scores_box = QWidget()
        scores_layout = QHBoxLayout(scores_box)
        scores_layout.setContentsMargins(0, 0, 0, 0)
        scores_layout.setSpacing(theme.SPACE_4)
        scores_layout.addWidget(self.full_score_check)
        scores_layout.addWidget(self.part_files_check)
        scores_layout.addStretch(1)
        self.container = SegmentedControl()
        self.container.add_option(CONTAINER_FOLDER, lambda: translate("ScoreExportDialog", "A folder"),
                                  lambda: translate("ScoreExportDialog", "The part files go in a folder of their own"))
        self.container.add_option(CONTAINER_ZIP, lambda: translate("ScoreExportDialog", "A zip file"),
                                  lambda: translate("ScoreExportDialog", "The part files go in one zip file, easy to "
                                                                         "send"))
        self.container.set_current(CONTAINER_FOLDER)
        self.checklist = TrackChecklist(context.tracks)
        self.track_checks = self.checklist.track_checks
        self.files = ScoreFileOptions(self, context.title, context.output_folder,
                                      default_name(context.title, context.output_folder))
        self.files.pdf_check.setChecked(True)
        self.pdf_check = self.files.pdf_check
        self.musicxml_check = self.files.musicxml_check
        self.mxl_check = self.files.mxl_check
        self.midi_check = self.files.midi_check
        self.midi_note = self.files.midi_note
        self.pdf_note = self.files.pdf_note
        self.musicxml_note = self.files.musicxml_note
        self.mxl_note = self.files.mxl_note
        self.folder_edit = self.files.folder_edit
        self.name_edit = self.files.name_edit
        self.parts_caption = caption_label(lambda: translate("ScoreExportDialog", "Parts to include"))
        self.names_label = caption_label(self._names_text)
        self.error_label = QLabel()
        self.error_label.setObjectName("Error")
        self.error_label.setWordWrap(True)
        container_label = (lambda: translate("ScoreExportDialog", "Part files in"), self.container)
        form = build_form([(lambda: translate("ScoreExportDialog", "Write"), scores_box), container_label,
                           *self.files.rows()])
        self.container_label = form.labelForField(self.container)
        self.buttons = build_buttons(self)
        self.export_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_4)
        layout.addWidget(title)
        layout.addLayout(form)
        layout.addWidget(self.parts_caption)
        layout.addWidget(self.checklist)
        layout.addWidget(self.names_label)
        layout.addWidget(self.error_label)
        layout.addStretch(1)
        layout.addWidget(self.buttons)
        self.files.connect_changes()
        self.full_score_check.toggled.connect(self._refresh)
        self.part_files_check.toggled.connect(self._refresh)
        self.container.selected.connect(lambda _value: self._refresh())
        self.checklist.changed.connect(self.validate)
        self.name_edit.textChanged.connect(lambda _text: self.names_label.setText(self._names_text()))
        bind_call(self, self._refresh)

    def _refresh(self) -> None:
        is_part_files = self.part_files_check.isChecked()
        self.container.setVisible(is_part_files)
        self.container_label.setVisible(is_part_files)
        self.names_label.setVisible(is_part_files)
        self.names_label.setText(self._names_text())
        self.validate()

    def _names_text(self) -> str:
        name = self.name_edit.text().strip() or safe_file_stem(self.context.title)
        parts = f"{name}{PART_NAME_SEPARATOR}{translate('ScoreExportDialog', 'Parts')}"
        if self.container.current() == CONTAINER_ZIP:
            text = translate("ScoreExportDialog", "Each part is saved in its own file, named "
                                                  "\"{name}{separator}part\", inside the zip file \"{parts}.zip\".")
        else:
            text = translate("ScoreExportDialog", "Each part is saved in its own file, named "
                                                  "\"{name}{separator}part\", inside the folder \"{parts}\".")
        return text.format(name=name, separator=PART_NAME_SEPARATOR, parts=parts)

    def output_folder(self) -> Path | None:
        return self.files.output_folder()

    def selected_formats(self) -> tuple[str, ...]:
        return self.files.selected_formats()

    def selected_tracks(self) -> tuple[str, ...]:
        """The checked parts; empty when all of them are (the whole score)."""
        chosen = self.checklist.selected_tracks()
        return () if set(chosen) == set(self.context.tracks.with_notes) else chosen

    def problem(self) -> str:
        """Why it cannot be exported yet (empty if it can)."""
        if not self.full_score_check.isChecked() and not self.part_files_check.isChecked():
            return translate("ScoreExportDialog", "Choose the full score, one file per part or both")
        if not self.checklist.selected_tracks():
            return translate("ScoreExportDialog", "Check at least one part")
        return self.files.problem()

    def request(self) -> ScoreExportRequest:
        """The export-score job request with the chosen options, the parts named as the dialog shows them."""
        chosen = self.checklist.selected_tracks()
        return ScoreExportRequest(
            work_root=self.context.work_root, output_dir=self.output_folder(), name=self.files.name(),
            formats=self.selected_formats(), tracks=self.selected_tracks(),
            is_full_score=self.full_score_check.isChecked(), is_part_files=self.part_files_check.isChecked(),
            parts_container=self.container.current(),
            part_names={track: self.track_checks[track].text() for track in chosen} or None,
            paper=system_paper(), labels=score_labels())


def target_instruments(source: str, is_percussion: bool) -> list[str]:
    """The instruments a part can be written for: its own first, then every pitched catalog instrument by its name in
    the person's language. Percussion is written only for itself."""
    if is_percussion:
        return [source]
    catalog = load_catalog()
    others = [instrument for instrument in catalog.instruments
              if instrument.is_pitched and instrument.range_low is not None and instrument.id != source
              and instrument.family != UNTARGETED_FAMILY]
    others.sort(key=lambda instrument: instrument_name(instrument.id, instrument.name).casefold())
    return ([source] if source else []) + [instrument.id for instrument in others]


class PartScoreExportDialog(ValidatedDialog):
    """Export the score of one part, for its instrument or another one."""

    def __init__(self, context: PartScoreContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PartScoreExportDialog")
        self.context = context
        self.setMinimumWidth(620)
        bind_call(self, lambda: self.setWindowTitle(translate("ScoreExportDialog", "Export the score of this part")))
        title = QLabel()
        title.setObjectName("Title")
        bind_text(title, lambda: translate("ScoreExportDialog", "Export the score of {part}").format(
            part=context.part_name))
        self.target_combo = QComboBox()
        for instrument in target_instruments(context.instrument, context.is_percussion):
            self.target_combo.addItem(self._target_text(instrument), instrument)
        if not context.instrument and not context.is_percussion:
            self.target_combo.insertItem(0, context.part_name, "")
        self.target_combo.setCurrentIndex(0)
        self.target_combo.setEnabled(self.target_combo.count() > 1)
        self.tablature_check = QCheckBox()
        bind_text(self.tablature_check, lambda: translate("ScoreExportDialog", "Add tablature"))
        self.files = ScoreFileOptions(self, context.title, context.output_folder,
                                      default_name(f"{context.title}{PART_NAME_SEPARATOR}{context.part_name}",
                                                   context.output_folder))
        self.files.pdf_check.setChecked(context.score_format == FORMAT_PDF)
        self.files.musicxml_check.setChecked(context.score_format == FORMAT_MUSICXML)
        self.pdf_check = self.files.pdf_check
        self.musicxml_check = self.files.musicxml_check
        self.mxl_check = self.files.mxl_check
        self.midi_check = self.files.midi_check
        self.midi_note = self.files.midi_note
        self.pdf_note = self.files.pdf_note
        self.musicxml_note = self.files.musicxml_note
        self.mxl_note = self.files.mxl_note
        self.name_edit = self.files.name_edit
        self.error_label = QLabel()
        self.error_label.setObjectName("Error")
        self.error_label.setWordWrap(True)
        self.hint_label = caption_label(lambda: translate(
            "ScoreExportDialog", "The notes are moved by octaves into the range of the instrument you choose, and a "
                                 "transposing instrument reads them in its own key."))
        form = build_form([(lambda: translate("ScoreExportDialog", "Write it for"), self.target_combo),
                           (lambda: "", self.tablature_check), *self.files.rows()])
        self.tablature_label = form.labelForField(self.tablature_check)
        self.buttons = build_buttons(self)
        self.export_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_4)
        layout.addWidget(title)
        layout.addLayout(form)
        layout.addWidget(self.hint_label)
        layout.addWidget(self.error_label)
        layout.addStretch(1)
        layout.addWidget(self.buttons)
        self.files.connect_changes()
        self.target_combo.currentIndexChanged.connect(lambda _index: self._refresh())
        self.name_edit.textEdited.connect(lambda _text: setattr(self, "_is_name_edited", True))
        self._is_name_edited = False
        bind_call(self, self._refresh_texts)
        self._refresh()

    def _target_text(self, instrument: str) -> str:
        if instrument == self.context.instrument:
            return translate("ScoreExportDialog", "{instrument} (as transcribed)").format(
                instrument=self.context.part_name)
        return instrument_name(instrument)

    def _refresh_texts(self) -> None:
        for index in range(self.target_combo.count()):
            instrument = self.target_combo.itemData(index)
            if instrument:
                self.target_combo.setItemText(index, self._target_text(instrument))
        self.validate()

    def target(self) -> str:
        return self.target_combo.currentData() or ""

    def is_retargeted(self) -> bool:
        return bool(self.target()) and self.target() != self.context.instrument

    def _refresh(self) -> None:
        target = self.target()
        has_strings = bool(target) and bool(load_catalog().get(target).strings) and not self.context.is_percussion
        self.tablature_check.setVisible(has_strings)
        if not has_strings:
            self.tablature_check.setChecked(False)
        if not self._is_name_edited:
            self.name_edit.setText(default_name(f"{self.context.title}{PART_NAME_SEPARATOR}{self.part_name()}",
                                                self.context.output_folder))
        self.validate()

    def part_name(self) -> str:
        """The part's name in the score: the target instrument when it is written for another one."""
        return instrument_name(self.target()) if self.is_retargeted() else self.context.part_name

    def problem(self) -> str:
        return self.files.problem()

    def request(self) -> ScoreExportRequest:
        track = self.context.track
        return ScoreExportRequest(
            work_root=self.context.work_root, output_dir=self.files.output_folder(), name=self.files.name(),
            formats=self.files.selected_formats(), tracks=(track,), is_full_score=False, is_part_files=True,
            parts_container=CONTAINER_SINGLE, part_names={track: self.part_name()},
            targets={track: self.target()} if self.is_retargeted() else None,
            tablature=(track,) if self.tablature_check.isChecked() else (), paper=system_paper(),
            labels=score_labels())


def score_job_label(title: str) -> str:
    return translate("ScoreExportDialog", "Export score: {work}").format(work=title)
