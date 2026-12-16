"""Exports of the open work: the video and the audio of what the stage shows, the MIDI of the
parts, MusicXML and the `.zapada` package. Each one asks where to save and runs as a
job of the queue."""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from zapada.app.dialogs.audio_export_dialog import AudioExportContext, AudioExportDialog, audio_job_label
from zapada.app.dialogs.export_dialog import ExportContext, ExportDialog, video_job_label
from zapada.app.dialogs.file_folders import FileKind, ask_save_file, remember_folder, start_folder
from zapada.app.dialogs.midi_export_dialog import MidiExportDialog
from zapada.app.dialogs.score_export_dialog import (
    PartScoreContext,
    PartScoreExportDialog,
    ScoreExportContext,
    ScoreExportDialog,
)
from zapada.app.export.video_export import build_arguments as export_arguments
from zapada.app.tasks.error_messages import error_text
from zapada.app.ui import theme
from zapada.app.ui.live_text import translate
from zapada.app.ui.track_visuals import track_label
from zapada.audio.track_tree import find_node
from zapada.score.score_parts import is_pitched_instrument
from zapada.works import library
from zapada.works.audio_export import build_arguments as audio_export_arguments
from zapada.works.audio_export import exportable_tracks
from zapada.works.export_job import FORMAT_MIDI, FORMAT_PACKAGE
from zapada.works.midi_export import midi_tracks
from zapada.works.package import PACKAGE_EXTENSION
from zapada.works.parts import available_parts
from zapada.works.pipeline import EXPORT_AUDIO_STAGE, EXPORT_VIDEO_STAGE, EXPORT_WORK_STAGE
from zapada.works.score_export import FORMAT_PDF, score_tracks

if TYPE_CHECKING:
    from zapada.app.work.work_view_host import WorkViewHost
else:
    WorkViewHost = object

logger = logging.getLogger(__name__)

MIDI_EXTENSION = ".mid"


