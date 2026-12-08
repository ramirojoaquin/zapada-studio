"""La partitura en un clic: ver el PDF o exportarlo (PDF, MusicXML, MIDI) desde la barra de la obra y desde la
tarjeta de la biblioteca, con el mismo recorrido.

Si la partitura falta o quedó desactualizada (cambiaron las notas o las manos corregidas) no hay error: se encola el
paso que la genera, se muestra el diálogo de progreso y, al terminar bien, se hace la acción elegida.
"""
from __future__ import annotations

import logging
import shutil
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QWidget

from zapada.app.settings import AppSettings
from zapada.app.tasks.error_messages import exception_text
from zapada.app.tasks.jobs import Job
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.step_labels import GENERATE_SCORE_LABEL, task_heading
from zapada.app.tasks.task_session import TaskRequest
from zapada.app.viewers.score.score_view import ScoreSources
from zapada.works import library, pipeline
from zapada.works.media import MediaKind, work_kind
from zapada.works.pipeline import StageStatus
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)


def translate(context: str, text: str) -> str:
    """QCoreApplication.translate abreviado: lupdate extrae las llamadas translate("Contexto", "texto")."""
    return QCoreApplication.translate(context, text)


class ScoreFormat(Enum):
    PDF = "pdf"
    MUSICXML = "musicxml"
    MIDI = "mid"


FORMAT_NAMES = {ScoreFormat.PDF: "PDF", ScoreFormat.MUSICXML: "MusicXML", ScoreFormat.MIDI: "MIDI"}


def open_with_system(path: Path) -> bool:
    """Abre el archivo con la aplicación predeterminada del sistema."""
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def format_filter(score_format: ScoreFormat) -> str:
    return {
        ScoreFormat.PDF: translate("ScoreActions", "PDF (*.pdf)"),
        ScoreFormat.MUSICXML: translate("ScoreActions", "MusicXML (*.musicxml)"),
        ScoreFormat.MIDI: translate("ScoreActions", "MIDI (*.mid)"),
    }[score_format]


