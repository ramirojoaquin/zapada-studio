"""Acciones de la obra abierta que encolan trabajos: exportar video, pasos del pipeline, separar instrumentos, idioma
de la letra, transcripción por pista, partitura, tempo y convertir en proyecto."""
from __future__ import annotations

import logging
from dataclasses import asdict, replace

from PySide6.QtWidgets import QInputDialog, QMessageBox, QWidget

from zapada.app.dialogs.audio_export_dialog import AudioExportContext, AudioExportDialog, audio_job_label
from zapada.app.dialogs.clean_audio_dialog import CleanAudioDialog, clean_job_label
from zapada.app.dialogs.export_dialog import ExportContext, ExportDialog, video_job_label
from zapada.app.player.listening import ListeningMode
from zapada.app.tasks.error_messages import exception_text
from zapada.app.tasks.jobs import JobStatus
from zapada.app.tasks.pipeline_view import ask_score_file
from zapada.app.ui.live_text import translate
from zapada.app.viewers.note_index import build_note_arrays
from zapada.app.viewers.piano.keyboard import HandNoteIndex
from zapada.app.work.score_actions import ScoreFormat
from zapada.app.work.work_loader import assign_hands
from zapada.audio.takes import take_videos
from zapada.errors import CodedError
from zapada.lyrics.document import read_fixed_language, read_lyrics_language
from zapada.score.score_report import MAX_TEMPO_BPM, MIN_TEMPO_BPM, read_report, tempo_bpm
from zapada.works import library, pipeline
from zapada.works.audio_export import available_tracks
from zapada.works.audio_export import build_arguments as audio_export_arguments
from zapada.works.clean_audio import build_arguments as clean_audio_arguments
from zapada.works.media import MediaKind
from zapada.works.pipeline import CLEAN_AUDIO_STAGE, EXPORT_AUDIO_STAGE, EXPORT_VIDEO_STAGE, read_work_document
from zapada.works.video_export import background_video_path
from zapada.works.video_export import build_arguments as export_arguments

logger = logging.getLogger(__name__)