class WorkExportMixin(WorkViewHost):
    """The Export actions of the work: the video and audio dialogs and the files of the whole work."""

    def _init_export_state(self) -> None:
        self.export_dialog: ExportDialog | None = None
        self.audio_export_dialog: AudioExportDialog | None = None
        self.midi_export_dialog: MidiExportDialog | None = None
        self._after_live_renders: Callable[[], None] | None = None
        self._live_renders_wanted: tuple[str, ...] = ()
        self._on_live_renders_failed: Callable[[], None] | None = None
        self.score_export_dialog: ScoreExportDialog | None = None
        self.part_score_export_dialog: PartScoreExportDialog | None = None

    def _connect_export_signals(self) -> None:
        self.export_renderer.rendered.connect(self._on_live_renders_ready)
        self.export_renderer.progress.connect(self._on_live_renders_progress)
        self.export_renderer.failed.connect(self._on_live_renders_error)
        self.controller.live_renders_requested.connect(self._render_live_tracks_for_optimize)
        panel = self.export_panel
        panel.export_video_requested.connect(self.open_export_dialog)
        panel.export_audio_requested.connect(self.open_audio_export_dialog)
        panel.export_midi_requested.connect(self.export_midi)
        panel.export_score_requested.connect(self.open_score_export_dialog)
        panel.chord_sheet_requested.connect(self.show_chord_sheet)
        panel.export_package_requested.connect(lambda: self.export_package())

    def run_with_live_renders(self, proceed: Callable[[], None], on_failure: Callable[[], None] | None = None) -> None:
        """The exports and Optimize mix the render of each track that plays live (never its recording): the missing
        renders are made first, in the background and with their progress, and then `proceed` runs."""
        missing = self.controller.live_tracks_without_render()
        if not missing:
            proceed()
            return
        if self.paths is None or self.export_renderer.is_busy():
            self.message_posted.emit(translate("WorkView", "The sounds of the tracks are still being rendered."))
            if on_failure is not None:
                on_failure()
            return
        self._after_live_renders, self._on_live_renders_failed = proceed, on_failure
        self._live_renders_wanted = missing
        self.audio_panel.set_status(
            lambda: translate("WorkView", "Rendering the sounds of the tracks you hear, to use them in the mix..."))
        self.export_renderer.render(self.paths.root, missing)

    def _render_live_tracks_for_optimize(self, _tracks: object) -> None:
        self.run_with_live_renders(self.controller.start_optimize, self.controller.optimize_stopped.emit)

    def _on_live_renders_ready(self, renders: dict[str, Path]) -> None:
        if self._after_live_renders is None or not all(track in renders for track in self._live_renders_wanted):
            return
        proceed, self._after_live_renders, self._on_live_renders_failed = self._after_live_renders, None, None
        proceed()

    def _on_live_renders_progress(self, done: int, total: int) -> None:
        if self._after_live_renders is not None:
            text = translate("WorkView", "Rendering the sounds of the tracks you hear: {done} of {total}...")
            self.audio_panel.set_status(lambda: text.format(done=done, total=total))

    def _on_live_renders_error(self, error) -> None:
        logger.error("The renders of the live tracks failed: %s", error)
        on_failure, self._after_live_renders, self._on_live_renders_failed = self._on_live_renders_failed, None, None
        self.message_posted.emit(error_text(error))
        if on_failure is not None:
            on_failure()

    def open_export_dialog(self) -> None:
        """Export video: the dialog with what the stage shows; once accepted, the export-video job in
        the Jobs panel."""
        if self.paths is None:
            return
        self.run_with_live_renders(self._show_export_dialog)

    def _show_export_dialog(self) -> None:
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
            video_size=self.video.displayed_video_size() if self.background_video else None,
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
        self.run_with_live_renders(self._show_audio_export_dialog)

    def _show_audio_export_dialog(self) -> None:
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

    def open_score_export_dialog(self) -> None:
        """Export score: the dialog with the whole score or the parts to export, as PDF and/or MusicXML; once accepted,
        the score is made if needed and the export-score job goes to the Jobs panel."""
        if self.paths is None:
            return
        context = ScoreExportContext(self.paths.root, self.work_title(), score_tracks(self.paths.root),
                                     start_folder(self.settings, FileKind.SCORE))
        self.score_export_dialog = ScoreExportDialog(context, self)
        self.score_export_dialog.accepted.connect(self._enqueue_score_export)
        self.score_export_dialog.open()

    def _enqueue_score_export(self) -> None:
        request = self.score_export_dialog.request()
        remember_folder(self.settings, FileKind.SCORE, request.output_dir)
        self.score_actions.export_to_folder(self.paths.root, self.work_title(), request)

    def open_part_score_export_dialog(self, viewer: str, score_format: str = FORMAT_PDF) -> None:
        """The score of the part a viewer shows, for its instrument or another one, as PDF or MusicXML."""
        if self.paths is None:
            return
        part = self.stage_slots.part_of(viewer)
        score_parts = score_tracks(self.paths.root)
        # A percussion instrument of the drums (drums/congas) is written in the score of its percussion part.
        track = next((track for track in ((part.track, *part.node.ancestors) if part is not None and part.node
                                          else (part.track,) if part is not None else ())
                      if track in score_parts.with_notes), None)
        if part is None or track is None:
            self.message_posted.emit(translate("WorkView", "Choose a part in this viewer to export its score."))
            return
        node = find_node(score_parts.tree, track)
        is_percussion = track != part.track or (part.node is not None and part.node.is_percussion) or (
            part.instrument is not None and not is_pitched_instrument(part.instrument))
        context = PartScoreContext(self.paths.root, self.work_title(), track,
                                   track_label(node) if node is not None else track_label(part),
                                   "" if is_percussion else part.instrument or "", is_percussion,
                                   start_folder(self.settings, FileKind.SCORE), score_format)
        self.part_score_export_dialog = PartScoreExportDialog(context, self)
        self.part_score_export_dialog.accepted.connect(self._enqueue_part_score_export)
        self.part_score_export_dialog.open()

    def _enqueue_part_score_export(self) -> None:
        request = self.part_score_export_dialog.request()
        remember_folder(self.settings, FileKind.SCORE, request.output_dir)
        self.score_actions.export_to_folder(self.paths.root, self.work_title(), request)

    def export_package(self, is_audio_included: bool | None = None) -> None:
        """The work as a `.zapada` package; without an explicit choice, with the audio if the Export panel says so. """
        if is_audio_included is None:
            is_audio_included = self.export_panel.is_audio_included()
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
        arguments += ["--part-name", f"{part.track}={track_label(part)}"]
    return arguments
