"""Exports of the open work: the video and the audio of what the stage shows (VID-01, COMP-19), the MIDI of every
part, MusicXML, DAWproject and the `.zapada` package (COMP-20, COMP-30). Each one asks where to save and runs as a
job of the queue."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QFileDialog

from zapada.app.dialogs.audio_export_dialog import AudioExportContext, AudioExportDialog, audio_job_label
from zapada.app.dialogs.export_dialog import ExportContext, ExportDialog, video_job_label
from zapada.app.export.video_export import build_arguments as export_arguments
from zapada.app.ui.live_text import translate
from zapada.app.work.score_actions import ScoreFormat
from zapada.audio.takes import take_videos
from zapada.works import library
from zapada.works.audio_export import available_tracks
from zapada.works.audio_export import build_arguments as audio_export_arguments
from zapada.works.export_job import FORMAT_DAW, FORMAT_MIDI, FORMAT_PACKAGE
from zapada.works.package import PACKAGE_EXTENSION
from zapada.works.pipeline import EXPORT_AUDIO_STAGE, EXPORT_VIDEO_STAGE, EXPORT_WORK_STAGE

if TYPE_CHECKING:
    from zapada.app.work.work_view_host import WorkViewHost
else:
    WorkViewHost = object

DAW_EXTENSION = ".dawproject"
MIDI_EXTENSION = ".mid"


class WorkExportMixin(WorkViewHost):
    """The Export actions of the work: the video and audio dialogs and the files of the whole work."""

    def _init_export_state(self) -> None:
        self.export_dialog: ExportDialog | None = None
        self.audio_export_dialog: AudioExportDialog | None = None

    def _connect_export_signals(self) -> None:
        panel = self.actions_panel
        panel.export_video_requested.connect(self.open_export_dialog)
        panel.export_audio_requested.connect(self.open_audio_export_dialog)
        panel.export_midi_requested.connect(self.export_midi)
        panel.export_musicxml_requested.connect(self.export_musicxml)
        panel.export_daw_requested.connect(self.export_dawproject)
        panel.export_package_requested.connect(lambda: self.export_package())

    def open_export_dialog(self) -> None:
        """Export video (VID-01): the dialog with what the stage shows today; once accepted, the export-video job in
        the Jobs panel (VID-04)."""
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
            has_video=self.background_video is not None,
            loop=(controller.loop_start, controller.loop_end) if has_loop else None,
            speed_percent=controller.independent_speed_percent, transpose=controller.transpose_semitones,
            fine_semitones=controller.pitch_shift_semitones - controller.transpose_semitones,
            is_coupled=controller.is_coupled,
            gains=None if controller.is_original_active() else controller.current_source_gains(),
            pans={} if controller.is_original_active() else controller.current_source_pans(),
            equalizers={} if controller.is_original_active() else controller.current_source_eqs(),
            roll_mode=self.stage.roll_mode, lookahead_seconds=self.falling.lookahead(),
            piano_sizes=(sizes[2], sizes[3]) if sizes else None, split_sizes=self.view_settings.split_sizes,
            tablature_instrument=self.tablature_instrument_id, sources=tuple(self._shown_sources()),
            language=self.settings.language, karaoke_style=asdict(self.settings.karaoke_style),
            has_take_video=bool(take_videos(self.paths, self.controller.takes())))

    def _enqueue_export(self) -> None:
        request = self.export_dialog.request()
        self.queue.enqueue(video_job_label(self.work_title()), export_arguments(request), self.paths.root,
                           EXPORT_VIDEO_STAGE, work_title=self.work_title())
        self.message_posted.emit(translate(
            "WorkView", "Exporting the video to {path}: follow it in the Jobs panel").format(path=request.output))

    def open_audio_export_dialog(self) -> None:
        """Export audio (COMP-19): the dialog with today's mix and the tracks; once accepted, the export-audio job in
        the Jobs panel."""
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

    def export_midi(self) -> None:
        self._export_work(FORMAT_MIDI, MIDI_EXTENSION, translate("WorkView", "Export MIDI of all the parts"),
                          translate("WorkView", "MIDI files (*.mid)"))

    def export_musicxml(self) -> None:
        self.export_score(ScoreFormat.MUSICXML.value)

    def export_dawproject(self) -> None:
        self._export_work(FORMAT_DAW, DAW_EXTENSION, translate("WorkView", "Export DAWproject"),
                          translate("WorkView", "DAWproject (*.dawproject)"))

    def export_package(self, is_audio_included: bool | None = None) -> None:
        """The work as a `.zapada` package; without an explicit choice, with the audio if the Work panel says so. The
        takes and the practice history go in only if the Work panel says so."""
        if is_audio_included is None:
            is_audio_included = self.actions_panel.is_audio_included()
        self._export_work(FORMAT_PACKAGE, PACKAGE_EXTENSION, translate("WorkView", "Export work package"),
                          translate("WorkView", "Zapada work package (*.zapada)"), is_audio_included,
                          self.actions_panel.are_takes_included())

    def _export_work(self, export_format: str, extension: str, title: str, file_filter: str,
                     is_audio_included: bool = True, are_takes_included: bool = False) -> None:
        if self.paths is None:
            return
        suggested = str(Path.home() / f"{library.sanitize_work_name(self.work_title())}{extension}")
        target, _filter = QFileDialog.getSaveFileName(self, title, suggested, file_filter)
        if not target:
            return
        destination = Path(target)
        if destination.suffix.lower() != extension:
            destination = destination.with_name(destination.name + extension)
        arguments = ["export-work", str(self.paths.root), "--format", export_format, "--output", str(destination)]
        if not is_audio_included:
            arguments.append("--no-audio")
        if are_takes_included:
            arguments.append("--include-takes")
        self.queue.enqueue(title, arguments, self.paths.root, EXPORT_WORK_STAGE, work_title=self.work_title())
        self.message_posted.emit(translate("WorkView", "Exporting to {path}: follow it in the Jobs panel").format(
            path=destination))
