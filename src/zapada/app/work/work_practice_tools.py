"""Practicing in the work view: the wait mode and the keyboard lights, the metronome and the count-in, the practice
history and recording a take, wired to the player, the MIDI ports, the microphone and the transport tools."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QMessageBox

from zapada.app.mixer.takes_strip import TakesStrip
from zapada.app.player.controller import DEFAULT_TRANSPOSE_SEMITONES
from zapada.app.player.input_services import MicrophoneService, MidiService
from zapada.app.player.pitch_speed import DEFAULT_FINE_CENTS, DEFAULT_REFERENCE_HZ
from zapada.app.player.practice_tools import click_block, click_block_text
from zapada.app.tasks.error_messages import error_text
from zapada.app.tasks.jobs import Job, JobStatus
from zapada.app.ui.live_text import translate
from zapada.app.ui.record_chip import record_block_text
from zapada.app.viewers.song_viewers import file_stamp
from zapada.app.work.click_panel import ClickPanel
from zapada.app.work.panels import PracticePanel
from zapada.app.work.practice_journal import PracticeJournal
from zapada.app.work.stage_slots import weak_callable
from zapada.app.work.take_camera import CameraBackend
from zapada.app.work.takes_session import TakesSession, is_at_take_speed
from zapada.app.work.wait_panel import WaitPanel
from zapada.app.work.wait_session import DEFAULT_TOLERANCE_MS, WaitSession
from zapada.audio.audio_input import AudioInput
from zapada.audio.click import build_click_grid
from zapada.audio.midi_io import PedalEvent
from zapada.audio.playback_limits import DEFAULT_SPEED_PERCENT
from zapada.errors import CodedError
from zapada.works import library
from zapada.works.markers import SavedLoop
from zapada.works.stages import BEATS_STAGE, SCORE_STAGE, STRUCTURE_STAGE
from zapada.works.work import WorkPaths

if TYPE_CHECKING:
    from zapada.app.work.work_view_host import WorkViewHost
else:
    WorkViewHost = object

logger = logging.getLogger(__name__)


class WorkPracticeToolsMixin(WorkViewHost):
    """The practice of WorkView: its services, its sidebar panels and the tools of the transport."""

    def _init_practice_state(self, audio_input: AudioInput | None, camera_backend: CameraBackend | None) -> None:
        clock = self.controller.clock
        self.midi = MidiService(parent=self)
        self.midi.configure(self.settings.midi_input, self.settings.midi_output)
        # The microphone (My voice and the wait mode) shares the audio input of the app; without it there is none.
        self.microphone = None if audio_input is None else MicrophoneService(
            audio_input, clock, lambda: self.settings.input_latency_ms / 1000.0, parent=self)
        self.wait_session = WaitSession(self.controller, self.midi, microphone=self.microphone, parent=self)
        self.wait_session.guide_channel = self.settings.midi_guide_channel
        # Without keeping the view alive (a bound method stored in a child leaves it in a reference cycle).
        self.wait_session.find_loop_tolerance = weak_callable(self._find_loop_tolerance, None)
        self.practice_journal = PracticeJournal(self.controller, self.wait_session, parent=self)
        self.practice_panel = PracticePanel(self.controller)
        self.wait_panel = WaitPanel(self.wait_session)
        self.click_panel = ClickPanel(self.controller, self.practice_journal)
        # By how often they are used: the metronome, the progressive practice, the wait mode, the keyboard with lights
        # and the history.
        self.practice_panel.set_sections((self.click_panel, self.practice_panel.progressive, self.wait_panel,
                                          self.wait_panel.lights_panel, self.click_panel.history_panel))
        # Recording a take: without an audio input there are no takes nor strip.
        self.takes_strip = TakesStrip()
        self.takes = None if audio_input is None else TakesSession(
            self.controller, audio_input, lambda: self.settings.input_latency_ms, camera_backend,
            lambda: self.settings.take_camera_id, self)
        # What the click grid was last built from (tempo asked for, marked bars, duration, beats and sections files).
        self._click_inputs: tuple | None = None

    def _connect_practice_signals(self) -> None:
        self.wait_session.tolerance_edited.connect(self._save_tolerance)
        self.wait_session.feedback_changed.connect(self._on_feedback_changed)
        self.wait_session.state_changed.connect(self._update_staff_live_input)
        self.wait_session.state_changed.connect(self._release_live_pedal_if_input_lost)
        self.midi.pedal_changed.connect(self._on_live_pedal_changed)
        self.midi.status_changed.connect(self._release_live_pedal_if_input_lost)
        self.score_view.attach_midi(self.midi)
        self.controller.click_changed.connect(self._save_click_settings)
        self.click_panel.bpm_edited.connect(self._refresh_click_grid)
        self.click_panel.separate_requested.connect(self.separate_instruments)
        self.click_panel.beats_requested.connect(self.detect_beats)
        self.practice_journal.error_occurred.connect(lambda info: self.message_posted.emit(error_text(info)))
        self.wait_panel.lights_panel.output_settings_requested.connect(self.settings_requested)
        self._connect_takes()
        self._connect_transport_tools()

    def _connect_transport_tools(self) -> None:
        tools, controller = self.transport.practice_tools, self.controller
        tools.click_toggled.connect(controller.set_click_enabled)
        tools.count_in_requested.connect(controller.set_count_in_bars)
        tools.bpm_requested.connect(self._set_click_bpm)
        tools.click_volume_requested.connect(controller.set_click_volume)
        tools.record_requested.connect(self.request_take_recording)
        tools.separate_requested.connect(self.separate_instruments)
        tools.beats_requested.connect(self.detect_beats)
        self.transport.tuner_requested.connect(self.tuner_requested)
        tools.set_record_available(self.takes is not None)
        for signal in (controller.click_changed, controller.speed_changed, controller.transpose_changed,
                       controller.tuning_changed, controller.coupling_changed, self.mix.availability_changed):
            signal.connect(self.refresh_practice_tools)
        # The separated tracks finished loading: what the click needs from them changed.
        controller.track_mixer.loaded.connect(self.refresh_practice_tools)
        if self.takes is not None:
            self.takes.recording_changed.connect(self.refresh_practice_tools)
        self.refresh_practice_tools()

    def refresh_practice_tools(self, *_arguments: object) -> None:
        """Brings the metronome, the count-in and recording up to date with the player, the tracks and the takes
        session."""
        controller = self.controller
        block = click_block(controller.has_recording, controller.is_mix_loaded(), controller.has_click_grid())
        can_separate = controller.has_recording and not controller.is_mix_loaded()
        tools = self.transport.practice_tools
        tools.apply_click(controller.click_settings(), block, can_separate)
        has_mix, is_normal_speed = controller.is_mix_loaded(), is_at_take_speed(controller)
        tools.set_record_state(self.takes is not None and self.takes.is_recording(), has_mix, is_normal_speed)
        block = record_block_text(has_mix, is_normal_speed)
        for strip in self._takes_strips():
            strip.set_record_block(block)
        self.mix.click_strip.set_reason(click_block_text(block))

    def _set_click_bpm(self, bpm: float | None) -> None:
        self.controller.set_click_bpm(bpm)
        self._refresh_click_grid()

    # Wait mode and keyboards.
    def _on_live_pedal_changed(self, event: PedalEvent) -> None:
        """The pedal of the MIDI keyboard, on the "Ped." indicator of every keyboard on screen."""
        for widget in self.stage.note_keyboards():
            widget.set_live_pedal(event.is_down)

    def _release_live_pedal_if_input_lost(self) -> None:
        """"Ped." does not stay on if the input port closes or is lost, or if the wait mode ends."""
        if not self.midi.input_name() or not self.wait_session.is_enabled:
            for widget in self.stage.note_keyboards():
                widget.set_live_pedal(False)

    def _on_feedback_changed(self, pressed: dict[int, int], expected: dict[int, int]) -> None:
        """Keys played (right or wrong) and the awaited ones, on every keyboard that lights notes."""
        for widget in self.stage.note_keyboards():
            widget.set_feedback(pressed, expected)

    def _update_staff_live_input(self) -> None:
        """The staff listens to the MIDI keyboard only while the wait mode is not using it."""
        self.score_view.set_live_input_allowed(not self.wait_session.is_enabled)

    # Practice settings and history of the open work.
    def _open_practice(self, paths: WorkPaths) -> None:
        """The practice history and settings of the work: the click, the count-in and the default tolerance."""
        self._click_inputs = None
        self.practice_journal.open(paths.practice_file)
        settings = self.practice_journal.settings()
        self.controller.set_click_settings(settings.click)
        self.wait_session.default_tolerance_ms = settings.tolerance_ms or DEFAULT_TOLERANCE_MS
        self.wait_session.apply_tolerance()

    def refresh_click_grid_after_job(self, job: Job) -> None:
        """The beats or the sections changed on disk: the click follows them without reopening the work."""
        if job.stage in (BEATS_STAGE, SCORE_STAGE, STRUCTURE_STAGE) and job.status == JobStatus.DONE:
            self._refresh_click_grid()
            self.refresh_practice_tools()

    def _refresh_click_grid(self) -> None:
        """Builds the click grid again if what defines it changed: the tempo asked for, the marked bars or the tempo
        map."""
        if self.paths is None or self.markers is None:
            return
        downbeats = sorted(beat.time for beat in self.markers.data.downbeats)
        bpm = self.controller.click_settings().bpm
        inputs = (bpm, tuple(downbeats), self.controller.clock.duration, file_stamp(self.paths.beats_file),
                  file_stamp(self.paths.structure_file))
        if inputs == self._click_inputs:
            return
        self._click_inputs = inputs
        tempo_paths = [self.paths.tempo_file(name) for name in library.NOTE_SOURCES]
        try:
            grid = build_click_grid(bpm, downbeats, tempo_paths, self.controller.clock.duration, self.paths.beats_file,
                                    self.paths.structure_file)
        except CodedError as error:
            logger.warning("Could not build the click grid of %s: %s", self.paths.root, error)
            self.message_posted.emit(error_text(error.info))
            grid = None
        self.controller.set_click_grid(grid)

    def _current_saved_loop(self, start: float | None, end: float | None) -> SavedLoop | None:
        """The saved loop of the A-B span; None if the span is not one of them."""
        if self.markers is None or start is None or end is None:
            return None
        return self.markers.find_loop(start, end)

    def _find_loop_tolerance(self, start: float | None, end: float | None) -> int | None:
        loop = self._current_saved_loop(start, end)
        return None if loop is None else loop.tolerance_ms

    def _save_tolerance(self, milliseconds: int | None) -> None:
        """The person changed the tolerance: it is saved in the saved loop in use or, without one, in the practice
        settings."""
        loop = self._current_saved_loop(self.controller.loop_start, self.controller.loop_end)
        if loop is not None:
            self.markers.set_loop_tolerance(loop.id, milliseconds)
            return
        self.wait_session.default_tolerance_ms = milliseconds or DEFAULT_TOLERANCE_MS
        self.practice_journal.save_tolerance(milliseconds)

    def _save_click_settings(self) -> None:
        settings = self.controller.click_settings()
        if settings != self.practice_journal.settings().click:
            self.practice_journal.save_click_settings(settings)

    # Takes.
    def _connect_takes(self) -> None:
        """The takes strips and their session: the strip asks, the session records and the player mixes."""
        if self.takes is None:
            return
        takes, controller = self.takes, self.controller
        for strip in self._takes_strips():
            strip.record_requested.connect(self.request_take_recording)
            strip.mute_requested.connect(controller.set_track_muted)
            strip.solo_requested.connect(controller.set_track_solo)
            strip.volume_requested.connect(controller.set_track_volume_percent)
            strip.pan_requested.connect(controller.set_track_pan_percent)
            strip.camera_selected.connect(self._on_take_camera_selected)
            strip.rename_requested.connect(takes.rename)
            strip.delete_requested.connect(takes.delete)
            takes.takes_changed.connect(lambda strip=strip: strip.set_takes(takes.takes()))
            takes.recording_changed.connect(strip.set_recording)
            controller.mix_state_changed.connect(strip.apply_state)
        takes.recording_changed.connect(lambda _is_recording: self.state_changed.emit())
        takes.error_occurred.connect(self.message_posted)

    def _takes_strips(self) -> tuple[TakesStrip, ...]:
        """The takes strip of the Tracks panel and the one of the docked mixer: they show the same takes."""
        return self.takes_strip, self.multitrack.dock.takes_strip

    def _open_takes(self, paths: WorkPaths) -> None:
        if self.takes is None:
            return
        self.takes.open_work(paths)
        self.refresh_practice_tools()
        cameras = [] if self.takes.camera is None else self.takes.camera.devices()
        for strip in self._takes_strips():
            strip.set_cameras(cameras, self.settings.take_camera_id)
            strip.set_takes(self.takes.takes())

    def _on_take_camera_selected(self, camera_id: str) -> None:
        self.settings.take_camera_id = camera_id

    def request_take_recording(self) -> None:
        """Record or stop. Recording at another speed or transposed is not possible (the take would be out of time):
        going back to 100 % without transposing and recording is offered."""
        if self.takes is None:
            return
        if (not self.takes.is_recording() and self.controller.is_mix_loaded()
                and not is_at_take_speed(self.controller) and not self._confirm_normal_speed_for_recording()):
            return
        self.takes.toggle_recording()

    def _confirm_normal_speed_for_recording(self) -> bool:
        """Asks and, if the answer is yes, takes the work back to 100 % without transposing nor tuning."""
        box = QMessageBox(QMessageBox.Icon.Question, translate("PracticeTools", "Record a take"),
                          translate("PracticeTools", "A take is recorded with the work at 100 % and not transposed, "
                                                     "so it stays in time with it."), parent=self)
        box.setObjectName("RecordAtNormalSpeed")
        accept = box.addButton(translate("PracticeTools", "Back to 100 % without transposing, and record"),
                               QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is not accept:
            return False
        controller = self.controller
        controller.set_transpose(DEFAULT_TRANSPOSE_SEMITONES)
        controller.set_fine_tuning(DEFAULT_FINE_CENTS, DEFAULT_REFERENCE_HZ)
        controller.set_speed_percent(DEFAULT_SPEED_PERCENT)
        return True
