"""Exports of the open work: the video and the audio of what the stage shows, the MIDI of the
parts, MusicXML and the `.zapada` package. Each one asks where to save and runs as a
job of the queue."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from zapada.app.dialogs.audio_export_dialog import AudioExportContext, AudioExportDialog, audio_job_label
from zapada.app.dialogs.export_dialog import ExportContext, ExportDialog, video_job_label
from zapada.app.dialogs.file_folders import FileKind, ask_save_file, remember_folder, start_folder
from zapada.app.dialogs.midi_export_dialog import MidiExportDialog
from zapada.app.export.video_export import build_arguments as export_arguments
from zapada.app.ui import theme
from zapada.app.ui.live_text import translate
from zapada.app.viewers.viewer_menus import part_name
from zapada.app.work.score_actions import ScoreFormat
from zapada.works import library
from zapada.works.audio_export import build_arguments as audio_export_arguments
from zapada.works.audio_export import exportable_tracks
from zapada.works.export_job import FORMAT_MIDI, FORMAT_PACKAGE
from zapada.works.midi_export import midi_tracks
from zapada.works.package import PACKAGE_EXTENSION
from zapada.works.parts import available_parts
from zapada.works.pipeline import EXPORT_AUDIO_STAGE, EXPORT_VIDEO_STAGE, EXPORT_WORK_STAGE

if TYPE_CHECKING:
    from zapada.app.work.work_view_host import WorkViewHost
else:
    WorkViewHost = object

MIDI_EXTENSION = ".mid"


class WorkExportMixin(WorkViewHost):
    """The Export actions of the work: the video and audio dialogs and the files of the whole work."""

    def _init_export_state(self) -> None:
        self.export_dialog: ExportDialog | None = None
        self.audio_export_dialog: AudioExportDialog | None = None
        self.midi_export_dialog: MidiExportDialog | None = None

    def _connect_export_signals(self) -> None:
        panel = self.actions_panel
        panel.export_video_requested.connect(self.open_export_dialog)
        panel.export_audio_requested.connect(self.open_audio_export_dialog)
        panel.export_midi_requested.connect(self.export_midi)
        panel.export_musicxml_requested.connect(self.export_musicxml)
        panel.export_package_requested.connect(lambda: self.export_package())

    def open_export_dialog(self) -> None:
        """Export video: the dialog with what the stage shows; once accepted, the export-video job in
        the Jobs panel."""
        if self.paths is None:
            return
        self.export_dialog = ExportDialog(self._export_context(), self)
        self.export_dialog.accepted.connect(self._enqueue_export)
        self.export_dialog.open()

    def _export_context(self) -> ExportContext:
        controller = self.controller
        has_loop = controller.loop_start is not None and controller.loop_end is not None
        sizes = self.settings.splitter_sizes(self.stage.roll_mode)
        mix = None if controller.is_original_playback() else controller.current_playback_mix()
        return ExportContext(
            work_root=self.paths.root, title=self.work_title(), parts=tuple(self.stage_slots.parts),
            slots=self.stage.slots, my_track=self.stage_slots.my_track(),
            has_video=self.background_video is not None,
            loop=(controller.loop_start, controller.loop_end) if has_loop else None,
            speed_percent=controller.independent_speed_percent, transpose=controller.transpose_semitones,
            fine_semitones=controller.pitch_shift_semitones - controller.transpose_semitones,
            is_coupled=controller.is_coupled,
            gains=None if mix is None else mix[0], pans={} if mix is None else mix[1],
            equalizers={} if mix is None else mix[2],
            roll_mode=self.stage.roll_mode, lookahead_seconds=self.falling.lookahead(),
            piano_sizes=(sizes[2], sizes[3]) if sizes else None, split_sizes=self.view_settings.split_sizes,
            tablature_instrument=self.tablature_instrument_id, sources=tuple(self._shown_sources()),
            language=self.settings.language, karaoke_style=asdict(self.settings.karaoke_style),
            output_folder=start_folder(self.settings, FileKind.VIDEO_EXPORT),
            palette=theme.active_palette(), is_high_contrast=theme.is_high_contrast())

    def _enqueue_export(self) -> None:
        request = self.export_dialog.request()
        remember_folder(self.settings, FileKind.VIDEO_EXPORT, request.output.parent)
        self.queue.enqueue(video_job_label(self.work_title()), export_arguments(request), self.paths.root,
                           EXPORT_VIDEO_STAGE, work_title=self.work_title())
        self.message_posted.emit(translate(
            "WorkView", "Exporting the video to {path}: follow it in the Jobs panel").format(path=request.output))

    def open_audio_export_dialog(self) -> None:
        """Export audio: the dialog with the current mix and the tracks; once accepted, the export-audio job in
        the Jobs panel."""
        if self.paths is None:
            return
        controller = self.controller
        has_loop = controller.loop_start is not None and controller.loop_end is not None
        mix = None if controller.is_original_playback() else controller.current_playback_mix()
        tracks = exportable_tracks(self.paths)
        context = AudioExportContext(
            work_root=self.paths.root, title=self.work_title(), tracks=tracks.tree, with_audio=tracks.with_audio,
            loop=(controller.loop_start, controller.loop_end) if has_loop else None,
            speed_percent=controller.independent_speed_percent, transpose=controller.transpose_semitones,
            fine_semitones=controller.pitch_shift_semitones - controller.transpose_semitones,
            is_coupled=controller.is_coupled, gains=None if mix is None else mix[0],
            pans={} if mix is None else mix[1], equalizers={} if mix is None else mix[2],
            output_folder=start_folder(self.settings, FileKind.AUDIO_EXPORT))
        self.audio_export_dialog = AudioExportDialog(context, self)
        self.audio_export_dialog.accepted.connect(self._enqueue_audio_export)
        self.audio_export_dialog.open()

    def _enqueue_audio_export(self) -> None:
        request = self.audio_export_dialog.request()
        remember_folder(self.settings, FileKind.AUDIO_EXPORT, request.output_dir)
        self.queue.enqueue(audio_job_label(self.work_title()), audio_export_arguments(request), self.paths.root,
                           EXPORT_AUDIO_STAGE, work_title=self.work_title())
        self.message_posted.emit(translate(
            "WorkView", "Exporting the audio to {path}: follow it in the Jobs panel").format(path=request.output_dir))

    def export_midi(self) -> None:
        """Export MIDI: the dialog with the work's tracks (those with notes checked); once accepted, it asks where to
        save and queues the job with the checked tracks."""
        if self.paths is None:
            return
        self.midi_export_dialog = MidiExportDialog(midi_tracks(self.paths.root), self)
        self.midi_export_dialog.accepted.connect(
            lambda: self._export_work(FORMAT_MIDI, MIDI_EXTENSION, translate("WorkView", "Export MIDI"),
                                      translate("WorkView", "MIDI files (*.mid)"), FileKind.MIDI,
                                      tracks=self.midi_export_dialog.selected_tracks()))
        self.midi_export_dialog.open()

    def export_musicxml(self) -> None:
        self.export_score(ScoreFormat.MUSICXML.value)

    def export_package(self, is_audio_included: bool | None = None) -> None:
        """The work as a `.zapada` package; without an explicit choice, with the audio if the Work panel says so. """
        if is_audio_included is None:
            is_audio_included = self.actions_panel.is_audio_included()
        self._export_work(FORMAT_PACKAGE, PACKAGE_EXTENSION, translate("WorkView", "Export work package"),
                          translate("WorkView", "Zapada work package (*.zapada)"), FileKind.DOCUMENT,
                          is_audio_included)

    def _export_work(self, export_format: str, extension: str, title: str, file_filter: str,
                     kind: FileKind, is_audio_included: bool = True, tracks: tuple[str, ...] = ()) -> None:
        if self.paths is None:
            return
        file_name = f"{library.sanitize_work_name(self.work_title())}{extension}"
        destination = ask_save_file(self, self.settings, kind, title, file_name, file_filter)
        if destination is None:
            return
        if destination.suffix.lower() != extension:
            destination = destination.with_name(destination.name + extension)
        arguments = ["export-work", str(self.paths.root), "--format", export_format, "--output", str(destination)]
        if not is_audio_included:
            arguments.append("--no-audio")
        if export_format == FORMAT_MIDI:
            arguments += midi_part_name_arguments(self.paths.root)
            for track in tracks:
                arguments += ["--track", track]
        self.queue.enqueue(title, arguments, self.paths.root, EXPORT_WORK_STAGE, work_title=self.work_title())
        self.message_posted.emit(translate("WorkView", "Exporting to {path}: follow it in the Jobs panel").format(
            path=destination))


def midi_part_name_arguments(work_root: Path) -> list[str]:
    """`--part-name track=name` of each part, with the name the Part menu shows in the person's language, so the MIDI
    tracks are named like in the app."""
    arguments = []
    for part in available_parts(work_root):
        arguments += ["--part-name", f"{part.track}={part_name(part)}"]
    return arguments
