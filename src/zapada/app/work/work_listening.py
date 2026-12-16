"""What the work view plays: the recording, the rendered transcription, the live piano and the MIDI audio of each
part."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QPoint

from zapada.app.mixer.tracks_panel import current_sound_name, make_sound_menu
from zapada.app.player.listening import ListeningMode, listening_label
from zapada.app.player.live_voices import LiveTrack
from zapada.app.tasks.error_messages import error_text
from zapada.app.ui.data_names import note_source_name
from zapada.app.ui.live_text import translate
from zapada.app.ui.track_visuals import track_label_of
from zapada.audio.live_voices import PlanTrack, PlaybackPath, plan_midi_playback, read_voice_notes
from zapada.audio.mix_state import TrackSource
from zapada.audio.part_audio import list_note_parts, read_part_notes, resolve_part_sound
from zapada.errors import CodedError, ErrorInfo
from zapada.formats import is_outdated_format
from zapada.runtime.resource_budget import RAM_MARGIN_MB, read_available_ram_mb

if TYPE_CHECKING:
    from zapada.app.work.work_view_host import WorkViewHost
else:
    WorkViewHost = object

logger = logging.getLogger(__name__)

# The memory a voice loaded ahead is counted with: the most a voice took, measured with libsfizz on the sounds of the
# catalog (the steel guitar, 165 MB resident; the drums 89 MB, the piano 53 MB, a VSCO flute 8 MB).
PRELOAD_VOICE_RAM_MB = 200


class WorkListeningMixin(WorkViewHost):
    """The listening mode of WorkView and the audio renders it needs. It is the only owner of the mode waiting for its
    render (`_pending_mode`): the other areas ask through its methods."""

    def _init_listening_state(self) -> None:
        # The mode the person asked for while its audio is not ready yet (a render or the live piano).
        self._pending_mode: ListeningMode | None = None
        self._rendered_source: str | None = None
        # The MIDI tracks (and the sound each one has) the last render was asked for.
        self._midi_signature: frozenset[tuple[str, str, bool]] = frozenset()
        # (track, sound) whose live voice failed: it is rendered instead.
        self._failed_live: set[tuple[str, str]] = set()
        # The live voices of the open work were asked to load ahead (`_preload_live_voices`).
        self._is_preloaded = False

    def _connect_listening_signals(self) -> None:
        self.transport.listening_requested.connect(self.request_listening_mode)
        self.audio_panel.all_sources_requested.connect(self.request_listening_mode)
        self.renderer.rendered.connect(self._on_rendered)
        self.renderer.failed.connect(self._on_render_failed)
        self.live_piano.ready.connect(self._on_live_piano_ready)
        self.live_piano.failed.connect(self._on_live_piano_failed)
        self.live_voices.voice_failed.connect(self._on_live_voice_failed)
        self.part_renderer.rendered.connect(self._on_parts_rendered)
        self.part_renderer.progress.connect(self._on_parts_render_progress)
        self.part_renderer.loading_changed.connect(self.controller.set_midi_loading_tracks)
        self.part_renderer.failed.connect(self._on_parts_render_failed)
        self.controller.mix_state_changed.connect(lambda _state: self._render_line_fallback())
        self.controller.mix_state_changed.connect(lambda _state: self._on_track_sources_changed())
        self.stage.part_source_requested.connect(self._on_part_source_requested)
        self.stage.part_sound_requested.connect(self.show_part_sounds)
        self.stage_slots.bars_refreshed.connect(self.refresh_bar_sources)

    # What each viewer bar says its part plays: Recording or MIDI and, with MIDI, its sound (the mixer's own state).

    def _part_track(self, viewer: str) -> str:
        """The mixer track of the part a viewer shows ("" if it has none of its own)."""
        part = self.stage_slots.part_of(viewer)
        return part.track if part is not None and part.track in self.controller.mix_track_ids() else ""

    def _on_part_source_requested(self, viewer: str, source: str) -> None:
        track = self._part_track(viewer)
        if track:
            self.controller.set_track_source(track, source)

    def show_part_sounds(self, viewer: str) -> None:
        """The Change sound menu of the mixer, under the sound chip of the viewer bar."""
        track = self._part_track(viewer)
        if not track:
            return
        button = self.stage.panes[viewer].bar.sound_button
        self.part_sound_menu = make_sound_menu(button, self.controller.track_sound_choices(track),
                                               self.controller.track_sound(track),
                                               lambda sound: self.controller.set_track_sound(track, sound))
        self.part_sound_menu.setObjectName("PartSoundMenu")
        self.part_sound_menu.popup(button.mapToGlobal(QPoint(0, button.height())))

    def refresh_bar_sources(self) -> None:
        midi_tracks = set(self.controller.midi_source_tracks())
        for slot in self.stage_slots.slots:
            bar = self.stage.panes[slot.viewer].bar
            track = self._part_track(slot.viewer)
            if not track:
                bar.set_source("")
                continue
            sound = current_sound_name(self.controller.track_sound_choices(track), self.controller.track_sound(track))
            is_midi = track in midi_tracks
            bar.set_source((TrackSource.MIDI if is_midi else TrackSource.ORIGINAL).value, sound)

    def _reset_listening(self) -> None:
        """A work opens playing its original audio, with nothing rendered yet."""
        self._rendered_source = None
        self._pending_mode = None
        self._midi_signature = frozenset()
        self._is_preloaded = False
        self.controller.reset_listening_mode()
        self.transport.set_listening(ListeningMode.ORIGINAL)
        self.audio_panel.set_sources(ListeningMode.ORIGINAL, 0, 0)

    def request_listening_mode(self, mode: ListeningMode) -> None:
        """Every track plays its recording or its MIDI (a work without separated tracks, its only audio): the sources
        are the mixer state, so the change is immediate and the MIDI audio is rendered after it."""
        self.transport.set_listening(mode)
        if self.controller.mix_track_ids():
            self._pending_mode = None
            self.controller.set_listening_mode(mode)
            if mode == ListeningMode.TRANSCRIPTION:
                self._prepare_midi_audio()
            return
        if mode == ListeningMode.ORIGINAL:
            self._pending_mode = None
            self.controller.set_listening_mode(mode)
            self.audio_panel.set_status(lambda: translate("WorkView", "Playing the original audio."))
            return
        self._pending_mode = mode
        self._start_render()
        self._start_part_render()

    def _on_track_sources_changed(self) -> None:
        """A track changed its source (or a work opened with its saved ones): the bar and the Audio panel show what
        plays, and the MIDI audio that is missing is rendered."""
        self.refresh_bar_sources()
        midi_count, track_count = self.controller.midi_track_count()
        if not track_count:
            return
        sung_count = self.controller.sung_track_count()
        if sung_count:
            # A track sings its lyrics: neither every recording nor every MIDI plays.
            mode = None
        elif midi_count == 0:
            mode: ListeningMode | None = ListeningMode.ORIGINAL
        elif midi_count == track_count:
            mode = ListeningMode.TRANSCRIPTION
        else:
            mode = None
        self.transport.set_listening(mode)
        self.audio_panel.set_sources(mode, midi_count, track_count, sung_count)
        if midi_count:
            self._prepare_midi_audio()
            return
        self._midi_signature = frozenset()
        self._preload_live_voices()
        if not self.part_renderer.is_busy():
            self.audio_panel.set_status(lambda: translate("WorkView", "Playing the original audio."))

    def _prepare_midi_audio(self) -> None:
        """Prepares what the tracks that play as MIDI need: the audio of their parts, only of the tracks that changed
        to MIDI or to another sound (each one keeps playing what it played until its own audio is ready). The notes of
        the whole work are not rendered: a work with tracks never plays them."""
        tracks = self.controller.midi_source_tracks()
        equalized = self.controller.eq_tracks(tracks)
        signature = frozenset((track, self.controller.track_sound(track), track in equalized) for track in tracks)
        missing = set(tracks) - set(self.controller.part_render_tracks()) - set(self.controller.live_tracks())
        if signature != self._midi_signature or missing:
            self._midi_signature = signature
            self._start_part_render(tracks)

    def cycle_listening_mode(self) -> None:
        is_midi = self.controller.listening_mode == ListeningMode.TRANSCRIPTION
        following = ListeningMode.ORIGINAL if is_midi else ListeningMode.TRANSCRIPTION
        self.request_listening_mode(following)
        self.message_posted.emit(translate("WorkView", "Listening: {mode}").format(mode=listening_label(following)))

    def _fall_back_to_original(self) -> None:
        """Back to the original audio (every track to its recording), forgetting the mode that was waiting for its
        render."""
        self._pending_mode = None
        self.controller.set_listening_mode(ListeningMode.ORIGINAL)
        self.transport.set_listening(ListeningMode.ORIGINAL)

    def _rerender_current_mode(self) -> None:
        """The notes that sound changed (another source, or the live piano failed): a mode other than the original
        is rendered again."""
        if self._pending_mode is None and self.controller.listening_mode != ListeningMode.ORIGINAL:
            self._pending_mode = self.controller.listening_mode
        if self._pending_mode is not None:
            self._start_render()

    def refresh_part_renders(self) -> None:
        """New notes in the work: while MIDI sounds (or is about to), the parts are rendered again; otherwise their
        live voices load ahead with the new notes."""
        if self.controller.listening_mode != ListeningMode.ORIGINAL or self._pending_mode is not None:
            self._start_part_render()
            return
        self._is_preloaded = False
        self._preload_live_voices()

    def _start_render(self) -> None:
        source = self.chosen_source()
        if self.paths is not None and not source and self.controller.track_names():
            return
        if self.paths is None or not source:
            self._explain_no_note_source()
            return
        if self.live_piano.is_ready():
            self.audio_panel.set_status(
                lambda: translate("WorkView", "Playing the notes of \"{source}\" with the live piano.").format(
                    source=note_source_name(source)))
            self._apply_pending_mode()
            return
        if self._rendered_source == source and self.controller.transcription_path is not None:
            self._apply_pending_mode()
            return
        if self.renderer.is_busy():
            return
        self.audio_panel.set_status(
            lambda: translate("WorkView", "Rendering the MIDI of \"{source}\" with FluidSynth...").format(
                source=note_source_name(source)))
        self.renderer.render(self.paths, source)

    def _on_rendered(self, source: str, wav: str) -> None:
        self.controller.attach_transcription(Path(wav))
        self._rendered_source = source
        self.audio_panel.set_status(
            lambda: translate("WorkView", "MIDI of \"{source}\" ready ({file}, in the work cache).").format(
                source=note_source_name(source), file=Path(wav).name))
        if self.source_combo.currentData() != source:
            self._start_render()
            return
        self._apply_pending_mode()

    def _start_part_render(self, tracks: tuple[str, ...] | None = None) -> None:
        """With the work separated, each part with notes plays in the mixer with the sound of its instrument: the ones
        whose render is not up to date (all of them, or only `tracks`) are rendered (docs/app.md, "Sound of each
        instrument")."""
        if self.paths is None or not self.controller.track_names():
            return
        tracks = self._plan_live_voices(tracks)
        if tracks is not None and not tracks:
            self.part_renderer.render(self.paths.root, tracks)
            return
        if not self.part_renderer.is_busy():
            self.audio_panel.set_status(
                lambda: translate("WorkView", "Rendering the MIDI of each part with the sound of its instrument..."))
        self.part_renderer.render(self.paths.root, tracks)

    def _preload_live_voices(self) -> None:
        """Once per work (and again when its notes change): the live voices of its parts load in the background while
        the tracks play their recording, so that switching to MIDI, or a solo that plays a percussion instrument as
        MIDI, sounds at once."""
        if self.paths is None or not self.controller.track_names() or self._is_preloaded:
            return
        self._is_preloaded = True
        self._plan_live_voices(())

    def _plan_live_voices(self, tracks: tuple[str, ...] | None) -> tuple[str, ...] | None:
        """Chooses which parts sound live (plan_midi_playback, as if every track played its MIDI) and hands them to the
        live voices, which load them ahead: the tracks with the MIDI source first, the others while the free memory
        allows. Returns the tracks of `tracks` (None: all the parts) that still have to be rendered."""
        try:
            parts = list_note_parts(self.paths.root)
        except CodedError as error:
            logger.error("Could not read the parts of %s: %s", self.paths.root, error)
            return tracks
        midi = set(self.controller.midi_source_tracks())
        present = set(self.controller.mix_track_ids())
        parts = [part for part in parts if part.track in present]
        equalized = self.controller.eq_tracks([part.track for part in parts])
        resolved = {part.track: resolve_part_sound(part) for part in parts}
        plan = plan_midi_playback(
            [PlanTrack(part.track, str(resolved[part.track].sfz or ""),
                       part.track not in equalized
                       and (part.track, self.controller.track_sound(part.track)) not in self._failed_live,
                       part.is_derived)
             for part in parts],
            self.controller.is_live_available(), self.controller.live_tracks(), wanted=midi)
        loaded = set(self.controller.live_tracks())
        spare_mb = read_available_ram_mb() - RAM_MARGIN_MB
        live = {}
        for part in parts:
            if plan.get(part.track) != PlaybackPath.LIVE:
                continue
            if part.track not in midi and part.track not in loaded:
                if spare_mb < PRELOAD_VOICE_RAM_MB:
                    continue
                spare_mb -= PRELOAD_VOICE_RAM_MB
            try:
                notes, pedal = read_part_notes(part)
            except CodedError as error:
                logger.error("Could not read the notes of %s for its live voice: %s", part.track, error)
                continue
            live[part.track] = LiveTrack(resolved[part.track], read_voice_notes(notes, pedal),
                                        str(part.reference_audio or ""))
        self.controller.attach_live_tracks(live)
        return tuple(part.track for part in parts
                     if part.track not in live and (tracks is None or part.track in tracks))

    def _on_live_voice_failed(self, track: str, _error: object) -> None:
        """A live voice could not load (or its process ended): the track is rendered instead."""
        self._failed_live.add((track, self.controller.track_sound(track)))
        self._midi_signature = frozenset()
        self._prepare_midi_audio()

    def _render_line_fallback(self) -> None:
        """Play along on a line that is not clean plays its sister lines in MIDI even while the original sounds: if
        their audio is missing, it is rendered (docs/app.md, "Sections: lines")."""
        if self.controller.needs_line_fallback() and not self.part_renderer.is_busy():
            missing = set(self.controller.section_lines()) - set(self.controller.part_render_tracks())
            if missing:
                self._start_part_render()

    def _on_parts_render_progress(self, done: int, total: int) -> None:
        self.controller.set_midi_loading_progress(done, total)
        self.audio_panel.set_status(
            lambda: translate("WorkView", "Rendering the MIDI of each part: {done} of {total}...").format(
                done=done, total=total))

    def _on_parts_rendered(self, renders: dict[str, Path]) -> None:
        """With the audio of the parts, MIDI already plays in the mixer, even without a piano note source."""
        if self.paths is None:
            return
        self.controller.attach_part_renders(renders)
        count = len(self.controller.part_render_tracks())
        if count:
            self.audio_panel.set_status(
                lambda: translate("WorkView", "Parts in MIDI: {count}. Each one plays in its mixer lane.").format(
                    count=count))
            self._apply_pending_mode()
        elif not self.chosen_source() and self._pending_mode is not None:
            self._explain_no_note_source()

    def _on_parts_render_failed(self, error: ErrorInfo) -> None:
        self.audio_panel.set_status(lambda: error_text(error))
        self._post_render_error(error)
        self._keep_sources_after_failed_render(error)

    def _post_render_error(self, error: ErrorInfo) -> None:
        """Tells the person why the audio of the parts failed, except when a file is of an older format: its step shows
        as outdated and the Reprocess notice already offers to redo it."""
        if is_outdated_format(error):
            logger.info("Audio of the parts of %s needs a step made again: %s", self.paths.root, error)
            return
        self.message_posted.emit(error_text(error))

    def _explain_no_note_source(self) -> None:
        self.audio_panel.set_status(
            lambda: translate("WorkView", "There is no note source to listen to: run a transcription first."))
        self._pending_mode = None
        self.transport.set_listening(ListeningMode.ORIGINAL)

    def _apply_pending_mode(self) -> None:
        if self._pending_mode is not None:
            self.controller.set_listening_mode(self._pending_mode)
            self.transport.set_listening(self._pending_mode)
            self._pending_mode = None

    def _on_live_piano_ready(self) -> None:
        """What was waiting for a render (or already sounded with the WAV) moves to the live piano."""
        if self._pending_mode is not None:
            self._start_render()

    def _on_live_piano_failed(self, error: ErrorInfo) -> None:
        """Warned once and the WAV takes over; a work without a WAV explains why it is silent."""
        self._post_render_error(error)
        if self.controller.is_silent_source():
            self._explain_missing_audio()
        self._rerender_current_mode()

    def _keep_sources_after_failed_render(self, error: ErrorInfo) -> None:
        """A work with tracks keeps the source the person chose for each one: the tracks whose MIDI could not be
        rendered play their recording for now (the engine only plays a MIDI that exists) and a notice names them. A
        work without tracks has a single audio, so it goes back to the original. A render that failed on a file of an
        older format names nobody: the Reprocess notice already says what to do."""
        if not self.controller.mix_track_ids():
            if not self.chosen_source() and not self.controller.part_render_tracks():
                self._fall_back_to_original()
            return
        self._pending_mode = None
        missing = [track for track in self.controller.midi_source_tracks()
                   if track not in self.controller.part_render_tracks()]
        if missing and not is_outdated_format(error):
            names = ", ".join(track_label_of(self.mix.tree, track) for track in missing)
            self.message_posted.emit(translate(
                "WorkView", "The MIDI of these tracks could not be rendered and they play their recording for now: "
                            "{names}.").format(names=names))

    def _on_render_failed(self, error: ErrorInfo) -> None:
        if self.controller.mix_track_ids():
            self._keep_sources_after_failed_render(error)
        else:
            self._fall_back_to_original()
        self.audio_panel.set_status(error_text(error))
        self._post_render_error(error)
