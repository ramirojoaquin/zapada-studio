"""Actions of the open work that queue jobs: pipeline steps, separating the instruments, transcribing a track, the
score, the tempo, cleaning the audio and converting the work into a project, and what is refreshed when they end."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QInputDialog, QMessageBox

from zapada.app.dialogs.clean_audio_dialog import CleanAudioDialog, clean_job_label
from zapada.app.dialogs.mode_change_dialog import ModeChangeDialog
from zapada.app.tasks.error_messages import exception_text
from zapada.app.tasks.jobs import Job, JobStatus
from zapada.app.tasks.mode_decision_dialog import mode_name
from zapada.app.tasks.pipeline_view import ask_score_file
from zapada.app.ui.dialog_runner import run_dialog
from zapada.app.ui.live_text import translate
from zapada.app.work.score_actions import ScoreActions, ScoreFormat
from zapada.score.score_report import MAX_TEMPO_BPM, MIN_TEMPO_BPM, read_report, tempo_bpm
from zapada.works import library, pipeline
from zapada.works.clean_audio import CleanOptions
from zapada.works.clean_audio import build_arguments as clean_audio_arguments
from zapada.works.media import MediaKind
from zapada.works.modes import mode_value
from zapada.works.pipeline import CLEAN_AUDIO_STAGE
from zapada.works.stages import BEATS_STAGE, IMPORT_SCORE_STAGE

if TYPE_CHECKING:
    from zapada.app.work.work_view_host import WorkViewHost
else:
    WorkViewHost = object

logger = logging.getLogger(__name__)


class WorkActionsMixin(WorkViewHost):
    """The actions of WorkView that run in the job queue."""

    def _init_actions_state(self) -> None:
        self.score_actions = ScoreActions(self.runner, self.settings, self)
        self.clean_audio_dialog: CleanAudioDialog | None = None
        # A full pipeline adds about 10 jobs at once: their refreshes of "Complete what is missing" become one.
        self._missing_steps_timer = QTimer(self)
        self._missing_steps_timer.setSingleShot(True)
        self._missing_steps_timer.setInterval(0)
        self._missing_steps_timer.timeout.connect(self._refresh_missing_steps)

    def _connect_actions_signals(self) -> None:
        panel = self.actions_panel
        panel.run_step_requested.connect(self.run_step)
        panel.run_pipeline_requested.connect(self.run_pipeline)
        panel.import_score_requested.connect(self.import_score)
        panel.tempo_requested.connect(self.change_tempo)
        panel.separate_requested.connect(self.separate_instruments)
        panel.mode_change_requested.connect(self.change_mode)
        panel.convert_requested.connect(self.convert_to_project)
        panel.clean_audio_requested.connect(self.open_clean_audio_dialog)
        self.score_actions.task_requested.connect(self.task_requested)
        self.score_actions.message_posted.connect(lambda text, _kind: self.message_posted.emit(text))
        toolbar = self.stage.roll_toolbar
        toolbar.score_view_requested.connect(self.view_score)
        toolbar.score_export_requested.connect(self.export_score)
        self.score_view.generate_requested.connect(self._generate_score_for_view)
        self.stage_slots.stage_task_requested.connect(self.run_step)
        self.note_choices.engine_transcription_requested.connect(self._transcribe_with_engine)
        self.queue.job_finished.connect(self._on_job_finished)
        self.queue.job_added.connect(self._schedule_missing_steps)
        self.queue.job_added.connect(self._refresh_transcriptions)
        self.queue.job_changed.connect(self._refresh_transcriptions)
        self.mix.transcribe_requested.connect(self.stage_slots.transcribe)
        self.multitrack.transcribe_requested.connect(self.stage_slots.transcribe)

    def open_clean_audio_dialog(self) -> None:
        """Clean audio: the dialog with A/B and discard; "Clean" queues the clean-audio job and, when it
        ends, the dialog is refreshed (`_on_job_finished`). The cleaned audio is kept apart: the original stays."""
        if self.paths is None:
            return
        is_running = CLEAN_AUDIO_STAGE in self.queue.active_stages(self.paths.root)
        self.clean_audio_dialog = CleanAudioDialog(self.paths, is_running, self)
        self.clean_audio_dialog.clean_requested.connect(self._enqueue_clean_audio)
        self.clean_audio_dialog.open()

    def _enqueue_clean_audio(self, options: CleanOptions) -> None:
        self.queue.enqueue(clean_job_label(self.work_title()), clean_audio_arguments(options, self.paths.root),
                           self.paths.root, CLEAN_AUDIO_STAGE, work_title=self.work_title())
        self.clean_audio_dialog.set_is_running(True)

    def run_step(self, step: str) -> None:
        if self.paths is None:
            return
        self.task_requested.emit(self.runner.stage_task(self.paths.root, step, self.work_title()))

    def run_pipeline(self) -> None:
        if self.paths is None:
            return
        self.task_requested.emit(self.runner.remaining_task(self.paths.root, self.work_title()))

    def detect_beats(self) -> None:
        """"Detect the beat" of the metronome: queues the beats step."""
        self.run_step(BEATS_STAGE)

    def separate_instruments(self) -> None:
        if self.paths is None:
            return
        self.task_requested.emit(self.runner.separate_task(self.paths.root, self.work_title()))

    def change_mode(self) -> None:
        """"Change the mode..." of the Work panel: the dialog says what the new mode recomputes and keeps;
        confirming records the mode and queues only the steps that depend on it. The parts, the lyrics language and
        the action itself follow the new mode at once."""
        if self.paths is None:
            return
        current = mode_value(pipeline.read_stored_mode_document(self.paths))
        dialog = ModeChangeDialog(self.paths, current, self.work_kind or MediaKind.VIDEO, self)
        if not run_dialog(dialog):
            return
        self.task_requested.emit(self.runner.mode_change_task(self.paths.root, self.work_title(),
                                                               dialog.chosen_mode()))
        self.stage_slots.refresh_parts()
        self.stage_slots.refresh_bars()
        self._refresh_separate_action()

    def _refresh_mode_action(self) -> None:
        """The mode of a recorded work and "Change the mode...", which waits while the work has jobs in the queue
        (the plan is read from the files the running steps are writing)."""
        if self.work_kind not in (MediaKind.VIDEO, MediaKind.AUDIO):
            self.actions_panel.set_mode(None)
            return
        mode = mode_value(pipeline.read_stored_mode_document(self.paths))
        self.actions_panel.set_mode((lambda: mode_name(mode)) if mode else "",
                                    self.queue.has_active_jobs(self.paths.root))

    def _schedule_missing_steps(self, job: Job) -> None:
        """A job of the open work was queued: refresh once the burst of jobs added with it is over."""
        if self.paths is not None and job.work_root == self.paths.root:
            self._missing_steps_timer.start()

    def _refresh_missing_steps(self) -> None:
        """"Complete what is missing" of the Work panel: off, with its reason, if nothing is left to run in the open
        work (done again when it opens and every time the queue adds or finishes a job of it)."""
        self._missing_steps_timer.stop()
        if self.paths is None:
            return
        states = self.runner.states(self.paths.root)
        plan = pipeline.plan_remaining(states, self.queue.active_stages(self.paths.root))
        self.actions_panel.set_missing_steps(plan,
                                             not plan.steps and bool(pipeline.plan_remaining(states, set()).steps))
        self._refresh_mode_action()

    def _refresh_separate_action(self) -> None:
        """"Separate instruments" is offered in works with a recording that have no separated tracks yet."""
        if self.paths is None:
            return
        self._refresh_missing_steps()
        has_recording = self.work_kind in (MediaKind.VIDEO, MediaKind.AUDIO)
        self.actions_panel.set_can_separate(has_recording and not self.paths.stems_manifest_file.is_file())
        self._refresh_lyrics_language()

    def _on_job_finished(self, job: Job) -> None:
        if self.paths is None or job.work_root != self.paths.root:
            return
        if job.stage == CLEAN_AUDIO_STAGE:
            if self.clean_audio_dialog is not None:
                self.clean_audio_dialog.set_is_running(False)
            return
        if job.status != JobStatus.DONE:
            self._refresh_missing_steps()
            self._refresh_transcriptions()
            return
        self._refresh_after_new_notes()
        self.refresh_click_grid_after_job(job)
        self.reload_lyrics_after_job(job)
        self.reload_harmony_after_job(job)

    def _transcribe_with_engine(self, track: str, instrument: str, part_label: str, engine: str,
                                instrument_choice: str) -> None:
        if self.paths is not None:
            self.queue.enqueue_track_transcription(self.paths.root, track, instrument, part_label, self.work_title(),
                                                   engine=engine, instrument_choice=instrument_choice)

    def _refresh_transcriptions(self, job: Job | None = None) -> None:
        """The notes button of each row of the Tracks panel follows the queue: progress, error or notes ready
       ."""
        if self.paths is None or (job is not None and job.work_root != self.paths.root):
            return
        if self.stage_slots.refresh_parts_with_new_notes():
            self.stage_slots.refresh_bars()
            self.reload_sources(is_forced=True)
            self.multitrack.refresh_work()
        self.mix.panel.set_transcriptions(self.stage_slots.transcriptions())
        self.multitrack.refresh_transcriptions()

    def _refresh_score_sources(self, is_forced: bool = True) -> None:
        """The score viewer reads the files of the open work; without MusicXML it shows the button that creates it.
        Without forcing, nothing is set again if the files are still the same."""
        sources = None if self.paths is None else self.score_actions.score_sources(self.paths)
        if not is_forced and sources == self.score_view.sources:
            return
        self.score_view.set_sources(sources)

    def _generate_score_for_view(self) -> None:
        if self.paths is None:
            return
        self.score_actions.show_in_view(self.paths.root, self.work_title(),
                                        lambda _paths: self._refresh_score_sources())

    def view_score(self) -> None:
        if self.paths is not None:
            self.score_actions.view(self.paths.root, self.work_title())

    def export_score(self, extension: str) -> None:
        if self.paths is not None:
            self.score_actions.export(self.paths.root, self.work_title(), ScoreFormat(extension))

    def import_score(self) -> None:
        if self.paths is None:
            return
        score_file = ask_score_file(self)
        if score_file is not None:
            self.task_requested.emit(self.runner.stage_task(self.paths.root, IMPORT_SCORE_STAGE, self.work_title(),
                                                            score_file=score_file))

    def change_tempo(self) -> None:
        """Asks for the tempo of the score and applies it: rewrites the MIDI and the notes and renders the audio again
        with the progress dialog; when it ends the work opens again to play the new audio."""
        if self.paths is None or self.work_kind != MediaKind.SCORE:
            return
        title = translate("WorkView", "Tempo")
        if self.queue.has_active_jobs(self.paths.root):
            # The message reads whole without its title, which macOS does not show.
            QMessageBox.warning(self, title, translate(
                "WorkView", "The tempo cannot change while this work has jobs in progress: wait for them to finish."))
            return
        source = pipeline.imported_score_source(self.paths)
        current = tempo_bpm(read_report(self.paths.score_report_file(source))) or 120.0
        bpm, accepted = QInputDialog.getDouble(
            self, title, translate("WorkView", "Beats per minute (quarter notes):"), current, MIN_TEMPO_BPM,
            MAX_TEMPO_BPM, 1)
        if not accepted or bpm == current:
            return
        root = self.paths.root
        self.task_requested.emit(self.runner.tempo_task(root, self.work_title(), bpm,
                                                        lambda: self.open_work(root)))

    def convert_to_project(self) -> None:
        if self.paths is None or not self.is_quick:
            return
        title = translate("WorkView", "Convert to project")
        if self.queue.has_active_jobs(self.paths.root):
            QMessageBox.warning(self, title, translate(
                "WorkView", "The work cannot become a project while it has jobs in progress: wait for them to "
                            "finish."))
            return
        name, accepted = QInputDialog.getText(self, title, translate("WorkView", "Project name:"),
                                              text=self.work_title())
        if not accepted:
            return
        try:
            target = library.convert_quick_to_project(self.paths.root, name)
        except (library.LibraryError, OSError) as error:
            logger.error("Could not convert %s into a project: %s", self.paths.root, error)
            QMessageBox.warning(self, title, translate(
                "WorkView", "Could not convert the work into a project.\n\nDetails: {detail}").format(
                detail=exception_text(error)))
            return
        self.message_posted.emit(translate("WorkView", "Work converted to a project: {path}").format(path=target))
        self.work_converted.emit(target)
