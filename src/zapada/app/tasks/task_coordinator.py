"""Owns the progress sessions of the main window: imports, task requests, their dialogs and the follow-up of each
finished job."""
from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QMessageBox, QWidget

from zapada.app.dialogs.singing_terms import (
    INSTALL_ADDON_STAGE,
    confirm_singing_terms,
    install_voice_arguments,
    is_voice_install_queued,
)
from zapada.app.tasks.error_messages import exception_text
from zapada.app.tasks.import_session import ImportSession, NewWorkRequest
from zapada.app.tasks.jobs import Job, JobQueue, JobStatus
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.task_progress import TaskProgressDialog
from zapada.app.tasks.task_session import TaskRequest, TaskSession
from zapada.app.ui.toasts import ToastHost
from zapada.errors import CodedError
from zapada.lyrics.document import is_lyrics_edited
from zapada.runtime import addons
from zapada.structure.document import is_structure_edited
from zapada.works import library, pipeline
from zapada.works.stages import FETCH_STAGE, LYRICS_STAGE, STRUCTURE_STAGE
from zapada.works.work import WorkPaths

if TYPE_CHECKING:
    from zapada.app.library.library_view import LibraryView

logger = logging.getLogger(__name__)


class TaskCoordinator(QObject):
    """Starts imports and tasks, keeps one progress dialog per session and drives each session as its jobs finish.

    A session and its dialog live in a single dict, so forgetting one forgets both. Dialogs are children of
    `window`, which also parents the message boxes. The window is reached through the Qt parent and asked to open a
    work through a signal, never kept in an attribute: the window owns the coordinator, and a reference back would be
    a cycle that keeps the closed window alive until a garbage collection.
    """

    work_open_requested = Signal(Path)

    def __init__(self, window: QWidget, queue: JobQueue, runner: PipelineRunner, library_view: LibraryView,
                 toasts: ToastHost) -> None:
        super().__init__(window)
        self.queue = queue
        self.runner = runner
        self.library_view = library_view
        self.toasts = toasts
        self.dialogs: dict[TaskSession, TaskProgressDialog] = {}

    @property
    def window(self) -> QWidget:
        return self.parent()

    @property
    def sessions(self) -> list[TaskSession]:
        """The live sessions, oldest first."""
        return list(self.dialogs)

    def start_import(self, request: NewWorkRequest) -> ImportSession | None:
        """Queue the fetch of a new work and open its progress dialog; the pipeline continues by itself when the
        fetch ends. A request that does not say whether "other" is split now follows the setting."""
        if request.is_others_separation_wanted is None:
            request = replace(request, is_others_separation_wanted=self.runner.settings.is_others_separation_at_import)
        if request.is_singing_wanted and not confirm_singing_terms(self.runner.settings, self.window):
            request = replace(request, is_singing_wanted=False)
        try:
            target = self._target_folder(request)
        except library.LibraryError as error:
            QMessageBox.warning(self.window, self.tr("New work"), self.tr(
                "Could not prepare the folder for the new work.\n\nDetails: {detail}").format(
                detail=exception_text(error)))
            return None
        arguments = ["fetch", request.source, str(target)]
        if request.name:
            arguments += ["--title", request.name]
        if not request.is_video_wanted:
            arguments.append("--audio-only")
        if not request.is_lyrics_wanted:
            arguments.append("--no-lyrics")
        if not request.is_others_separation_wanted:
            arguments.append("--others-on-demand")
        if request.is_singing_wanted:
            arguments.append("--sing-lyrics")
        title = request.name or request.source
        label = self.tr("Import: {name}").format(name=title)
        job = self.queue.enqueue(label, arguments, target, FETCH_STAGE, work_title=title)
        is_voice_missing = addons.find_openutau() is None and not is_voice_install_queued(self.queue.jobs)
        if request.is_singing_wanted and is_voice_missing:
            # A job without a work holds the ones queued after it: the steps that follow the import, the sung lyrics
            # among them, wait for the voice.
            self.queue.enqueue(self.tr("Install the synthetic voice"), install_voice_arguments(),
                               stage=INSTALL_ADDON_STAGE)
        return self.begin_import_session(request, title, target, job)

    def begin_import_session(self, request: NewWorkRequest, title: str, target: Path, job: Job) -> ImportSession:
        """Build the session of an import (a new work or a recreated one) and open its progress dialog."""
        session = ImportSession(self.queue, self.runner, request, title, target, job, self.window)
        session.is_promotion_pending = not request.is_quick and not request.name
        session.on_finish = lambda: self.work_open_requested.emit(session.root)
        self._show_task_dialog(session)
        return session

    def start_task(self, request: TaskRequest) -> TaskSession | None:
        """Queue what an action asks for (generate the score, redo a step...) and open its progress dialog, the same
        one an import uses. With nothing to queue nothing opens; a failure is reported."""
        if not self._confirm_lyrics_replacement(request) or not self._confirm_structure_replacement(request):
            return None
        self._forget_finished_tasks(request.root)
        try:
            jobs = request.enqueue()
        except (OSError, ValueError, CodedError) as error:
            logger.error("Could not queue \"%s\": %s", request.title, error)
            self.toasts.show_message(lambda failure=error: exception_text(failure), "error")
            return None
        if not jobs:
            return None
        session = TaskSession.from_request(self.queue, self.runner, request, jobs, self.window)
        self._show_task_dialog(session)
        return session

    def show_task_progress(self, root: Path) -> None:
        """Reopen the dialog of the action of that work (from its card or from the jobs panel)."""
        session = next((session for session in reversed(self.sessions) if session.root == root
                        or any(job.work_root == root for job in session.jobs)), None)
        if session is None:
            self.toasts.show_message(self.tr("There is nothing in progress for this work."), "info")
            return
        dialog = self.dialogs[session]
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def forget_root(self, root: Path) -> None:
        """Drop every session of a work that no longer exists (it went to the trash)."""
        for session in [session for session in self.dialogs if session.root == root]:
            self._forget(session)

    def advance(self, job: Job) -> None:
        """Move the session that owns `job` forward after the job ended."""
        session = next((session for session in self.dialogs if session.owns(job)), None)
        if session is None:
            return
        session.refresh_follow_ups(job)
        if isinstance(session, ImportSession):
            if job is session.fetch_job and job.status == JobStatus.DONE:
                session.start_pipeline()
            else:
                session.continue_after(job)
            self._promote_when_idle(session)
        else:
            session.continue_after(job)
        if (not isinstance(session, ImportSession) and session.finishes_itself and session.is_succeeded
                and not session.has_finished):
            session.finish()
            self.dialogs[session].close()
        self._forget_if_finished(session)

    def on_milestone(self, job: Job, milestone: str) -> None:
        """The fetch left the audio ready: the steps that only need it start while the video keeps downloading."""
        session = next((session for session in self.dialogs
                        if isinstance(session, ImportSession) and session.fetch_job is job), None)
        if session is not None and milestone == pipeline.AUDIO_MILESTONE:
            session.start_early_pipeline()

    def ask_lyrics_replacement(self) -> bool:
        return QMessageBox.question(
            self.window, self.tr("Replace the corrected lyrics?"),
            self.tr("You corrected these lyrics by hand. Doing the lyrics again replaces them and the corrections are "
                    "lost (a copy stays in the backups folder of the work). Continue?")
        ) == QMessageBox.StandardButton.Yes

    @staticmethod
    def _target_folder(request: NewWorkRequest) -> Path:
        if request.is_quick or not request.name:
            return library.quick_dir_for()
        return library.project_dir_for(request.name)

    def _confirm_lyrics_replacement(self, request: TaskRequest) -> bool:
        """The single gate for every action that redoes the lyrics (the Redo button of the jobs panel, the Work panel,
        the palette, "Complete missing steps"): hand-corrected lyrics that the action would overwrite are asked
        about first."""
        if LYRICS_STAGE not in request.stages or not is_lyrics_edited(WorkPaths(request.root).lyrics_file):
            return True
        return self.ask_lyrics_replacement()

    def _confirm_structure_replacement(self, request: TaskRequest) -> bool:
        """The same for the song sections: hand-corrected sections (renamed or with a moved boundary) that the action
        would redo are asked about first."""
        if STRUCTURE_STAGE not in request.stages or not is_structure_edited(WorkPaths(request.root).structure_file):
            return True
        return QMessageBox.question(
            self.window, self.tr("Replace the corrected sections?"),
            self.tr("You corrected the song sections by hand. Finding them again replaces them and the corrections "
                    "are lost (a copy stays in the backups folder of the work). Continue?")
        ) == QMessageBox.StandardButton.Yes

    def _show_task_dialog(self, session: TaskSession) -> None:
        dialog = TaskProgressDialog(session, self.window)
        self.dialogs[session] = dialog
        dialog.finished.connect(lambda _result: self._forget_if_finished(session))
        dialog.show()

    def _forget(self, session: TaskSession) -> None:
        self.dialogs.pop(session).deleteLater()
        session.deleteLater()

    def _forget_if_finished(self, session: TaskSession) -> None:
        """A session that succeeded and whose dialog is closed has nothing left to show. A failed import stays: its
        card and the jobs panel reopen it to see the error."""
        dialog = self.dialogs.get(session)
        if dialog is not None and session.is_succeeded and not dialog.isVisible() \
                and not (isinstance(session, ImportSession) and session.is_promotion_pending):
            self._forget(session)

    def _forget_finished_tasks(self, root: Path) -> None:
        """The finished actions of the work whose dialog is closed are not kept; only an import reopens from its
        card."""
        for session in [session for session, dialog in self.dialogs.items() if not isinstance(session, ImportSession)
                        and session.root == root and not session.is_active and not dialog.isVisible()]:
            self._forget(session)

    def _promote_when_idle(self, session: ImportSession) -> None:
        """An import without a name becomes a project (titled after the video) once none of its jobs is running or
        queued: moving the folder earlier would leave the running steps without their work."""
        if not session.is_fetch_done or session.has_unfinished_jobs or session.pending_stages \
                or session.has_follow_up:
            return
        if not session.is_promotion_pending:
            return
        session.is_promotion_pending = False
        target = self._promote_to_project(session.root)
        self.library_view.refresh()
        entry = library.read_work_entry(target, is_quick=library.is_quick_work(target))
        session.update_work(target, entry.title if entry else session.title)

    def _promote_to_project(self, quick_target: Path) -> Path:
        """Without an explicit name the project takes the title of the video."""
        entry = library.read_work_entry(quick_target, is_quick=True)
        if entry is None:
            return quick_target
        try:
            return library.convert_quick_to_project(quick_target, entry.title)
        except (library.LibraryError, OSError) as error:
            logger.error("Could not create the project from %s: %s", quick_target, error)
            QMessageBox.warning(self.window, self.tr("Create project"), self.tr(
                "Could not create the project: the work stays as a quick work in {path}.\n\nDetails: {error}").format(
                error=exception_text(error), path=quick_target))
            return quick_target
