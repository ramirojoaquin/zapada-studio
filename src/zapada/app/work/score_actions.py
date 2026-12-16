"""The score in one click: view the PDF or export it (PDF, MusicXML, MIDI) from the bar of the work and from the card
in the library, with the same path.

If the score is missing or outdated (the notes or the corrected hands changed) there is no error: the step that builds
it is queued, the progress dialog shows and, when it ends well, the chosen action runs.

The PDF needs MuseScore, an optional add-on: without it the score is built with no PDF and asking for the PDF offers
to install it (`addon_requested`); once it is installed the next request engraves the missing PDF.
"""
from __future__ import annotations

import logging
import shutil
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QWidget

from zapada.app.dialogs.file_folders import FileKind, ask_save_file
from zapada.app.dialogs.score_export_dialog import score_job_label
from zapada.app.settings import AppSettings
from zapada.app.tasks.error_messages import exception_text
from zapada.app.tasks.jobs import Job
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.step_labels import GENERATE_SCORE_LABEL, task_heading
from zapada.app.tasks.task_session import TaskRequest
from zapada.app.ui.live_text import translate
from zapada.app.viewers.score.score_view import ScoreSources
from zapada.runtime import addons
from zapada.works import library, pipeline
from zapada.works.media import MediaKind, work_kind
from zapada.works.pipeline import StageStatus
from zapada.works.score_export import FORMAT_PDF, ScoreExportRequest
from zapada.works.score_export import build_arguments as score_export_arguments
from zapada.works.stages import EXPORT_SCORE_STAGE, IMPORT_SCORE_STAGE, SCORE_STAGE
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)


class ScoreFormat(Enum):
    PDF = "pdf"
    MUSICXML = "musicxml"
    MIDI = "mid"


FORMAT_NAMES = {ScoreFormat.PDF: "PDF", ScoreFormat.MUSICXML: "MusicXML", ScoreFormat.MIDI: "MIDI"}


def open_with_system(path: Path) -> bool:
    """Opens the file with the default application of the system."""
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def format_filter(score_format: ScoreFormat) -> str:
    return {
        ScoreFormat.PDF: translate("ScoreActions", "PDF (*.pdf)"),
        ScoreFormat.MUSICXML: translate("ScoreActions", "MusicXML (*.musicxml)"),
        ScoreFormat.MIDI: translate("ScoreActions", "MIDI (*.mid)"),
    }[score_format]