class WorkActionsMixin:
    """Las acciones de WorkView que corren en la cola de trabajos, y lo que se refresca cuando terminan."""

    def open_export_dialog(self) -> None:
        """Exportar video (VID-01): el diálogo con lo que hoy muestra el escenario; al aceptar, el trabajo export-video
        en el panel de trabajos (VID-04)."""
        if self.paths is None:
            return
        self.export_dialog = ExportDialog(self._export_context(), self)
        self.export_dialog.accepted.connect(self._enqueue_export)
        self.export_dialog.open()

    def _export_context(self) -> ExportContext:
        controller = self.controller
        has_loop = controller.loop_start is not None and controller.loop_end is not None
        sizes = self.settings.splitter_sizes(self.stage.roll_mode)
        return ExportContext(
            work_root=self.paths.root, title=self.work_title(), parts=tuple(self.stage_slots.parts),
            slots=self.stage.slots, my_track=self.stage_slots.my_track(),
            has_video=background_video_path(self.paths, read_work_document(self.paths)) is not None,
            loop=(controller.loop_start, controller.loop_end) if has_loop else None,
            speed_percent=controller.independent_speed_percent, transpose=controller.transpose_semitones,
            fine_semitones=controller.pitch_shift_semitones - controller.transpose_semitones, is_coupled=controller.is_coupled,
            gains=None if controller.is_original_active() else controller.current_source_gains(),
            pans={} if controller.is_original_active() else controller.current_source_pans(),
            equalizers={} if controller.is_original_active() else controller.current_source_eqs(),
            roll_mode=self.stage.roll_mode, lookahead_seconds=self.falling.lookahead(),
            piano_sizes=(sizes[2], sizes[3]) if sizes else None, split_sizes=self.view_settings.split_sizes,
            tablature_instrument=self.tablature_instrument_id, sources=tuple(self._shown_sources()),
            language=self.settings.language, karaoke_style=asdict(self.settings.karaoke_style),
            has_take_video=bool(take_videos(self.paths, self.takes.takes())))

    def _enqueue_export(self) -> None:
        request = self.export_dialog.request()
        self.queue.enqueue(video_job_label(self.work_title()), export_arguments(request), self.paths.root,
                           EXPORT_VIDEO_STAGE, work_title=self.work_title())
        self.message_posted.emit(translate(
            "WorkView", "Exporting the video to {path}: follow it in the Jobs panel").format(path=request.output))

    def open_audio_export_dialog(self) -> None:
        """Exportar audio (COMP-19): el diálogo con la mezcla de hoy y las pistas; al aceptar, el trabajo export-audio
        en el panel de trabajos."""
        if self.paths is None:
            return
        controller = self.controller
        has_loop = controller.loop_start is not None and controller.loop_end is not None
        is_original = controller.is_original_active()
        context = AudioExportContext(
            work_root=self.paths.root, title=self.work_title(), tracks=available_tracks(self.paths),
            loop=(controller.loop_start, controller.loop_end) if has_loop else None,
            speed_percent=controller.independent_speed_percent, transpose=controller.transpose_semitones,
            fine_semitones=controller.pitch_shift_semitones - controller.transpose_semitones,
            is_coupled=controller.is_coupled, gains=None if is_original else controller.current_source_gains(),
            pans={} if is_original else controller.current_source_pans(),
            equalizers={} if is_original else controller.current_source_eqs())
        self.audio_export_dialog = AudioExportDialog(context, self)
        self.audio_export_dialog.accepted.connect(self._enqueue_audio_export)
        self.audio_export_dialog.open()

    def _enqueue_audio_export(self) -> None:
        request = self.audio_export_dialog.request()
        self.queue.enqueue(audio_job_label(self.work_title()), audio_export_arguments(request), self.paths.root,
                           EXPORT_AUDIO_STAGE, work_title=self.work_title())
        self.message_posted.emit(translate(
            "WorkView", "Exporting the audio to {path}: follow it in the Jobs panel").format(path=request.output_dir))

    def open_clean_audio_dialog(self) -> None:
        """Limpiar audio (COMP-21): el diálogo con A/B y descartar; "Limpiar" encola el trabajo clean-audio y, cuando
        termina, el diálogo se refresca (`_on_job_finished`). La limpieza va aparte: el original no se toca."""
        if self.paths is None:
            return
        is_running = CLEAN_AUDIO_STAGE in self.queue.active_stages(self.paths.root)
        self.clean_audio_dialog = CleanAudioDialog(self.paths, is_running, self)
        self.clean_audio_dialog.clean_requested.connect(self._enqueue_clean_audio)
        self.clean_audio_dialog.open()

    def _enqueue_clean_audio(self, options) -> None:
        self.queue.enqueue(clean_job_label(self.work_title()), clean_audio_arguments(options, self.paths.root),
                           self.paths.root, CLEAN_AUDIO_STAGE, work_title=self.work_title())
        self.clean_audio_dialog.set_is_running(True)

    def work_title(self) -> str:
        return str(self.work_document.get("title") or self.paths.root.name) if self.paths is not None else ""

    def run_step(self, step: str) -> None:
        if self.paths is None:
            return
        self.task_requested.emit(self.runner.stage_task(self.paths.root, step, self.work_title()))

    def run_pipeline(self) -> None:
        if self.paths is None:
            return
        self.task_requested.emit(self.runner.remaining_task(self.paths.root, self.work_title()))

    def separate_instruments(self) -> None:
        if self.paths is None:
            return
        self.task_requested.emit(self.runner.separate_task(self.paths.root, self.work_title()))

    def _refresh_missing_steps(self, job=None) -> None:
        """"Completar lo que falta" del panel Obra: apagado, con su motivo, si no queda nada por correr en la obra
        abierta (se rehace al abrirla y cada vez que la cola suma o termina un trabajo de ella)."""
        if self.paths is None or (job is not None and job.work_root != self.paths.root):
            return
        states = self.runner.states(self.paths.root)
        plan = pipeline.plan_remaining(states, self.queue.active_stages(self.paths.root))
        self.actions_panel.set_missing_steps(plan, not plan.steps and bool(pipeline.plan_remaining(states, set()).steps))

    def _refresh_separate_action(self) -> None:
        """"Separar instrumentos" se ofrece en las obras con grabación que todavía no tienen pistas separadas."""
        if self.paths is None:
            return
        self._refresh_missing_steps()
        kind = self.runner.work_kind(self.paths.root)
        has_recording = kind in (MediaKind.VIDEO, MediaKind.AUDIO)
        self.actions_panel.set_can_separate(has_recording and not self.paths.stems_manifest_file.is_file())
        self._refresh_lyrics_language()

    def _refresh_lyrics_language(self) -> None:
        """El idioma de la letra se ofrece donde puede haber letra: obras con grabación que se separan o se pueden
        separar (no en piano solo ni orquesta). Muestra lo fijado en obra.json y con qué idioma se hizo la letra."""
        section = self.actions_panel.lyrics_language
        state = pipeline.derive_stage_state(self.paths, "lyrics", self.runner.work_kind(self.paths.root))
        is_possible = state.reason not in (pipeline.REASON_NOT_AUDIO, pipeline.REASON_MODE_NO_SEPARATION)
        section.setVisible(is_possible)
        self.actions_panel.lyrics_source.setVisible(is_possible)
        self.refresh_lyrics_source()
        try:
            fixed_language = read_fixed_language(pipeline.read_work_document(self.paths))
        except CodedError as error:
            logger.warning("Idioma de la letra inválido en %s: %s", self.paths.work_file, error)
            fixed_language = None
        section.show_language(fixed_language, read_lyrics_language(self.paths.lyrics_file),
                              state.outdated_reason == pipeline.OUTDATED_LYRICS_LANGUAGE)

    def set_lyrics_language(self, language: str) -> None:
        """Fija el idioma de la letra en obra.json ("" vuelve a detectarlo): la etapa lyrics queda desactualizada si su
        letra se hizo en otro idioma, para rehacerla desde el panel de trabajos."""
        if self.paths is None:
            return
        try:
            pipeline.record_lyrics_language(self.paths, language or None)
        except (CodedError, OSError) as error:
            logger.error("No se pudo guardar el idioma de la letra de %s: %s", self.paths.root, error)
            self.message_posted.emit(translate("WorkView", "Could not save the lyrics language: {error}")
                                     .format(error=exception_text(error)))
        self._refresh_lyrics_language()
        self.stages_changed.emit()

    def _on_job_finished(self, job) -> None:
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
        self.reload_lyrics_after_job(job)
        self.reload_harmony_after_job(job)

    def _refresh_after_new_notes(self) -> None:
        """Las notas de la obra cambiaron en disco (terminó un trabajo o se eligió otra sensibilidad o motor de una
        parte): partes, barras, fuentes, Yo toco y la multipista se releen."""
        self.stage_slots.refresh_parts()
        self.stage_slots.refresh_bars()
        self.reload_sources(force=True)
        self._refresh_separate_action()
        self.mix.refresh_work(self.paths, *self._mix_work_parts())
        self.multitrack.refresh_work()
        self._apply_work_layout()
        self._refresh_transcriptions()
        if self.controller.listening_mode != ListeningMode.ORIGINAL or self._pending_mode is not None:
            self._start_part_render()

    def refresh_palette(self) -> None:
        """Cambió la paleta de datos (Ajustes o la paleta de comandos): los visores, la barra de estadísticas y el
        mezclador toman los colores nuevos al instante, sin recargar la obra."""
        self.stage.refresh_palette()
        if self.paths is None:
            self.update()
            return
        self.stage_slots.refresh_bars()
        self._apply_layers()
        self._apply_tablature()
        self._apply_family_viewers()
        self.refresh_statistics()
        self.mix.refresh_work(self.paths, *self._mix_work_parts())
        self.multitrack.refresh_work()
        for widget in self.findChildren(QWidget):
            widget.update()

    def _refresh_viewer_bar(self, viewer: str) -> None:
        self.stage.panes[viewer].bar.refresh_soon()

    def _transcribe_with_engine(self, track: str, instrument: str, part_label: str, engine: str,
                                instrument_choice: str) -> None:
        if self.paths is not None:
            self.queue.enqueue_track_transcription(self.paths.root, track, instrument, part_label, self.work_title(),
                                                   engine=engine, instrument_choice=instrument_choice)

    def _preview_track_notes(self, notes_source: str, notes: list[dict]) -> None:
        """Mientras se arrastra Sensibilidad, los visores muestran esas notas de la parte sin escribirlas: se
        reemplaza su índice en memoria (el archivo se relee al soltar, cuando cambia en disco)."""
        loaded = self._note_cache.get(notes_source)
        if loaded is None:
            return
        handed = assign_hands(notes)
        arrays = build_note_arrays(loaded.overrides.apply(handed) if loaded.overrides is not None else handed)
        self._note_cache[notes_source] = replace(loaded, index=HandNoteIndex.from_arrays(arrays))
        self._apply_layers()

    def _on_curation_changed(self) -> None:
        """Una unidad recuperada o quitada de Otros: el menú Parte y los carriles de la multipista se rearman."""
        self.stage_slots.refresh_parts()
        self.stage_slots.refresh_bars()
        self.multitrack.refresh_work()
        self._apply_work_layout()

    def _refresh_transcriptions(self, job=None) -> None:
        """El botón de notas de cada fila del panel Pistas sigue a la cola: avance, error o notas listas (TRN-06)."""
        if self.paths is None or (job is not None and job.work_root != self.paths.root):
            return
        if self.stage_slots.refresh_parts_with_new_notes():
            self.stage_slots.refresh_bars()
            self.reload_sources(force=True)
            self.multitrack.refresh_work()
        self.mix.panel.set_transcriptions(self.stage_slots.transcriptions())
        self.multitrack.refresh_transcriptions()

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
            self.task_requested.emit(self.runner.stage_task(self.paths.root, "import-score", self.work_title(),
                                                            score_file=score_file))

    def change_tempo(self) -> None:
        """Pide el tempo de la partitura y lo aplica: reescribe el MIDI y las notas y renderiza de nuevo el audio con el
        diálogo de progreso; al terminar se vuelve a abrir la obra para tocar el audio nuevo."""
        if self.paths is None or self.runner.work_kind(self.paths.root) != MediaKind.SCORE:
            return
        title = translate("WorkView", "Tempo")
        if self.queue.has_active_jobs(self.paths.root):
            QMessageBox.warning(
                self, title, translate("WorkView", "This work has jobs in progress: wait for them to finish."))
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
            QMessageBox.warning(
                self, title, translate("WorkView", "This work has jobs in progress: wait for them to finish."))
            return
        suggestion = str(self.work_document.get("title") or self.paths.root.name)
        name, accepted = QInputDialog.getText(self, title, translate("WorkView", "Project name:"), text=suggestion)
        if not accepted:
            return
        try:
            target = library.convert_quick_to_project(self.paths.root, name)
        except (library.LibraryError, OSError) as error:
            logger.error("No se pudo convertir en proyecto: %s", error)
            QMessageBox.warning(self, title, translate(
                "WorkView", "Could not convert the work into a project.\n\nDetails: {detail}").format(
                detail=exception_text(error)))
            return
        self.message_posted.emit(translate("WorkView", "Work converted to a project: {path}").format(path=target))
        self.work_converted.emit(target)
