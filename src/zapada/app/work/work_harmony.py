"""Chords of the audio and song sections of the open work: reading their files
(`analysis/chords.json` and `analysis/structure.json`), asking for the `chords` and `structure` stages, saving what the
person chooses in the Notes view and what they correct on the multitrack ruler (renaming a section, moving a
boundary)."""
from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar

from PySide6.QtWidgets import QInputDialog

from zapada.app.dialogs.chord_sheet_dialog import ChordSheetDialog, SheetSource
from zapada.app.dialogs.command_palette import PaletteCommand
from zapada.app.mixer.multitrack_canvas import CHORDS_ROW_KEY
from zapada.app.mixer.section_names import section_base_name
from zapada.app.tasks.error_messages import exception_text
from zapada.app.tasks.jobs import Job, JobStatus
from zapada.app.tasks.step_labels import task_heading
from zapada.app.tasks.task_session import TaskRequest
from zapada.app.ui.live_text import translate
from zapada.app.viewers.note_sources import load_measure_times
from zapada.chords.document import ChordsDocument, chord_symbols_by_duration, document_key, read_chords_file
from zapada.errors import CodedError
from zapada.formats import is_outdated_format
from zapada.lyrics.timeline import read_lyric_lines
from zapada.score.harmony import find_key
from zapada.structure.document import StructureDocument, read_structure_file, write_structure_file
from zapada.structure.editing import move_boundary, rename_section
from zapada.works.stages import CHORDS_STAGE, LYRICS_STAGE, STRUCTURE_STAGE

if TYPE_CHECKING:
    from zapada.app.work.work_view_host import WorkViewHost
else:
    WorkViewHost = object

logger = logging.getLogger(__name__)

HarmonyDocument = TypeVar("HarmonyDocument", ChordsDocument, StructureDocument)