class ScoreActions(QObject):
    """`task_requested` asks to open the progress dialog (the main window handles it), `message_posted(text, kind)`
    tells the user something and `addon_requested(addon)` asks to offer installing an add-on the action needs."""

    task_requested = Signal(object)
    message_posted = Signal(str, str)
    addon_requested = Signal(str)

    def __init__(self, runner: PipelineRunner, settings: AppSettings, parent_widget: QWidget) -> None:
        super().__init__(parent_widget)
        self.runner = runner
        self.settings = settings

    def view(self, root: Path, title: str) -> None:
        """Opens the PDF of the score with the system, building it first if needed."""
        self._with_pdf(Path(root), title, lambda paths: self._open_pdf(paths),
                       lambda: translate("ScoreActions", "View score"))

    def export(self, root: Path, title: str, score_format: ScoreFormat) -> None:
        """Asks where to save and copies the PDF, the MusicXML or the MIDI; the PDF and the MusicXML are built first if
        needed. The MIDI comes from the default notes and does not need the score."""
        root = Path(root)
        if score_format == ScoreFormat.MIDI:
            self._export_midi(root, title)
            return
        with_score = self._with_pdf if score_format == ScoreFormat.PDF else self._with_score
        with_score(root, title, lambda paths: self._save_copy(paths, title, score_format),
                   lambda: translate("ScoreActions", "Export {format}...").format(format=FORMAT_NAMES[score_format]))

    def export_to_folder(self, root: Path, title: str, request: ScoreExportRequest) -> None:
        """Export score dialogs: queues the `export-score` job. A work transcribed from audio or MIDI is engraved again
        from its notes, so it needs no draft score, only MuseScore for the PDF (offered as an add-on when missing). A
        score work exports its imported score: it is made first if missing (the PDF too, when it is asked for)."""
        root = Path(root)
        paths = WorkPaths(root)
        if not self.is_score_work(paths):
            if FORMAT_PDF in request.formats and not addons.is_musescore_available():
                self.addon_requested.emit(addons.MUSESCORE)
                return
            self._enqueue_score_export(root, title, request)
            return
        with_score = self._with_pdf if FORMAT_PDF in request.formats else self._with_score
        with_score(root, title, lambda _paths: self._enqueue_score_export(root, title, request),
                   lambda: translate("ScoreActions", "Export score..."))

    def _enqueue_score_export(self, root: Path, title: str, request: ScoreExportRequest) -> None:
        self.runner.queue.enqueue(score_job_label(title), score_export_arguments(request), root, EXPORT_SCORE_STAGE,
                                  work_title=title)
        self.message_posted.emit(translate("ScoreActions", "Exporting the score to {path}: follow it in the Jobs "
                                                           "panel").format(path=request.output_dir), "info")

    def show_in_view(self, root: Path, title: str, show) -> None:
        """For the viewer of the work: if the score is missing it builds it with the progress dialog and, when it ends
        well, calls `show(paths)`."""
        self._with_score(Path(root), title, show, lambda: translate("ScoreActions", "Show the score"))

    def score_sources(self, paths: WorkPaths) -> ScoreSources | None:
        """The files the viewer builds the score and its timing from; None while there is no MusicXML yet."""
        musicxml = self.score_file(paths, ScoreFormat.MUSICXML)
        if not musicxml.is_file():
            return None
        notes = paths.notes_file(musicxml.stem) if self.is_score_work(paths) else None
        source = musicxml.stem
        return ScoreSources(musicxml, paths.tempo_file(source), paths.midi_file(source), notes,
                            paths.parts_file(source),
                            paths.sync_file(source), paths.markers_file)

    def score_file(self, paths: WorkPaths, score_format: ScoreFormat) -> Path:
        """The file of the score: the imported one (a score work) or the one built from the notes."""
        if self.is_score_work(paths):
            return paths.score_file(pipeline.imported_score_source(paths), score_format.value)
        return paths.score_file(pipeline.default_score_source(paths), score_format.value)

    def is_score_work(self, paths: WorkPaths) -> bool:
        return work_kind(pipeline.read_work_document(paths)) == MediaKind.SCORE

    def _with_score(self, root: Path, title: str, action, final_label) -> None:
        paths = WorkPaths(root)
        document = pipeline.read_work_document(paths)
        state = pipeline.derive_stage_state(paths, SCORE_STAGE, work_kind(document))
        if state.status == StageStatus.DONE or self.is_score_work(paths):
            action(paths)
            return
        if state.status == StageStatus.NOT_APPLICABLE:
            self.message_posted.emit(translate("ScoreActions", "This work cannot make a score."), "info")
            return
        self.task_requested.emit(TaskRequest(
            root, title, lambda: task_heading(SCORE_STAGE, False), lambda: self._enqueue_score(root, title),
            final_label, lambda: action(WorkPaths(root)), finishes_itself=True))

    def _with_pdf(self, root: Path, title: str, action, final_label) -> None:
        """Like `_with_score` for what needs the PDF. Without a PDF and without MuseScore it offers the add-on; with
        MuseScore and a finished score that has no PDF, it engraves it by running the step that builds the score again
        (the original file again, in a score work)."""
        paths = WorkPaths(root)
        if self.score_file(paths, ScoreFormat.PDF).is_file():
            self._with_score(root, title, action, final_label)
        elif not addons.is_musescore_available():
            self.addon_requested.emit(addons.MUSESCORE)
        elif self.is_score_work(paths):
            original = paths.find_original()
            if original is None or not self.score_file(paths, ScoreFormat.MUSICXML).is_file():
                action(paths)
                return
            self._rebuild_score(root, title, IMPORT_SCORE_STAGE, original, action, final_label)
        elif pipeline.derive_stage_state(paths, SCORE_STAGE, work_kind(pipeline.read_work_document(paths))
                                         ).status == StageStatus.DONE:
            self._rebuild_score(root, title, SCORE_STAGE, None, action, final_label)
        else:
            self._with_score(root, title, action, final_label)

    def _rebuild_score(self, root: Path, title: str, stage: str, score_file: Path | None, action, final_label) -> None:
        self.task_requested.emit(TaskRequest(
            root, title, lambda: task_heading(stage, True),
            lambda: [self.runner.run_stage(root, stage, score_file=score_file)],
            final_label, lambda: action(WorkPaths(root)), finishes_itself=True))

    def _enqueue_score(self, root: Path, title: str) -> list[Job]:
        """Queues the score and, if there are no notes to build it from yet, first what produces them."""
        states = self.runner.states(root)
        missing = pipeline.missing_requirements(SCORE_STAGE, states, self.runner.queue.active_stages(root))
        if not missing:
            return [self.runner.run_stage(root, SCORE_STAGE)]
        group = self.runner.run_full_pipeline(root, [*missing, SCORE_STAGE], title, GENERATE_SCORE_LABEL)
        return group.jobs

    def _open_pdf(self, paths: WorkPaths) -> None:
        pdf = self.score_file(paths, ScoreFormat.PDF)
        if not pdf.is_file():
            self.message_posted.emit(translate("ScoreActions", "The score has no PDF yet."), "error")
        elif not open_with_system(pdf):
            logger.error("The system could not open %s", pdf)
            self.message_posted.emit(translate("ScoreActions", "The system could not open {path}").format(path=pdf),
                                     "error")

    @staticmethod
    def _suggest_name(title: str, extension: str, suffix: str = "") -> str:
        return f"{library.sanitize_work_name(title)}{suffix}.{extension}"

    def _save_copy(self, paths: WorkPaths, title: str, score_format: ScoreFormat) -> None:
        source = self.score_file(paths, score_format)
        if not source.is_file():
            self.message_posted.emit(translate("ScoreActions", "The score has no {format} file yet.").format(
                format=FORMAT_NAMES[score_format]), "error")
            return
        self._copy_to_chosen(source, self._suggest_name(title, score_format.value), score_format)

    def _export_midi(self, root: Path, title: str) -> None:
        paths = WorkPaths(root)
        source = library.pick_default_source(library.list_midi_sources(paths), self.settings.default_source)
        if source is None:
            self.message_posted.emit(translate("ScoreActions", "There are no transcribed notes to export yet."),
                                     "info")
            return
        self._copy_to_chosen(paths.midi_file(source), self._suggest_name(title, "mid", f"-{source}"),
                             ScoreFormat.MIDI)

    def _copy_to_chosen(self, source: Path, file_name: str, score_format: ScoreFormat) -> None:
        kind = FileKind.MIDI if score_format is ScoreFormat.MIDI else FileKind.SCORE
        target = ask_save_file(self.parent(), self.settings, kind, translate("ScoreActions", "Export score"),
                               file_name, format_filter(score_format))
        if target is None:
            return
        try:
            shutil.copyfile(source, target)
        except OSError as error:
            logger.error("Could not export %s to %s: %s", source, target, error)
            self.message_posted.emit(translate("ScoreActions", "Could not export the score: {error}").format(
                error=exception_text(error)), "error")
            return
        self.message_posted.emit(translate("ScoreActions", "Score exported to {path}.").format(path=target),
                                 "success")