class ScoreActions(QObject):
    """`task_requested` pide abrir el diálogo de progreso (lo atiende la ventana principal) y `message_posted(texto,
    tipo)` avisa algo al usuario."""

    task_requested = Signal(object)
    message_posted = Signal(str, str)

    def __init__(self, runner: PipelineRunner, settings: AppSettings, parent_widget: QWidget) -> None:
        super().__init__(parent_widget)
        self.runner = runner
        self.settings = settings

    def view(self, root: Path, title: str) -> None:
        """Abre el PDF de la partitura con el sistema, generándolo antes si hace falta."""
        self._with_score(Path(root), title, lambda paths: self._open_pdf(paths),
                         lambda: translate("ScoreActions", "View score"))

    def export(self, root: Path, title: str, score_format: ScoreFormat) -> None:
        """Pregunta dónde guardar y copia el PDF, el MusicXML o el MIDI; el PDF y el MusicXML se generan antes si
        hacen falta. El MIDI sale de las notas por omisión y no pide la partitura."""
        root = Path(root)
        if score_format == ScoreFormat.MIDI:
            self._export_midi(root, title)
            return
        self._with_score(root, title, lambda paths: self._save_copy(paths, title, score_format),
                         lambda: translate("ScoreActions", "Export {format}...").format(format=FORMAT_NAMES[score_format]))

    def show_in_view(self, root: Path, title: str, show) -> None:
        """Para el visor de la obra: si falta la partitura la genera con el diálogo de progreso y, al terminar bien,
        llama a `show(paths)`."""
        self._with_score(Path(root), title, show, lambda: translate("ScoreActions", "Show the score"))

    def score_sources(self, paths: WorkPaths) -> ScoreSources | None:
        """Los archivos de los que el visor arma la partitura y su tiempo; None si todavía no hay MusicXML."""
        musicxml = self.score_file(paths, ScoreFormat.MUSICXML)
        if not musicxml.is_file():
            return None
        notes = paths.notes_file(musicxml.stem) if self.is_score_work(paths) else None
        return ScoreSources(musicxml, paths.score_dir / f"{musicxml.stem}.tempo.json", paths.midi_file(musicxml.stem), notes,
                            paths.score_dir / f"{musicxml.stem}.parts.json",
                            paths.score_dir / f"{musicxml.stem}.sync.json", paths.markers_file)

    def score_file(self, paths: WorkPaths, score_format: ScoreFormat) -> Path:
        """El archivo de la partitura: la que se importó (obra de partitura) o la que se arma de las notas."""
        if self.is_score_work(paths):
            return paths.score_dir / f"{pipeline.imported_score_source(paths)}.{score_format.value}"
        return paths.score_dir / f"{pipeline.score_source(paths) or pipeline.NOTE_SOURCE_ORDER[0]}.{score_format.value}"

    def is_score_work(self, paths: WorkPaths) -> bool:
        return work_kind(pipeline.read_work_document(paths)) == MediaKind.SCORE

    def _with_score(self, root: Path, title: str, action, final_label) -> None:
        paths = WorkPaths(root)
        document = pipeline.read_work_document(paths)
        state = pipeline.derive_stage_state(paths, "score", work_kind(document))
        if state.status == StageStatus.DONE or self.is_score_work(paths):
            action(paths)
            return
        if state.status == StageStatus.NOT_APPLICABLE:
            self.message_posted.emit(translate("ScoreActions", "This work cannot make a score."), "info")
            return
        self.task_requested.emit(TaskRequest(
            root, title, lambda: task_heading("score", False), lambda: self._enqueue_score(root, title),
            final_label, lambda: action(WorkPaths(root)), finishes_itself=True))

    def _enqueue_score(self, root: Path, title: str) -> list[Job]:
        """Encola la partitura y, si todavía no hay notas de dónde sacarla, antes lo que las produce."""
        states = self.runner.states(root)
        missing = pipeline.missing_requirements("score", states, self.runner.queue.active_stages(root))
        if not missing:
            return [self.runner.run_stage(root, "score")]
        group = self.runner.run_full_pipeline(root, [*missing, "score"], title, GENERATE_SCORE_LABEL)
        return group.jobs

    def _open_pdf(self, paths: WorkPaths) -> None:
        pdf = self.score_file(paths, ScoreFormat.PDF)
        if not pdf.is_file():
            self.message_posted.emit(translate("ScoreActions", "The score has no PDF yet."), "error")
        elif not open_with_system(pdf):
            logger.error("El sistema no pudo abrir %s", pdf)
            self.message_posted.emit(translate("ScoreActions", "The system could not open {path}").format(path=pdf),
                                     "error")

    def _suggest_path(self, title: str, extension: str, suffix: str = "") -> str:
        return str(Path.home() / f"{library.sanitize_work_name(title)}{suffix}.{extension}")

    def _save_copy(self, paths: WorkPaths, title: str, score_format: ScoreFormat) -> None:
        source = self.score_file(paths, score_format)
        if not source.is_file():
            self.message_posted.emit(translate("ScoreActions", "The score has no {format} file yet.").format(
                format=FORMAT_NAMES[score_format]), "error")
            return
        self._copy_to_chosen(source, self._suggest_path(title, score_format.value), score_format)

    def _export_midi(self, root: Path, title: str) -> None:
        paths = WorkPaths(root)
        source = library.pick_default_source(library.list_midi_sources(paths), self.settings.default_source)
        if source is None:
            self.message_posted.emit(translate("ScoreActions", "There are no transcribed notes to export yet."),
                                     "info")
            return
        self._copy_to_chosen(paths.midi_file(source), self._suggest_path(title, "mid", f"-{source}"),
                             ScoreFormat.MIDI)

    def _copy_to_chosen(self, source: Path, suggested: str, score_format: ScoreFormat) -> None:
        target, _filter = QFileDialog.getSaveFileName(self.parent(), translate("ScoreActions", "Export score"),
                                                      suggested, format_filter(score_format))
        if not target:
            return
        try:
            shutil.copyfile(source, target)
        except OSError as error:
            logger.error("No se pudo exportar %s a %s: %s", source, target, error)
            self.message_posted.emit(translate("ScoreActions", "Could not export the score: {error}").format(
                error=exception_text(error)), "error")
            return
        self.message_posted.emit(translate("ScoreActions", "Score exported to {path}.").format(path=target),
                                 "success")