class WorkHarmonyMixin(WorkViewHost):
    """The harmony and structure actions of WorkView."""

    def _init_harmony_state(self) -> None:
        self.chords_document: ChordsDocument | None = None
        self.structure_document: StructureDocument | None = None
        self.chord_sheet_dialog: ChordSheetDialog | None = None

    def _connect_harmony_signals(self) -> None:
        """The chord and section buttons and menus of the multitrack ruler, the Notes view, the string viewers and
        the Work panel ask for the same as the palette."""
        view = self.multitrack.view
        view.harmony_requested.connect(self.request_harmony_from_ruler)
        view.chord_options_requested.connect(
            lambda source, style, is_simplified: self.on_chord_options_chosen(source, style, is_simplified))
        view.chord_level_requested.connect(self.on_chord_level_chosen)
        view.chord_sheet_requested.connect(self.show_chord_sheet)
        view.section_rename_requested.connect(self.rename_section_at)
        view.section_boundary_moved.connect(self.move_section_boundary)
        self.score_view.analyze_chords_requested.connect(self.analyze_chords)
        self.score_view.chord_options_changed.connect(self.on_chord_options_chosen)
        self.score_view.chord_level_changed.connect(self.on_chord_level_chosen)
        self.strings.options_changed.connect(self.sync_chord_sheet_capo)
        self.strings.chords_requested.connect(self.analyze_chords)
        self.controller.transpose_changed.connect(self.set_chord_sheet_transpose)

    def request_harmony_from_ruler(self, row_key: str) -> None:
        """A button or menu of the ruler asks to read the chords or to find the sections."""
        (self.analyze_chords if row_key == CHORDS_ROW_KEY else self.analyze_structure)()

    # Reading the files.
    def load_harmony(self) -> None:
        """Reads the chords and the sections of the open work and hands them to the Notes view and the multitrack;
        what does not exist or cannot be read stays empty (a damaged file is reported)."""
        self.chords_document = self._read_harmony_file("chords", self.paths and self.paths.chords_file,
                                                       read_chords_file)
        self.structure_document = self._read_harmony_file("structure", self.paths and self.paths.structure_file,
                                                          read_structure_file)
        self.score_view.set_chords(self.chords_document)
        self._apply_chord_options()
        self.multitrack.set_sections([] if self.structure_document is None else self.structure_document.sections)
        self.refresh_chord_sheet()

    def _read_harmony_file(self, name: str, path: Path | None,
                           read: Callable[[Path], HarmonyDocument]) -> HarmonyDocument | None:
        if path is None or not path.is_file():
            return None
        try:
            return read(path)
        except CodedError as error:
            if is_outdated_format(error):
                # Its step shows as outdated and the Reprocess notice offers to make it again.
                logger.info("The %s of %s needs its step made again: %s", name, path, error)
            else:
                logger.warning("Could not read the %s of %s: %s", name, path, error)
                self.message_posted.emit(exception_text(error))
            return None

    def apply_chord_view_settings(self) -> None:
        """The chord options saved in view.json reach the Notes view and the multitrack."""
        view = self.view_settings
        self.score_view.set_chord_options(view.chord_source, view.chord_style, view.is_chord_simplified)
        self._apply_chord_options()

    def _apply_chord_options(self) -> None:
        view = self.view_settings
        self.multitrack.set_chord_style(view.chord_style, view.is_chord_simplified)
        self.multitrack.set_chord_level(view.is_chord_expanded)
        self.multitrack.view.show_chord_options(view.chord_source, view.chord_style, view.is_chord_simplified,
                                                self.chords_document is not None)
        self.multitrack.view.show_chord_level(view.is_chord_expanded, self.chords_document is not None
                                              and bool(self.chords_document.expanded))
        self.score_view.set_chord_level(view.is_chord_expanded)
        self.multitrack.set_audio_chords(self.chords_document if view.chord_source == "audio" else None)
        key = None if self.chords_document is None else document_key(self.chords_document)
        self.strings.set_chord_style(key or (find_key(view.staff_key) if view.staff_key else None), view.chord_style,
                                     view.is_chord_simplified)
        self.strings.set_chord_symbols(chord_symbols_by_duration(self.chords_document), key)
        if self.chord_sheet_dialog is not None:
            self.chord_sheet_dialog.show_style(view.chord_style, view.is_chord_simplified)
            self.chord_sheet_dialog.show_level(view.is_chord_expanded)

    def on_chord_level_chosen(self, is_expanded: bool) -> None:
        """The person chose the general or the expanded chords in one place: every other place follows."""
        self.view_settings.is_chord_expanded = is_expanded
        self._apply_chord_options()
        self._save_view_settings()

    def on_chord_options_chosen(self, source: str, style: str, is_simplified: bool) -> None:
        view = self.view_settings
        view.chord_source, view.chord_style, view.is_chord_simplified = source, style, is_simplified
        self._apply_chord_options()
        self._save_view_settings()

    # Asking for the stages.
    def analyze_chords(self) -> None:
        if self.paths is not None:
            self.task_requested.emit(self.runner.stage_task(self.paths.root, CHORDS_STAGE, self.work_title()))

    def analyze_structure(self) -> None:
        """Queues the sections; without chords it reads them first (the labels rely on them)."""
        if self.paths is None:
            return
        root = self.paths.root
        has_chords = self.paths.chords_file.is_file()

        def enqueue() -> list[Job]:
            stages = (STRUCTURE_STAGE,) if has_chords else (CHORDS_STAGE, STRUCTURE_STAGE)
            return [self.runner.run_stage(root, stage) for stage in stages]

        self.task_requested.emit(TaskRequest(root, self.work_title(), lambda: task_heading(STRUCTURE_STAGE, False),
                                             enqueue, stages=(STRUCTURE_STAGE,)))

    def reload_harmony_after_job(self, job: Job) -> None:
        if job.stage in (CHORDS_STAGE, STRUCTURE_STAGE) and job.status == JobStatus.DONE:
            self.load_harmony()
        elif job.stage == LYRICS_STAGE and job.status == JobStatus.DONE:
            self.refresh_chord_sheet()

    # Chord sheet.
    def show_chord_sheet(self) -> None:
        """Opens (or brings to the front) the chord sheet of the open work."""
        if self.paths is None:
            return
        if self.chord_sheet_dialog is None:
            dialog = ChordSheetDialog(self.settings, self.window())
            dialog.position_provider = self.controller.current_time
            dialog.style_chosen.connect(lambda style, is_simplified: self.on_chord_options_chosen(
                self.view_settings.chord_source, style, is_simplified))
            dialog.level_chosen.connect(self.on_chord_level_chosen)
            dialog.capo_chosen.connect(self.strings.set_capo)
            dialog.analyze_requested.connect(self.analyze_chords)
            self.chord_sheet_dialog = dialog
        self.chord_sheet_dialog.show_capo(self.strings.capo)
        self.chord_sheet_dialog.show_style(self.view_settings.chord_style, self.view_settings.is_chord_simplified)
        self.chord_sheet_dialog.show_level(self.view_settings.is_chord_expanded)
        self.chord_sheet_dialog.set_transpose(self.controller.transpose_semitones)
        self.refresh_chord_sheet()
        self.chord_sheet_dialog.show()
        self.chord_sheet_dialog.raise_()
        self.chord_sheet_dialog.activateWindow()

    def sync_chord_sheet_capo(self) -> None:
        """The capo of the work changed (in a string viewer or when suggested): the open sheet takes it."""
        if self.chord_sheet_dialog is not None:
            self.chord_sheet_dialog.show_capo(self.strings.capo)

    def refresh_chord_sheet(self) -> None:
        """If the sheet is open, builds it again with the chords, the sections and the lyrics on disk."""
        if self.chord_sheet_dialog is None or self.paths is None:
            return
        self.chord_sheet_dialog.set_source(self._chord_sheet_source())

    def set_chord_sheet_transpose(self, semitones: int) -> None:
        if self.chord_sheet_dialog is not None:
            self.chord_sheet_dialog.set_transpose(semitones)

    def close_chord_sheet(self) -> None:
        if self.chord_sheet_dialog is not None:
            self.chord_sheet_dialog.close()
            self.chord_sheet_dialog.deleteLater()
            self.chord_sheet_dialog = None

    def _chord_sheet_source(self) -> SheetSource:
        lyric_lines = []
        try:
            lyric_lines = read_lyric_lines(self.paths.lyrics_file)
        except CodedError as error:
            logger.warning("Could not read the lyrics of %s: %s", self.paths.root, error)
            self.message_posted.emit(exception_text(error))
        document = self.chords_document
        sections = [] if self.structure_document is None else self.structure_document.sections
        return SheetSource(self.work_title(), lyric_lines, [] if document is None else document.general, sections,
                           self._bar_starts(), None if document is None else document_key(document),
                           [] if document is None else document.expanded)

    def _bar_starts(self) -> list[float]:
        """The bars of the ruler and the metronome (`detected_bar_starts`) or, without them, those of the tempo map of
        the score (the first one there is); empty without either: the sheet uses fixed bars."""
        bars = self.detected_bar_starts()
        if bars:
            return bars
        for path in sorted(self.paths.score_dir.glob("*.tempo.json")):
            try:
                return [float(seconds) for seconds in load_measure_times(path)[0]]
            except CodedError as error:
                logger.warning("Could not read the bar map %s: %s", path, error)
        return []

    # Correcting the sections.
    def rename_section_at(self, index: int) -> None:
        """Asks for the new name of the section `index` of the ruler and saves it."""
        if self.structure_document is None or not 0 <= index < len(self.structure_document.sections):
            return
        current = section_base_name(self.structure_document.sections[index])
        name, is_accepted = QInputDialog.getText(self, translate("WorkView", "Rename section"),
                                                 translate("WorkView", "Name of the section:"), text=current)
        if is_accepted:
            self.save_structure(rename_section(self.structure_document, index, name))

    def move_section_boundary(self, index: int, seconds: float) -> None:
        if self.structure_document is not None:
            self.save_structure(move_boundary(self.structure_document, index, seconds))

    def save_structure(self, document: StructureDocument) -> None:
        if self.paths is None:
            return
        if document is not self.structure_document:
            try:
                write_structure_file(self.paths.structure_file, document)
            except (CodedError, OSError) as error:
                logger.error("Could not save the sections of %s: %s", self.paths.root, error)
                self.message_posted.emit(translate("WorkView", "Could not save the sections: {error}")
                                         .format(error=exception_text(error)))
        self.load_harmony()

    # Command palette.
    def harmony_palette_commands(self) -> list[PaletteCommand]:
        if self.paths is None:
            return []
        group = translate("Harmony", "Harmony")
        entries: list[tuple[str, str, Callable[[], None]]] = [
            ("harmony:chords", translate("Harmony", "Read the chords from the audio"), self.analyze_chords),
            ("harmony:structure", translate("Harmony", "Find the song sections"), self.analyze_structure),
        ]
        view = self.view_settings
        if self.chords_document is not None:
            other_source = "notes" if view.chord_source == "audio" else "audio"
            entries.append(("harmony:source", translate("Harmony", "Chords from the audio")
                            if other_source == "audio" else translate("Harmony", "Chords from the notes"),
                            lambda: self.score_view.notes_view.chord_controls.choose_source(other_source)))
        entries.append(("harmony:degrees", translate("Harmony", "Show chords as degrees"),
                        lambda: self.score_view.notes_view.chord_controls.choose_style("degrees")))
        entries.append(("harmony:names", translate("Harmony", "Show chords as names"),
                        lambda: self.score_view.notes_view.chord_controls.choose_style("names")))
        entries.append(("harmony:sheet", translate("Harmony", "Show the chord sheet"), self.show_chord_sheet))
        entries.append(("harmony:simplified", translate("Harmony", "Simplify the chords"),
                        lambda: self.score_view.notes_view.chord_controls.toggle_simplified()))
        return [PaletteCommand(command_id, label, group, run) for command_id, label, run in entries]
