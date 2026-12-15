"""Practicing in the work view: the metronome and the count-in, wired to the player, the
microphone and the transport tools."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from zapada.app.player.input_services import MicrophoneService
from zapada.app.player.practice_tools import click_block, click_block_text
from zapada.app.tasks.error_messages import error_text
from zapada.app.tasks.jobs import Job, JobStatus
from zapada.app.viewers.song_viewers import file_stamp
from zapada.app.work.click_panel import ClickPanel
from zapada.app.work.panels import PracticePanel
from zapada.audio.audio_input import AudioInput
from zapada.audio.click import build_click_grid
from zapada.errors import CodedError
from zapada.works import library
from zapada.works.stages import BEATS_STAGE, SCORE_STAGE, STRUCTURE_STAGE
from zapada.works.work import WorkPaths

if TYPE_CHECKING:
    from zapada.app.work.work_view_host import WorkViewHost
else:
    WorkViewHost = object

logger = logging.getLogger(__name__)


class WorkPracticeToolsMixin(WorkViewHost):
    """The practice of WorkView: its services, its sidebar panels and the tools of the transport."""

    def _init_practice_state(self, audio_input: AudioInput | None) -> None:
        clock = self.controller.clock
        # The microphone (My voice) shares the audio input of the app; without it there is none.
        self.microphone = None if audio_input is None else MicrophoneService(
            audio_input, clock, lambda: self.settings.input_latency_ms / 1000.0, parent=self)
        self.practice_panel = PracticePanel(self.controller)
        self.click_panel = ClickPanel(self.controller)
        # By how often they are used: the metronome and the progressive practice.
        self.practice_panel.set_sections((self.click_panel, self.practice_panel.progressive))
        # What the click grid was last built from (tempo asked for, marked bars, duration, beats and sections files).
        self._click_inputs: tuple | None = None

    def _connect_practice_signals(self) -> None:
        self.controller.click_changed.connect(self._save_click_settings)
        self.click_panel.bpm_edited.connect(self._refresh_click_grid)
        self.click_panel.separate_requested.connect(self.separate_instruments)
        self.click_panel.beats_requested.connect(self.detect_beats)
        self._connect_transport_tools()

    def _connect_transport_tools(self) -> None:
        tools, controller = self.transport.practice_tools, self.controller
        tools.click_toggled.connect(controller.set_click_enabled)
        tools.count_in_requested.connect(controller.set_count_in_bars)
        tools.bpm_requested.connect(self._set_click_bpm)
        tools.click_volume_requested.connect(controller.set_click_volume)
        tools.separate_requested.connect(self.separate_instruments)
        tools.beats_requested.connect(self.detect_beats)
        self.transport.tuner_requested.connect(self.tuner_requested)
        for signal in (controller.click_changed, controller.speed_changed, controller.transpose_changed,
                       controller.tuning_changed, controller.coupling_changed, self.mix.availability_changed):
            signal.connect(self.refresh_practice_tools)
        # The separated tracks finished loading: what the click needs from them changed.
        controller.track_mixer.loaded.connect(self.refresh_practice_tools)
        self.refresh_practice_tools()

    def refresh_practice_tools(self, *_arguments: object) -> None:
        """Brings the metronome and the count-in up to date with the player and the tracks."""
        controller = self.controller
        block = click_block(controller.has_recording, controller.are_tracks_loaded(), controller.has_click_grid())
        can_separate = controller.has_recording and not controller.are_tracks_loaded()
        tools = self.transport.practice_tools
        tools.apply_click(controller.click_settings(), block, can_separate)
        self.mix.click_strip.set_reason(click_block_text(block))

    def _set_click_bpm(self, bpm: float | None) -> None:
        self.controller.set_click_bpm(bpm)
        self._refresh_click_grid()

    # Practice settings of the open work.
    def _open_practice(self, paths: WorkPaths) -> None:
        """The click and the count-in come from the work's view.json (`_load_view_settings`)."""
        self._click_inputs = None

    def _save_click_settings(self) -> None:
        """The click or the count-in changed: they are saved with the work's view settings."""
        if self.paths is None or self.controller.click_settings() == self.view_settings.click:
            return
        self.view_settings.click = self.controller.click_settings()
        self._save_view_settings()

    def refresh_click_grid_after_job(self, job: Job) -> None:
        """The beats or the sections changed on disk: the click and the bar lines follow them without reopening the
        work."""
        if job.stage in (BEATS_STAGE, SCORE_STAGE, STRUCTURE_STAGE) and job.status == JobStatus.DONE:
            self._refresh_click_grid()
            self._update_measures()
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
