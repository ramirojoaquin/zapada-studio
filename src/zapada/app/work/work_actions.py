"""Actions of the open work that queue jobs: pipeline steps, separating the instruments, transcribing a track, the
score, the tempo and converting the work into a project, and what is refreshed when they end."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QInputDialog, QMessageBox

from zapada.app.tasks.error_messages import exception_text
from zapada.app.tasks.jobs import Job, JobStatus
from zapada.app.tasks.pipeline_view import ask_score_file
from zapada.app.ui.live_text import translate
from zapada.app.ui.workers import LatestTask
from zapada.app.viewers.viewer_catalog import STAFF_VIEWER
from zapada.app.viewers.viewer_menus import instrument_name
from zapada.app.work.reprocess_dialog import ReprocessDialog
from zapada.app.work.score_actions import ScoreActions, ScoreFormat
from zapada.app.work.singing_actions import SingingActions
from zapada.audio.mix_state import TrackSource
from zapada.score.score_report import MAX_TEMPO_BPM, MIN_TEMPO_BPM, read_report, tempo_bpm
from zapada.separation.stem_curation import read_confirmed_drums_kind
from zapada.singing.availability import SUNG_TRACK
from zapada.works import library, pipeline
from zapada.works.media import MediaKind
from zapada.works.stages import BEATS_STAGE, IMPORT_SCORE_STAGE, SING_LYRICS_STAGE
from zapada.works.step_versions import (
    outdated_by_version,
    plan_reprocess_sections,
    prepare_reprocess_inputs,
    report_steps,
)

if TYPE_CHECKING:
    from zapada.app.work.work_view_host import WorkViewHost
else:
    WorkViewHost = object

logger = logging.getLogger(__name__)


class WorkActionsMixin(WorkViewHost):
    """The actions of WorkView that run in the job queue."""

    def _init_actions_state(self) -> None:
        self.score_actions = ScoreActions(self.runner, self.settings, self)
        self.singing_actions = SingingActions(self.runner, self.queue, self.settings, self)
        # The lead vocals switch to the sung voice when the step the person asked for ends.
        self._is_sung_switch_pending = False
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
        panel.convert_requested.connect(self.convert_to_project)
        self.score_actions.task_requested.connect(self.task_requested)
        self.score_actions.message_posted.connect(lambda text, _kind: self.message_posted.emit(text))
        self.stage.score_button.score_view_requested.connect(self.view_score)
        self.stage.score_button.score_export_requested.connect(self.export_score)
        self.stage.part_score_export_requested.connect(self.open_part_score_export_dialog)
        self.score_view.generate_requested.connect(self._generate_score_for_view)
        for notation in self.stage.notations.values():
            notation.generate_requested.connect(self._generate_score_for_view)
        self.stage_slots.stage_task_requested.connect(self.run_step)
        self.note_choices.engine_transcription_requested.connect(self._transcribe_with_engine)
        self.queue.job_finished.connect(self._on_job_finished)
        self.queue.job_added.connect(self._schedule_missing_steps)
        self.queue.job_added.connect(self._refresh_transcriptions)
        self.queue.job_changed.connect(self._refresh_transcriptions)
        self.mix.transcribe_requested.connect(self.stage_slots.transcribe)
        self.multitrack.transcribe_requested.connect(self.stage_slots.transcribe)
        self.singing_actions.task_requested.connect(self.task_requested)
        self.mix.panel.sung_requested.connect(self.make_sung_lyrics)
        self.multitrack.dock.sung_requested.connect(self.make_sung_lyrics)
        self.queue.job_added.connect(self._on_singing_job)
        self.queue.job_finished.connect(self._on_singing_job)

    def make_sung_lyrics(self, _track: str = "") -> None:
        """"Make it sung by the synthetic voice", from the source menu or the Change sound menu of the lead vocals. When
        the step ends the track plays the sung voice."""
        if self.paths is not None and self.singing_actions.make(self.paths.root, self.work_title()):
            self._is_sung_switch_pending = True
            self.refresh_sung_offers()

    def refresh_sung_offers(self) -> None:
        """The source menu of the lead vocals, in the Tracks panel and the mixer, follows the sung track and its
        step."""
        player = self.mix.player
        offers = ({} if self.paths is None
                  else self.singing_actions.offers(self.paths, player.mix_track_ids(), player.has_sung_track))
        self.mix.panel.set_sung_offers(offers)
        self.multitrack.dock.set_sung_offers(offers)

    def _on_singing_job(self, job: Job) -> None:
        if self.paths is None or job.work_root != self.paths.root or job.stage != SING_LYRICS_STAGE:
            return
        if job.status == JobStatus.DONE and self._is_sung_switch_pending:
            self._is_sung_switch_pending = False
            player = self.mix.player
            player.refresh_sung_tracks()
            if player.has_sung_track(SUNG_TRACK):
                player.set_track_source(SUNG_TRACK, TrackSource.SUNG)
        elif job.status in (JobStatus.FAILED, JobStatus.CANCELLED):
            self._is_sung_switch_pending = False
        self.refresh_sung_offers()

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

    def _refresh_solo_instrument(self) -> None:
        """The Work panel says which instrument a solo recording was detected as (its part reads the original mix)."""
        solo = next((part for part in self.stage_slots.parts if part.is_solo), None)
        self.actions_panel.set_solo_instrument(
            (lambda: instrument_name(solo.instrument)) if solo is not None else None)

    def offer_reprocess(self) -> None:
        """A work that opens with steps made by older versions or missing: a notice offers to reprocess them (the ones
        already in the queue are left out). Its count is that of the steps the dialog checks."""
        if self.paths is None:
            return
        root = self.paths.root
        required = plan_reprocess_sections(self.paths, self.work_kind, self.queue.active_stages(root)).required
        if not required:
            return
        old = [report for report in outdated_by_version(report_steps(self.paths, self.work_kind), set())
               if report.stage in required]
        # `translate("WorkView", ...)`: a mixin's `self.tr` looks the text up under the class of the instance, while the
        # catalogs extract it under the mixin's own name, so no translation (nor English plural) would be found.
        if len(old) == len(required):
            text = translate("WorkView", "%n step(s) made by an older version", None, len(required))
        elif old:
            text = translate("WorkView", "%n step(s) made by an older version or missing", None, len(required))
        else:
            text = translate("WorkView", "%n step(s) out of date or missing", None, len(required))
        self.notice_posted.emit(text, "info", [(translate("WorkView", "Reprocess"), self.reprocess)])

    def reprocess(self) -> None:
        """Asks which steps to reprocess: the outdated and missing ones, checked, and apart the done steps that read
        them, which are redone only if what they read changes (step_versions.plan_reprocess_sections), and queues the
        chosen ones. The files the comparisons need are read in the background while the dialog is open."""
        if self.paths is None:
            return
        root = self.paths.root
        plan = plan_reprocess_sections(self.paths, self.work_kind, self.queue.active_stages(root))
        if not plan.required:
            return
        improved = {report.stage for report in outdated_by_version(report_steps(self.paths, self.work_kind), set())}
        dialog = ReprocessDialog(plan.required, improved, self, conditional=plan.conditional, is_checking=True,
                                  drums_kind=read_confirmed_drums_kind(self.paths.curation_file))
        inputs_task = LatestTask("read the inputs of the steps", self)
        inputs_task.finished.connect(lambda _result: dialog.finish_checking())
        inputs_task.failed.connect(lambda _message: dialog.finish_checking())
        inputs_task.start(prepare_reprocess_inputs, self.paths, plan)
        is_accepted = dialog.exec() == ReprocessDialog.DialogCode.Accepted
        inputs_task.cancel()
        inputs_task.deleteLater()
        if not is_accepted or not dialog.chosen_stages():
            return
        self.task_requested.emit(self.runner.reprocess_task(root, self.work_title(), dialog.chosen_stages(),
                                                            dialog.declined_stages(), dialog.forced_stages()))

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
        active_stages = self.queue.active_stages(self.paths.root)
        self.actions_panel.set_steps(report_steps(self.paths, self.work_kind), active_stages)
        plan = pipeline.plan_remaining(states, active_stages)
        self.actions_panel.set_missing_steps(plan,
                                             not plan.steps and bool(pipeline.plan_remaining(states, set()).steps),
                                             read_confirmed_drums_kind(self.paths.curation_file))

    def _refresh_separate_action(self) -> None:
        """"The steps and the lyrics section of the Work panel, after something that can change them."""
        if self.paths is None:
            return
        self._refresh_missing_steps()
        self._refresh_lyrics_language()

    def _on_job_finished(self, job: Job) -> None:
        if self.paths is None or job.work_root != self.paths.root:
            return
        self.note_lyrics_job_ended(job)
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
                                                   engine=engine or None, instrument_choice=instrument_choice)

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
        self.stage_slots.refresh_empty_states()
        self.multitrack.refresh_transcriptions()

    def _refresh_score_sources(self, is_forced: bool = True) -> None:
        """The score viewer reads the files of the open work; without MusicXML it shows the button that creates it.
        Without forcing, nothing is set again if the files are still the same."""
        sources = None if self.paths is None else self.score_actions.score_sources(self.paths)
        if not is_forced and sources == self.score_view.sources:
            return
        self.score_view.set_sources(sources)
        for notation in self.stage.notations.values():
            notation.set_sources(sources)

    def _generate_score_for_view(self) -> None:
        if self.paths is None:
            return
        self.score_actions.show_in_view(self.paths.root, self.work_title(),
                                        lambda _paths: self._refresh_score_sources())

    def view_score(self) -> None:
        if self.paths is not None:
            self.score_actions.view(self.paths.root, self.work_title())

    def export_score(self, extension: str) -> None:
        """The Score chip of the staff viewer: the PDF and the MusicXML are the score of the part it shows (with the
        choice of instrument); the MIDI, the work's notes."""
        if self.paths is None:
            return
        score_format = ScoreFormat(extension)
        if score_format == ScoreFormat.MIDI:
            self.score_actions.export(self.paths.root, self.work_title(), score_format)
        else:
            self.open_part_score_export_dialog(STAFF_VIEWER, score_format.value)

    def import_score(self) -> None:
        if self.paths is None:
            return
        score_file = ask_score_file(self, self.settings)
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
