"""Acordes del audio y secciones de la canción de la obra abierta (COMP-11 a COMP-13): leer sus archivos
(`analysis/chords.json` y `analysis/structure.json`), pedir las etapas `chords` y `structure`, guardar lo que la
persona elige en la vista Notes y lo que corrige en la regla de la multipista (renombrar una sección, mover un límite)."""
from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtWidgets import QInputDialog

from zapada.app.dialogs.command_palette import PaletteCommand
from zapada.app.mixer.section_names import section_base_name
from zapada.app.tasks.error_messages import exception_text
from zapada.app.tasks.jobs import JobStatus
from zapada.app.tasks.pipeline_runner import CHORDS_STAGE, STRUCTURE_STAGE
from zapada.app.tasks.step_labels import task_heading
from zapada.app.tasks.task_session import TaskRequest
from zapada.app.ui.live_text import translate
from zapada.chords.document import ChordsDocument, chord_symbols_by_duration, document_key, read_chords_file
from zapada.errors import CodedError
from zapada.score.harmony import find_key
from zapada.structure.document import StructureDocument, read_structure_file, write_structure_file
from zapada.structure.editing import move_boundary, rename_section

logger = logging.getLogger(__name__)


class HarmonyMixin:
    """Las acciones de armonía y estructura de WorkView; se apoyan en `paths`, `runner`, `score_view`, `multitrack`,
    `view_settings` y `task_requested` de la vista."""

    chords_document: ChordsDocument | None = None
    structure_document: StructureDocument | None = None

    # Lectura de los archivos -------------------------------------------------------------------------------------
    def load_harmony(self) -> None:
        """Lee los acordes y las secciones de la obra abierta y los reparte a la vista Notes y a la multipista; lo que
        no existe o no se puede leer queda vacío (un archivo dañado se avisa)."""
        self.chords_document = self._read_harmony_file("chords", self.paths and self.paths.chords_file, read_chords_file)
        self.structure_document = self._read_harmony_file("structure", self.paths and self.paths.structure_file,
                                                          read_structure_file)
        self.score_view.set_chords(self.chords_document)
        self._apply_chord_options()
        self.multitrack.set_sections([] if self.structure_document is None else self.structure_document.sections)

    def _read_harmony_file(self, name: str, path, read: Callable):
        if path is None or not path.is_file():
            return None
        try:
            return read(path)
        except CodedError as error:
            logger.warning("No se pudo leer %s de %s: %s", name, path, error)
            self.message_posted.emit(exception_text(error))
            return None

    def apply_chord_view_settings(self) -> None:
        """Las opciones de acordes guardadas en view.json llegan a la vista Notes y a la multipista."""
        view = self.view_settings
        self.score_view.set_chord_options(view.chord_source, view.chord_style, view.is_chord_simplified)
        self._apply_chord_options()

    def _apply_chord_options(self) -> None:
        view = self.view_settings
        self.multitrack.set_chord_style(view.chord_style, view.is_chord_simplified)
        self.multitrack.set_audio_chords(self.chords_document if view.chord_source == "audio" else None)
        key = None if self.chords_document is None else document_key(self.chords_document)
        self.strings.set_chord_style(key or (find_key(view.staff_key) if view.staff_key else None), view.chord_style,
                                     view.is_chord_simplified)
        self.strings.set_chord_symbols(chord_symbols_by_duration(self.chords_document), key)

    def on_chord_options_chosen(self, source: str, style: str, is_simplified: bool) -> None:
        view = self.view_settings
        view.chord_source, view.chord_style, view.is_chord_simplified = source, style, is_simplified
        self._apply_chord_options()
        self._save_view_settings()

    # Pedir las etapas --------------------------------------------------------------------------------------------
    def analyze_chords(self) -> None:
        if self.paths is not None:
            self.task_requested.emit(self.runner.stage_task(self.paths.root, CHORDS_STAGE, self.work_title()))

    def analyze_structure(self) -> None:
        """Encola las secciones; si faltan los acordes, antes los lee (las etiquetas se apoyan en ellos)."""
        if self.paths is None:
            return
        root = self.paths.root
        has_chords = self.paths.chords_file.is_file()

        def enqueue() -> list:
            stages = (STRUCTURE_STAGE,) if has_chords else (CHORDS_STAGE, STRUCTURE_STAGE)
            return [self.runner.run_stage(root, stage) for stage in stages]

        self.task_requested.emit(TaskRequest(root, self.work_title(), lambda: task_heading(STRUCTURE_STAGE, False),
                                             enqueue, stages=(STRUCTURE_STAGE,)))

    def reload_harmony_after_job(self, job) -> None:
        if job.stage in (CHORDS_STAGE, STRUCTURE_STAGE) and job.status == JobStatus.DONE:
            self.load_harmony()

    # Corregir las secciones --------------------------------------------------------------------------------------
    def rename_section_at(self, index: int) -> None:
        """Pregunta el nombre nuevo de la sección `index` de la regla y lo guarda."""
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
                logger.error("No se pudieron guardar las secciones de %s: %s", self.paths.root, error)
                self.message_posted.emit(translate("WorkView", "Could not save the sections: {error}")
                                         .format(error=exception_text(error)))
        self.load_harmony()

    # Paleta de comandos ------------------------------------------------------------------------------------------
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
        entries.append(("harmony:simplified", translate("Harmony", "Simplify the chords"),
                        lambda: self.score_view.notes_view.chord_controls.toggle_simplified()))
        return [PaletteCommand(command_id, label, group, run) for command_id, label, run in entries]
