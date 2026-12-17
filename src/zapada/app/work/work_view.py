"""Work view: the stage (video and up to 2 viewers), the transport and the collapsible sidebar with the panels.

`WorkView` orchestrates the areas of the view, each one a mixin in its `work_<area>.py` module with its own state
(`_init_<area>_state`) and signals (`_connect_<area>_signals`); what they share is written in `WorkViewHost`
(work_view_host.py)."""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QHBoxLayout, QVBoxLayout, QWidget

from zapada.app.mixer.mix_view import MixPlayer, MixSection
from zapada.app.mixer.multitrack_section import MultitrackSection
from zapada.app.mixer.tracks_panel import lock_reason
from zapada.app.player.controller import DEFAULT_TRANSPOSE_SEMITONES, PlayerController
from zapada.app.player.live_piano import LivePiano
from zapada.app.player.live_voices import LiveVoices
from zapada.app.player.midi_render import MidiRenderer
from zapada.app.player.mpv_video import MpvVideoWidget
from zapada.app.player.part_render import PartRenderer
from zapada.app.player.pitch_speed import DEFAULT_FINE_CENTS, DEFAULT_REFERENCE_HZ
from zapada.app.player.transport import TransportBar
from zapada.app.settings import FULLSCREEN_KEYBOARD_CHOICES, AppSettings
from zapada.app.shortcuts import SHORTCUTS_BY_ID, tooltip_for
from zapada.app.tasks.error_messages import exception_text
from zapada.app.tasks.import_quality import read_quality
from zapada.app.tasks.jobs import JobQueue
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.ui import theme
from zapada.app.ui.live_text import on_language_change, translate
from zapada.app.ui.resize_handle import ThemedSplitter
from zapada.app.ui.track_visuals import track_label
from zapada.app.ui.vertical_scroll_area import VerticalScrollArea
from zapada.app.viewers.approach_cues import UPCOMING, CueMode
from zapada.app.viewers.note_choice_options import NoteChoiceController
from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT
from zapada.app.viewers.song_viewers import SongViewers
from zapada.app.viewers.sounding_notes import TRANSCRIBED_SOURCES
from zapada.app.viewers.viewer_catalog import (
    KARAOKE_VIEWER,
    PERCUSSION_VIEWER,
    PIANO_VIEWER,
    ROLL_VIEWER,
    STAFF_VIEWER,
    TABLATURE_VIEWER,
    find_instrument,
)
from zapada.app.viewers.winds.fingering_lines import FINGERING_VIEWERS, OPTION_INSTRUMENT
from zapada.app.work.annotations_panel import AnnotationsPanel
from zapada.app.work.export_panel import ExportPanel
from zapada.app.work.markers_store import MarkersDocument
from zapada.app.work.panels import AudioPanel, LoopsPanel, MarkersPanel, WorkActionsPanel
from zapada.app.work.sidebar import Sidebar
from zapada.app.work.stage import PIANO_PARTS, STAGE_PARTS, Stage
from zapada.app.work.stage_slots import StageSlots
from zapada.app.work.work_actions import WorkActionsMixin
from zapada.app.work.work_annotations import WorkAnnotationsMixin
from zapada.app.work.work_editing import HANDS_HISTORY, MIX_HISTORY, WorkEditingMixin
from zapada.app.work.work_export import WorkExportMixin
from zapada.app.work.work_harmony import WorkHarmonyMixin
from zapada.app.work.work_layout import WorkLayoutMixin
from zapada.app.work.work_listening import WorkListeningMixin
from zapada.app.work.work_lyrics import WorkLyricsMixin
from zapada.app.work.work_practice_tools import WorkPracticeToolsMixin
from zapada.app.work.work_sources import WorkSourcesMixin
from zapada.audio.audio_input import AudioInput
from zapada.audio.mix_state import MixPreset
from zapada.audio.playback_clock import PlaybackClock
from zapada.audio.playback_limits import DEFAULT_SPEED_PERCENT
from zapada.audio.track_tree import locked_tracks, track_settings
from zapada.instruments.keyboard_geometry import KEYBOARD_MODES
from zapada.score.harmony import Key, find_key
from zapada.score.score_reliability import find_unreliable_reason
from zapada.works import library
from zapada.works.media import MediaKind, work_kind
from zapada.works.parts import MIX_PART, leaves_to_transcribe
from zapada.works.stages import FETCH_STAGE
from zapada.works.view_state import (
    DEFAULT_PARTS_VISIBLE,
    NOTES_OWN,
    ROLL_MODES,
    STRING_VIEWERS,
    VIEW_FILE_NAME,
    VOICE_MODES,
    ViewSettings,
    ViewStateError,
    clamp_lookahead,
    merge_viewer_options,
    read_view_file,
    write_view_file,
)
from zapada.works.work import WorkPaths, declared_proxy, load_work, playback_video

logger = logging.getLogger(__name__)
NOTES_MODE_ACTIONS = {"own": NOTES_OWN, "scroll": ROLL_MODES[0], "falling": ROLL_MODES[1]}

REFRESH_INTERVAL_MS = 16
POLL_INTERVAL_MS = 2000
# The proportion of the splitter between the 2 viewers is saved in view.json on release, not at every step of the drag.
SPLIT_SAVE_DELAY_MS = 400
SIDEBAR_PAGES = (
    ("tracks", "ph.faders", "show_tracks"),
    ("loops", "ph.repeat", "show_loops"),
    ("markers", "ph.bookmarks", "show_markers"),
    ("annotations", "ph.note-pencil", "show_annotations"),
    ("practice", "ph.barbell", "show_practice"),
    ("audio", "ph.headphones", "show_audio"),
    ("work", "ph.sliders-horizontal", "show_work"),
    ("export", "ph.export", "show_export"),
)
# The rail separates the panels for practising from the ones about the work itself, from this page on.
SIDEBAR_WORK_PAGES_START = "work"


class WorkView(WorkPracticeToolsMixin, WorkEditingMixin, WorkAnnotationsMixin, WorkExportMixin, WorkLayoutMixin,
               WorkSourcesMixin, WorkListeningMixin, WorkActionsMixin, WorkLyricsMixin, WorkHarmonyMixin, QWidget):
    library_requested = Signal()
    task_requested = Signal(object)
    message_posted = Signal(str)
    # A toast with buttons: its text, its kind and the (button text, function) pairs.
    notice_posted = Signal(str, str, object)
    work_converted = Signal(object)
    title_changed = Signal(str)
    fullscreen_requested = Signal(bool)
    state_changed = Signal()
    sound_packs_needed = Signal(list)  # sound pack ids a shown or playing part would use and are not downloaded
    hands_changed = Signal()
    stages_changed = Signal()
    tuner_requested = Signal()

    def __init__(self, queue: JobQueue, settings: AppSettings | None = None, runner: PipelineRunner | None = None,
                 parent: QWidget | None = None,
                 live_piano_factory: Callable[[PlaybackClock, QObject], LivePiano] = LivePiano,
                 live_voices_factory: Callable[[PlaybackClock, QObject], LiveVoices] | None = None,
                 mix_player_factory: Callable[[QObject], MixPlayer] | None = None,
                 audio_input: AudioInput | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self.settings = settings or AppSettings()
        self.runner = runner or PipelineRunner(queue, self.settings)
        self.paths: WorkPaths | None = None
        self.work_document: dict = {}
        self.work_kind: MediaKind | None = None
        self.is_quick = False
        self.has_video = False
        # The video the work plays (its proxy, or the original without one); None for works without video.
        self.background_video: Path | None = None
        self.markers: MarkersDocument | None = None
        self.view_settings = ViewSettings(lookahead_seconds=self.settings.default_lookahead)
        self._score_unreliable_reason: str | None = None
        self._pending_video: Path | None = None
        self._pending_seek: float | None = None
        self._pending_silence: float | None = None
        self._loop_range: tuple[float, float] | None = None
        self._my_track = ""
        # Before the player: the first background task creates the relay of the background results, which must live
        # in the interface thread, and mpv may post from its event thread as soon as it exists.
        self._init_sources_state()

        self.video = MpvVideoWidget()
        self.controller = PlayerController(self.video.player, self)
        # The live piano starts loading when the window shows (main_window.run); meanwhile the WAV plays.
        self.live_piano = live_piano_factory(self.controller.clock, self)
        self.controller.attach_live_piano(self.live_piano)
        self.live_voices = (live_voices_factory or LiveVoices)(self.controller.clock, self)
        self.controller.attach_live_voices(self.live_voices)
        self.controller.attach_job_queue(queue)
        self.renderer = MidiRenderer(self)
        self.part_renderer = PartRenderer(self)
        self.export_renderer = PartRenderer(self)
        clock = self.controller.clock
        self.stage = Stage(self.video, clock)
        self.roll = self.stage.roll
        self.falling = self.stage.falling
        self.score_view = self.stage.score_view
        self.generic_roll = self.stage.generic_roll
        self.tablature = self.stage.tablature
        self.strings = self.stage.strings
        self.fingering = self.stage.fingering
        self.keyboard = self.stage.keyboard
        toolbar = self.stage.roll_controls
        self.source_combo = toolbar.source_combo
        self.compare_check = toolbar.compare_check
        self.compare_combo = toolbar.compare_combo
        self.notes_check = toolbar.notes_check
        self.fingering_check = toolbar.fingering_check
        self.spectrogram_check = toolbar.spectrogram_check
        self.spectrogram_slider = toolbar.spectrogram_slider
        self.statistics_bar = self.stage.statistics_bar
        self.transport = TransportBar(clock)
        self.timeline = self.transport.timeline
        self.markers_panel = MarkersPanel()
        self.annotations_panel = AnnotationsPanel()
        self.loops_panel = LoopsPanel()
        self.audio_panel = AudioPanel()
        self.actions_panel = WorkActionsPanel()
        self.export_panel = ExportPanel()
        self._init_practice_state(audio_input)
        # The player of the mix is the one of the work; the interface tests pass a double through mix_player_factory.
        self.mix = MixSection(self.controller if mix_player_factory is None else mix_player_factory(self), self)
        self.stage_slots = StageSlots(self.stage, queue, self._play_along_track, self.work_title, self)
        self.stage_slots.parts_refreshed.connect(self._refresh_solo_instrument)
        self.note_choices = NoteChoiceController(
            self.stage.note_choice_options, self.stage_slots.part_of, self.stage.shown_viewers, queue,
            self.stage_slots.transcribe, self)
        self.song_viewers = SongViewers(self.stage, self.settings, self)
        if self.microphone is not None:
            self.song_viewers.attach_microphone(self.microphone, clock)
        self.multitrack = MultitrackSection(self.controller, self.mix, self.stage_slots, queue, self)
        self.multitrack.view.set_header_width(self.settings.multitrack_header_width)
        self.multitrack.view.header_width_changed.connect(
            lambda width: setattr(self.settings, "multitrack_header_width", width))
        self.split_save_timer = QTimer(self)
        self.split_save_timer.setSingleShot(True)
        self.split_save_timer.setInterval(SPLIT_SAVE_DELAY_MS)
        self.split_save_timer.timeout.connect(self._save_view_settings)
        self.sidebar = Sidebar()
        self._init_listening_state()
        self._init_layout_state()
        self._init_actions_state()
        self._init_export_state()
        self._init_editing_state()
        self._init_annotations_state()
        self._init_lyrics_state()
        self._init_harmony_state()
        self._build_layout()
        self._connect_signals()
        self.stage.set_floating_geometry(self.settings.floating_keyboard_geometry)
        self.transport.set_keyboard_placement(self.settings.fullscreen_keyboard)
        self.stage.set_roll_help(not self.settings.is_roll_help_seen)
        self.stage.roll_note_hovered.connect(self._on_roll_note_hovered)

        self.frame_timer = QTimer(self)
        self.frame_timer.setInterval(REFRESH_INTERVAL_MS)
        self.frame_timer.timeout.connect(self._tick)
        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(POLL_INTERVAL_MS)
        self.poll_timer.timeout.connect(self._poll_files)
        self.stage.set_roll_mode(self.view_settings.roll_mode)
        self.stage.apply_sizes(self.settings.splitter_sizes(self.stage.roll_mode))
        on_language_change(self, self._update_notices)
        theme.palette_notifier.changed.connect(self.refresh_palette)

    def _play_along_track(self) -> str | None:
        """The Play along track (the part of the user on the stage); None without a mixer or a chosen track."""
        return self.mix.player.mix_state().your_part.track if self.mix.is_available() else None

    def work_title(self) -> str:
        return str(self.work_document.get("title") or self.paths.root.name) if self.paths is not None else ""

    @staticmethod
    def _scrollable(panel: QWidget) -> VerticalScrollArea:
        """The Work panel has many sections: with a short window it scrolls instead of widening the window."""
        area = VerticalScrollArea()
        area.setWidget(panel)
        return area

    def _on_roll_note_hovered(self) -> None:
        """The first note described by its tooltip: the hint of the rolls is not shown again."""
        if not self.settings.is_roll_help_seen:
            self.settings.is_roll_help_seen = True
            self.stage.set_roll_help(False)

    def _build_layout(self) -> None:
        panels = {"tracks": (self.mix.panel, lambda: translate("WorkView", "Tracks")),
                  "markers": (self.markers_panel, lambda: translate("WorkView", "Markers")),
                  "annotations": (self.annotations_panel, lambda: translate("WorkView", "Annotations")),
                  "loops": (self.loops_panel, lambda: translate("WorkView", "Loops")),
                  "practice": (self.practice_panel, lambda: translate("WorkView", "Practice")),
                  "audio": (self.audio_panel, lambda: translate("WorkView", "Audio")),
                  "work": (self.actions_panel, lambda: translate("WorkView", "Work")),
                  "export": (self.export_panel, lambda: translate("WorkView", "Export"))}
        for key, icon_name, action_id in SIDEBAR_PAGES:
            page, title = panels[key]
            if key in ("work", "export"):
                page = self._scrollable(page)
            if key == SIDEBAR_WORK_PAGES_START:
                self.sidebar.add_separator()
            self.sidebar.add_page(key, icon_name, title, page,
                                  lambda action_id=action_id: tooltip_for(SHORTCUTS_BY_ID[action_id]))
        self.sidebar.show_page(self.settings.sidebar_page if self.settings.sidebar_page in self.sidebar.pages()
                               else "tracks")
        self.sidebar.set_collapsed(self.settings.is_sidebar_collapsed, is_animated=False)
        self.sidebar.set_page_available("tracks", self.mix.is_available())
        self.center = QWidget()
        self.center.setObjectName("Center")
        self.center_layout = QVBoxLayout(self.center)
        self.center_layout.setContentsMargins(0, 0, 0, 0)
        self.center_layout.setSpacing(0)
        # The top row (the multitrack and the video side by side) above the stage with its viewers.
        self.video_splitter = self.stage.video_splitter
        self.video_splitter.set_lead(self.multitrack.view)
        self.work_area = self.stage.work_splitter
        self.work_area.addWidget(self.stage)
        self.work_area.setStretchFactor(0, 1)
        self.work_area.setStretchFactor(1, 1)
        # Below the top row and the stage and above the transport goes the mixer.
        self.center_splitter = ThemedSplitter(Qt.Orientation.Vertical)
        self.center_splitter.addWidget(self.work_area)
        self.center_splitter.addWidget(self.multitrack.dock)
        self.center_splitter.setStretchFactor(0, 1)
        self.center_splitter.setStretchFactor(1, 0)
        self.center_layout.addWidget(self.center_splitter, 1)
        self.center_layout.addWidget(self.transport)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.center, 1)
        layout.addWidget(self.sidebar)

    def _connect_signals(self) -> None:
        self._connect_player_signals()
        self._connect_viewer_signals()
        self._connect_stage_signals()
        self._connect_sources_signals()
        self._connect_listening_signals()
        self._connect_layout_signals()
        self._connect_actions_signals()
        self._connect_export_signals()
        self._connect_editing_signals()
        self._connect_annotations_signals()
        self._connect_lyrics_signals()
        self._connect_harmony_signals()
        self._connect_practice_signals()
        self.stage.bar_layout_requested.connect(self.set_bar_layout)
        self.multitrack.view.top_bar.layout_setting_requested.connect(self.set_bar_layout)
        self._connect_row_headers()
        self.stage.anticipation_chosen.connect(self.set_anticipation)
        self.stage.anticipation_seconds_requested.connect(self.set_anticipation_seconds)
        self.apply_viewer_settings()

    def _connect_row_headers(self) -> None:
        """M and S of the rows of the drums and the percussion: the same mixer state as the Tracks panel."""
        player = self.mix.player
        for canvas in (self.stage.drums, self.stage.percussion):
            canvas.row_headers.mute_toggled.connect(player.set_track_muted)
            canvas.row_headers.solo_toggled.connect(player.set_track_solo)
        player.mix_state_changed.connect(self._show_row_mix)
        self.song_viewers.row_tracks_changed.connect(lambda: self._show_row_mix(player.mix_state()))

    def _show_row_mix(self, state) -> None:
        available = frozenset(self.controller.mix_track_ids())
        locks = {track: lock_reason(group) for track, group in locked_tracks(self.mix.tree, state).items()}
        for canvas in (self.stage.drums, self.stage.percussion):
            states = {track: (track_settings(state, track).is_muted, track_settings(state, track).is_soloed)
                      for track in canvas.row_tracks.values()}
            canvas.row_headers.set_track_states(states, available, locks)

    def _connect_player_signals(self) -> None:
        """The transport asks the player; the player tells the transport, the timeline and the view what changed."""
        controller, transport = self.controller, self.transport
        transport.play_toggled.connect(controller.toggle_pause)
        transport.seek_relative_requested.connect(controller.seek_relative)
        transport.frame_step_requested.connect(controller.step_frame)
        transport.speed_requested.connect(controller.set_speed_percent)
        transport.transpose_step_requested.connect(
            lambda step: controller.set_transpose(controller.transpose_semitones + step))
        transport.transpose_reset_requested.connect(lambda: controller.set_transpose(DEFAULT_TRANSPOSE_SEMITONES))
        transport.fine_tuning_requested.connect(controller.set_fine_tuning)
        transport.coupling_requested.connect(controller.set_coupled)
        transport.loop_start_requested.connect(controller.mark_loop_start)
        transport.loop_end_requested.connect(controller.mark_loop_end)
        transport.loop_clear_requested.connect(controller.clear_loop)
        transport.volume.volume_changed.connect(controller.set_volume)
        transport.volume.mute_toggled.connect(controller.set_muted)
        dock = self.multitrack.dock
        dock.set_master_volume(transport.volume.slider.value())
        transport.volume.slider.valueChanged.connect(dock.set_master_volume)
        dock.master_volume_changed.connect(transport.volume.slider.setValue)
        self.timeline.seek_requested.connect(controller.seek)
        self.video.clicked.connect(controller.toggle_pause)
        self.video.render_ready.connect(self._load_pending_video)
        controller.pause_changed.connect(self._on_pause_changed)
        controller.position_changed.connect(self._on_position_changed)
        controller.speed_changed.connect(transport.set_speed)
        controller.coupling_changed.connect(transport.set_coupled)
        controller.transpose_changed.connect(transport.set_transpose)
        controller.transpose_changed.connect(self._on_transpose_changed)
        controller.tuning_changed.connect(transport.set_fine_tuning)
        controller.tuning_changed.connect(self._save_tuning)
        controller.duration_changed.connect(lambda _duration: self.timeline.update())
        controller.loop_changed.connect(self._on_loop_changed)
        controller.error_occurred.connect(self.message_posted)
        controller.file_loaded.connect(self._apply_pending_seek)

    def _connect_viewer_signals(self) -> None:
        """Clicking a viewer seeks; its toolbar changes how it shows the notes."""
        seek = self.controller.seek
        for viewer in (self.roll, self.falling, self.score_view, self.generic_roll, self.tablature,
                       *self.strings.canvases.values(), *self.fingering.canvases.values(), self.stage.drums,
                       self.stage.percussion, self.stage.voice):
            viewer.seek_requested.connect(seek)
        for notation in self.stage.notations.values():
            notation.seek_requested.connect(seek)
        self.score_view.layout_chosen.connect(self._on_score_layout_chosen)
        self.score_view.key_changed.connect(self._on_staff_key_changed)
        toolbar = self.stage.roll_controls
        toolbar.view_mode.selected.connect(self.set_roll_mode)
        toolbar.lookahead_requested.connect(self.falling.set_lookahead)
        toolbar.zoom_in_button.clicked.connect(lambda: self.roll.zoom(1))
        toolbar.zoom_out_button.clicked.connect(lambda: self.roll.zoom(-1))
        self.falling.lookahead_changed.connect(self._on_lookahead_changed)
        self.stage.roll_options.zoom_in_button.clicked.connect(lambda: self.generic_roll.zoom(1))
        self.stage.roll_options.zoom_out_button.clicked.connect(lambda: self.generic_roll.zoom(-1))
        self.stage.percussion_options.zoom_in_button.clicked.connect(
            lambda: self.stage.zoom_viewer(PERCUSSION_VIEWER, 1))
        self.stage.percussion_options.zoom_out_button.clicked.connect(
            lambda: self.stage.zoom_viewer(PERCUSSION_VIEWER, -1))
        tablature_zoom = self.stage.tablature_options.zoom
        tablature_zoom.zoom_in_button.clicked.connect(lambda: self.tablature.zoom(1))
        tablature_zoom.zoom_out_button.clicked.connect(lambda: self.tablature.zoom(-1))
        self.song_viewers.message_posted.connect(self.message_posted)

    def _connect_stage_signals(self) -> None:
        """What shows in each slot of the stage, the parts of the work and the mixer that chooses them."""
        self.stage.close_requested.connect(self.close_part)
        self.stage.part_toggle_requested.connect(self.toggle_part)
        self.stage.work_splitter.splitterMoved.connect(lambda _position, _index: self._save_splitter_sizes())
        self.stage.piano_splitter.splitterMoved.connect(lambda _position, _index: self._save_splitter_sizes())
        self.stage.layout_changed.connect(self.split_save_timer.start)
        self.stage.layout_changed.connect(self._save_splitter_sizes)
        slots = self.stage_slots
        slots.part_toggle_requested.connect(self.toggle_part)
        slots.slots_changed.connect(self._on_slots_changed)
        slots.read_as_applied.connect(self._apply_read_as_instrument)
        slots.read_as_changed.connect(self._save_view_settings)
        slots.read_as_changed.connect(self.refresh_part_renders)
        self.part_renderer.packs_missing.connect(self.sound_packs_needed)
        slots.split_moved.connect(self.split_save_timer.start)
        slots.message_posted.connect(self.message_posted)
        slots.bars_refreshed.connect(self.note_choices.refresh)
        self.note_choices.message_posted.connect(self.message_posted)
        self.note_choices.notes_applied.connect(self._refresh_after_new_notes)
        self.note_choices.bar_refresh_requested.connect(self._refresh_viewer_bar)
        self.mix.notes_requested.connect(self.show_track_notes)
        self.mix.score_requested.connect(lambda: self.show_part("score"))
        self.mix.message_posted.connect(self.message_posted)
        self.mix.state_changed.connect(self.state_changed)
        self.mix.state_changed.connect(self._on_my_part_maybe_changed)
        self.mix.curation_changed.connect(self._on_curation_changed)
        self.mix.track_renamed.connect(self._on_track_renamed)
        self.multitrack.view.follow_chip.toggled.connect(lambda _checked: self.state_changed.emit())

    def callbacks(self) -> dict[str, Callable[[], None]]:
        """The actions of the work view by id (see shortcuts.SHORTCUTS)."""
        controller = self.controller
        actions = {
            "play_pause": controller.toggle_pause,
            "seek_back_5": lambda: controller.seek_relative(-5),
            "seek_forward_5": lambda: controller.seek_relative(5),
            "seek_back_1": lambda: controller.seek_relative(-1),
            "seek_forward_1": lambda: controller.seek_relative(1),
            "seek_back_30": lambda: controller.seek_relative(-30),
            "seek_forward_30": lambda: controller.seek_relative(30),
            "frame_back": lambda: controller.step_frame(-1),
            "frame_forward": lambda: controller.step_frame(1),
            "speed_down": lambda: controller.change_speed(-1),
            "speed_up": lambda: controller.change_speed(1),
            "speed_reset": lambda: controller.set_speed_percent(DEFAULT_SPEED_PERCENT),
            "transpose_up": lambda: controller.set_transpose(controller.transpose_semitones + 1),
            "transpose_down": lambda: controller.set_transpose(controller.transpose_semitones - 1),
            "transpose_reset": lambda: controller.set_transpose(DEFAULT_TRANSPOSE_SEMITONES),
            "fine_tuning_reset": lambda: controller.set_fine_tuning(DEFAULT_FINE_CENTS, DEFAULT_REFERENCE_HZ),
            "go_start": lambda: controller.seek(0.0),
            "go_end": lambda: controller.seek(max(0.0, controller.clock.duration - 0.1)),
            "toggle_mute": self.toggle_mute,
            "add_marker": self.add_marker_here,
            "add_annotation": self.add_annotation_here,
            "add_marker_named": lambda: self.add_marker_here(is_label_asked=True),
            "add_downbeat": self.add_downbeat_here,
            "undo_downbeat": self.undo_downbeat,
            "clear_downbeats": self.markers_panel.clear_downbeats,
            "tap_next_measure": self.tap_next_measure,
            "previous_marker": self.jump_previous_marker,
            "next_marker": self.jump_next_marker,
            "cycle_loop": controller.cycle_loop_point,
            "save_loop": self.save_current_loop,
            "clear_loop": controller.clear_loop,
            "toggle_practice": self.practice_panel.toggle,
            "toggle_click": self.click_panel.toggle_click,
            "cycle_count_in": self.click_panel.cycle_count_in,
            "cycle_listening": self.cycle_listening_mode,
            "cycle_source": self.cycle_source,
            "toggle_compare": self.compare_check.toggle,
            "toggle_notes": self.notes_check.toggle,
            "toggle_fingering": self.fingering_check.toggle,
            "toggle_my_voice": self.song_viewers.toggle_my_voice,
            "toggle_spectrogram": self.spectrogram_check.toggle,
            "zoom_in": lambda: self.zoom(1),
            "zoom_out": lambda: self.zoom(-1),
            "reload_sources": lambda: self.reload_sources(is_forced=True),
            "toggle_sidebar": self.sidebar.toggle,
            "show_chord_sheet": self.show_chord_sheet,
            "toggle_roll_view": self.cycle_roll_mode,
            **{f"notes_mode_{name}": partial(self.set_notes_mode, mode) for name, mode in NOTES_MODE_ACTIONS.items()},
            "toggle_fullscreen": lambda: self.fullscreen_requested.emit(not self.is_fullscreen),
            "exit_fullscreen": self.escape,
            "hand_left": lambda: self.move_selection_to_hand(HAND_LEFT),
            "hand_right": lambda: self.move_selection_to_hand(HAND_RIGHT),
            "hand_swap": self.swap_selection_hands,
            "undo": self.undo,
            "redo": self.redo,
            "undo_hands": lambda: self.undo(HANDS_HISTORY),
            "redo_hands": lambda: self.redo(HANDS_HISTORY),
            "undo_mix": lambda: self.undo(MIX_HISTORY),
            "redo_mix": lambda: self.redo(MIX_HISTORY),
            "clear_selection": self.hand_editor.clear,
            "cycle_keyboard_placement": self.cycle_keyboard_placement,
            **{f"keyboard_placement_{code}": partial(self.set_keyboard_placement, code, is_announced=True)
               for code in FULLSCREEN_KEYBOARD_CHOICES},
            "cycle_keyboard_mode": self.cycle_keyboard_mode,
            "align_keyboard": lambda: self.set_alignment_editing(not self.keyboard.is_alignment_editing()),
            "reset_alignment": self.reset_alignment,
        }
        for part in STAGE_PARTS:
            actions[f"toggle_{part}"] = lambda name=part: self.toggle_part(name)
        actions.update({
            "toggle_score": lambda: self.stage_slots.toggle_viewer(STAFF_VIEWER),
            "choose_viewer": lambda: self.stage_slots.show_viewer_menu(),
            "toggle_split": self.stage_slots.toggle_split,
            "choose_part": lambda: self.stage_slots.show_part_menu(),
            "back_to_my_part": lambda: self.stage_slots.back_to_my_part(),
            "toggle_compact_strings": lambda: self.strings.toggle_compact(self._shown_string_viewers()),
            "note_sensitivity_up": lambda: self.note_choices.step_sensitivity(1),
            "note_sensitivity_down": lambda: self.note_choices.step_sensitivity(-1),
            "note_sensitivity_reset": self.note_choices.reset_sensitivity,
            "choose_note_engine": self.note_choices.show_engines,
            "toggle_karaoke": lambda: self.stage_slots.toggle_viewer(KARAOKE_VIEWER),
            "toggle_drum_kit": self.stage.drum_options.kit_button.toggle,
            "toggle_upcoming": self.toggle_upcoming,
            "button_system_c": lambda: self.fingering.choose_accordion("system", "C"),
            "button_system_b": lambda: self.fingering.choose_accordion("system", "B"),
            "button_rows_3": lambda: self.fingering.choose_accordion("rows", "3"),
            "button_rows_5": lambda: self.fingering.choose_accordion("rows", "5"),
            "karaoke_settings": self.song_viewers.show_karaoke_settings,
        })
        for mode in VOICE_MODES:
            actions[f"voice_mode_{mode}"] = lambda name=mode: self.song_viewers.choose_voice_mode(name)
        for key, _icon, action_id in SIDEBAR_PAGES:
            actions[action_id] = lambda name=key: self.sidebar.show_page(name)
        actions.update({
            "show_tracks": self.toggle_tracks_panel,
            "toggle_play_along": self.mix.toggle_enabled,
            "show_play_along": self.mix.show_panel,
            "mix_all": lambda: self.mix.request_preset(MixPreset.ALL),
            "mix_without_my_part": lambda: self.mix.request_preset(MixPreset.WITHOUT_MY_PART),
            "mix_only_my_part": lambda: self.mix.request_preset(MixPreset.ONLY_MY_PART),
            "optimize_mix": self.mix.optimize,
            "show_all_parts": self.show_all_parts,
            "open_selected_part": self.open_selected_part,
            "toggle_follow_playhead": lambda: self.multitrack.view.set_following(
                not self.multitrack.view.is_following()),
            "show_whole_work": self.multitrack.view.show_whole_work,
            "toggle_mixer": lambda: self.set_mixer_open(not self.view_settings.is_mixer_open),
            "toggle_mixer_maximized": self.toggle_mixer_maximized,
            "export_video": self.open_export_dialog,
            "export_audio": self.open_audio_export_dialog,
            "export_midi": self.export_midi,
            "export_package": self.export_package,
        })
        return actions

    def zoom(self, direction: int) -> None:
        """+ and -: on the multitrack (without an open part) they zoom the lanes; otherwise, the roll."""
        if self.multitrack.view.isVisible() and not self.is_part_open():
            self.multitrack.view.zoom(direction)
        else:
            self.roll.zoom(direction)

    def toggle_tracks_panel(self) -> None:
        """Shortcut T: opens or closes the Tracks panel; in a work of a single track it explains why it is not
        there."""
        if self.mix.is_available():
            self.sidebar.toggle_page("tracks")
        else:
            self.mix.explain_unavailable()

    def show_part(self, part: str) -> None:
        """Shows a part of the stage if it was hidden: the video, or the keyboard or the notes of the piano viewer, or
        the staff viewer ("score")."""
        if part == "score":
            self.stage_slots.show_viewer(STAFF_VIEWER)
        elif not self.stage.is_part_shown(part):
            self.toggle_part(part)

    def show_track_notes(self, track: str) -> None:
        """The notes button of a track: the part on top, in its native viewer (the bass in the tablature). On the
        multitrack, a track with a lane opens as a part (strip on top and its viewer below)."""
        if self.multitrack.is_multitrack() and self._is_part_track(track):
            self.open_part(track)
            is_shown = self.stage_slots.open_part_track == track
        else:
            is_shown = self.stage_slots.show_part_in_its_viewer(track)
        part = self.stage_slots.find_part(track)
        if not is_shown or part is None:
            return
        if self.stage.slots[0].viewer == PIANO_VIEWER and not self.stage.visible_parts["roll"]:
            self.toggle_part("roll")
        self.message_posted.emit(self.tr("Notes of {track} on the stage").format(track=track_label(part)))

    def escape(self) -> None:
        """Esc clears the note selection; without a selection it goes back to every part from an open part and,
        otherwise, it leaves full screen."""
        if self.hand_editor.has_selection():
            self.hand_editor.clear()
        elif self.is_part_open() and not self.is_fullscreen:
            self.show_all_parts()
        else:
            self.fullscreen_requested.emit(False)

    def _save_tuning(self, cents: int, reference_hz: int) -> None:
        if self.paths is not None:
            self.settings.set_work_tuning(self.paths.root, cents, reference_hz)

    def _on_transpose_changed(self, semitones: int) -> None:
        """Everything shown follows the audio: the roll, the falling notes, the keyboards and the range of the
        statistics bar."""
        self.roll.set_transpose(semitones)
        self.generic_roll.set_transpose(semitones)
        self._apply_staff_transpose()
        for widget in (*self.stage.visual_widgets(), self.stage.floating_keyboard.keyboard):
            widget.set_transpose(semitones)
        self._apply_tablature()
        self._apply_family_viewers()
        if not self.statistics_bar.shows_message():
            self.refresh_statistics()

    def checked_states(self) -> dict[str, bool]:
        """The state of the checkable actions (header and palette), all together: whoever goes through every action
        asks once instead of building it again for each one."""
        return {
            "toggle_video": self.stage.visible_parts["video"],
            "toggle_keyboard": self._is_piano_part_on_stage("keyboard"),
            "toggle_roll": self._is_piano_part_on_stage("roll"),
            "toggle_score": STAFF_VIEWER in self.stage.shown_viewers(),
            "toggle_split": len(self.stage.slots) > 1,
            "toggle_follow_playhead": self.multitrack.view.is_following(),
            "toggle_mixer": self.view_settings.is_mixer_open,
            "toggle_mixer_maximized": self.view_settings.is_mixer_maximized,
            "toggle_karaoke": KARAOKE_VIEWER in self.stage.shown_viewers(),
            **{f"voice_mode_{mode}": self.song_viewers.voice_mode() == mode for mode in VOICE_MODES},
            "toggle_drum_kit": self.stage.drum_options.kit_button.isChecked(),
            "toggle_upcoming": UPCOMING.is_shown,
            "button_system_c": self.fingering.accordion_choice("system") == "C",
            "button_system_b": self.fingering.accordion_choice("system") == "B",
            "button_rows_3": self.fingering.accordion_choice("rows") == "3",
            "button_rows_5": self.fingering.accordion_choice("rows") == "5",
            "toggle_sidebar": not self.sidebar.is_collapsed(),
            "toggle_fullscreen": self.is_fullscreen,
            **{f"keyboard_placement_{code}": self.settings.fullscreen_keyboard == code
               for code in FULLSCREEN_KEYBOARD_CHOICES},
            "align_keyboard": self.keyboard.is_alignment_editing(),
            "toggle_compare": self.compare_check.isChecked(),
            "toggle_notes": self.notes_check.isChecked(),
            "toggle_fingering": self.fingering_check.isChecked(),
            "toggle_my_voice": self.song_viewers.is_my_voice_on(),
            "toggle_spectrogram": self.spectrogram_check.isChecked(),
            **{f"notes_mode_{name}": self.is_notes_mode_on(mode) for name, mode in NOTES_MODE_ACTIONS.items()},
        }

    def checked_state(self, action_id: str, states: dict[str, bool] | None = None) -> bool | None:
        """The state of a checkable action; None if the action is not checkable. `states` is the result of
        `checked_states` already computed."""
        states = self.checked_states() if states is None else states
        if action_id in states:
            return states[action_id]
        return self.mix.checked_state(action_id)

    def _is_piano_part_on_stage(self, part: str) -> bool:
        return PIANO_VIEWER in self.stage.shown_viewers() and self.stage.visible_parts[part]

    # The open work.

    def open_work(self, root: Path) -> None:
        """Loads a work: video (proxy), markers, note sources and the saved view."""
        if self.paths is not None:
            self.close_work()
        paths, document = load_work(root)
        self.paths, self.work_document = paths, document
        kind = self.work_kind = work_kind(document)
        self.note_choices.open_work(paths.root)
        self.undo_order.clear()
        self.is_quick = library.is_quick_work(paths.root)
        self.title_changed.emit(self.work_title())
        self.stage.set_frame_size(self._frame_size())
        self.actions_panel.set_is_quick(self.is_quick)
        self.actions_panel.set_is_score(kind == MediaKind.SCORE)
        self._refresh_separate_action()
        self.controller.has_recording = kind not in (MediaKind.MIDI, MediaKind.SCORE)
        self.has_video = kind == MediaKind.VIDEO
        self.stage.video_frame.set_has_video(self.has_video)
        self.controller.stop_practice()
        self.controller.set_loop(None, None)
        self.controller.set_coupled(False)
        self.controller.set_speed_percent(self.settings.work_speed(paths.root))
        self.controller.set_transpose(0)
        self.controller.set_fine_tuning(self.settings.work_fine_cents(paths.root),
                                        self.settings.work_reference_hz(paths.root))
        self.controller.set_coupled(self.settings.is_work_coupled(paths.root))
        self._reset_listening()
        self.controller.clock.duration = float(document.get("duration") or 0.0)
        self._pending_silence = None
        position = self.settings.work_position(paths.root)
        self._pending_seek = position if position > 1.0 else None
        self._warn_about_optical_reading(paths, kind)
        video = self._resolve_video(paths, document)
        self.offer_reprocess()
        self.background_video = video if self.has_video else None
        self._pending_video = video
        self._load_pending_video()
        self.markers = MarkersDocument(paths.markers_file, self)
        self.markers.changed.connect(self._on_markers_changed)
        self.markers.error_occurred.connect(self._on_markers_error)
        self.markers_panel.set_document(self.markers)
        self.loops_panel.set_document(self.markers)
        self._open_practice(paths)
        self._open_annotations()
        self._reset_sources()
        self._score_unreliable_reason = find_unreliable_reason(kind, paths.find_original())
        self._load_view_settings()
        self.reload_sources(is_forced=True)
        self._on_markers_changed()
        self._refresh_score_sources()
        self.mix.open_work(paths, library.work_id_of(paths.root), *self._mix_work_parts())
        self.multitrack.open_work(paths)
        self.refresh_sung_offers()
        self.requested_part_track = ""
        self._update_measures()
        self.apply_chord_view_settings()
        self.load_harmony()
        self._apply_work_layout()
        self._refresh_transcriptions()
        self._my_track = self.stage_slots.my_track()
        self.stage_slots.refresh_bars()
        self._rebuild_layers()
        self.transport.update_time()
        self.poll_timer.start()

    def close_work(self) -> None:
        """Saves where the work was left and lets it go: nothing keeps reading or editing a closed work."""
        self.frame_timer.stop()
        self.poll_timer.stop()
        self.sources_task.cancel()
        if self.paths is not None and not self.controller.is_terminated:
            self.settings.set_work_state(self.paths.root, self.controller.current_time(),
                                         self.controller.independent_speed_percent, self.controller.is_coupled)
        self.controller.pause()
        self.part_renderer.cancel()
        self.export_renderer.cancel()
        self.mix.close_work()
        self.multitrack.close_work()
        self.close_chord_sheet()
        self.close_lyrics_editor()
        self.note_choices.open_work(None)
        self._close_markers()
        self._close_annotations()
        self.paths = None
        self.work_document = {}
        self.work_kind = None
        self.background_video = None

    def _close_markers(self) -> None:
        """The markers of the closed work leave their panels, so nothing edits a work that is gone."""
        self.markers_panel.set_document(None)
        self.loops_panel.set_document(None)
        if self.markers is not None:
            self.markers.deleteLater()
            self.markers = None

    def shutdown(self) -> None:
        """Idempotent: closeEvent can arrive more than once and mpv no longer answers after it ends."""
        if self.controller.is_terminated:
            return
        self.close_work()
        self.video.release_render_context()
        self.controller.shutdown()

    def _refresh_after_new_notes(self) -> None:
        """The notes of the work changed on disk (a job finished, or another sensitivity or engine was chosen for a
        part): parts, bars, sources, Play along and the multitrack are read again."""
        self.stage_slots.refresh_parts()
        if not (self.paths.transcription_dir / VIEW_FILE_NAME).is_file():
            self.stage_slots.follow_solo_part()
        self.stage_slots.refresh_bars()
        self.reload_sources(is_forced=True)
        self._refresh_separate_action()
        self.mix.refresh_work(self.paths, *self._mix_work_parts())
        self.multitrack.refresh_work()
        self._apply_work_layout()
        self._refresh_transcriptions()
        self.refresh_part_renders()
        self.refresh_sung_offers()

    def _on_curation_changed(self) -> None:
        """A unit recovered from or removed into Others: the Part menu (with the Work panel's solo instrument, which
        depends on which parts stayed) and the multitrack lanes are built again."""
        self.stage_slots.refresh_parts()
        self.stage_slots.refresh_bars()
        self.multitrack.refresh_work()
        self._apply_work_layout()
        if not self.mix.player.is_recurating():
            self.request_track_spectrograms()

    # The viewer bars and the upcoming notes: app settings, the same in every viewer.

    def apply_viewer_settings(self) -> None:
        """The layout of the viewer bars and the Upcoming cue, from the settings."""
        self.stage.set_bar_layout(self.settings.bar_layout)
        self.multitrack.view.set_bar_layout(self.settings.bar_layout)
        self.apply_upcoming_settings()

    def apply_upcoming_settings(self) -> None:
        """The cue and its window from the settings: only the state, the group of each bar and a repaint change."""
        UPCOMING.choose(CueMode(self.settings.anticipation))
        UPCOMING.seconds = self.settings.anticipation_seconds
        self.stage.show_upcoming_state(UPCOMING.cue.value, UPCOMING.seconds)
        self._repaint_visuals()
        self.state_changed.emit()

    def set_bar_layout(self, setting: str) -> None:
        """The layout of every bar of viewers, the multitrack's included."""
        self.settings.bar_layout = setting
        self.stage.set_bar_layout(setting)
        self.multitrack.view.set_bar_layout(setting)

    def set_anticipation(self, mode: str) -> None:
        self.settings.anticipation = mode
        self.apply_upcoming_settings()

    def set_anticipation_seconds(self, seconds: float) -> None:
        self.settings.anticipation_seconds = seconds
        self.apply_upcoming_settings()

    def toggle_upcoming(self) -> None:
        """The cue off, or back to the last style chosen (command palette and its shortcut)."""
        self.set_anticipation(UPCOMING.toggled().value)

    def _on_track_renamed(self, track: str) -> None:
        """The person renamed a track: its name and icon everywhere, its sheet in the Part menu, the viewer that shows
        it, its lane and its MIDI sound follow. If its new instrument is transcribed by another engine, its notes are
        outdated and the Reprocess notice offers to redo them (never redone by itself)."""
        self.stage_slots.refresh_parts()
        self.stage_slots.follow_renamed_part(track)
        self.stage_slots.refresh_bars()
        self.reload_sources(is_forced=True)
        self.multitrack.refresh_work()
        self._apply_work_layout()
        self._refresh_transcriptions()
        self.refresh_part_renders()
        self._refresh_missing_steps()
        self.offer_reprocess()

    def apply_grouping(self) -> None:
        """The grouping settings changed (Settings): the open work's tree of tracks is derived again from the same
        files, without separating, and the instruments that became leaves are queued for transcription, as a manual
        Split does."""
        if self.paths is None or not self.mix.is_available():
            return
        self.mix.player.reload_curation()
        for track in leaves_to_transcribe(self.paths.root):
            self.stage_slots.transcribe(track)

    def refresh_palette(self) -> None:
        """The data palette changed (Settings or the command palette): the viewers, the statistics bar and the mixer
        take the new colors at once, without loading the work again."""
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

    def _mix_work_parts(self) -> tuple[frozenset[str], bool]:
        """What the mixer shows of the work: the parts with notes (the piano if it has transcribed sources, and the
        transcribed tracks) and whether it has a score."""
        tracks = {part.track for part in self.stage_slots.parts if part.has_notes and part.track != MIX_PART}
        if TRANSCRIBED_SOURCES & set(self.available_sources):
            tracks.add("piano")
        return frozenset(tracks), self.score_view.sources is not None

    def _load_view_settings(self) -> None:
        """Reads view.json (keyboard mode, alignment, lookahead, notes view, visible parts and viewers)."""
        defaults = ViewSettings(lookahead_seconds=self.settings.default_lookahead)
        path = self.paths.transcription_dir / VIEW_FILE_NAME
        try:
            view = read_view_file(path) if path.is_file() else defaults
        except ViewStateError as error:
            logger.error("Could not read %s: %s", path, error)
            self.message_posted.emit(
                self.tr("Could not read the saved view: {error}").format(error=exception_text(error)))
            view = defaults
        self.view_settings = view
        self.controller.set_click_settings(view.click)
        self.stage.set_manual_alignment(view.manual_alignment)
        self.set_keyboard_mode(view.keyboard_mode, is_saved=False)
        self.stage.roll_controls.set_default_lookahead(self.settings.default_lookahead)
        # Without signals: saving in the middle of the load would write the previous stage (viewers and mode) to
        # view.json.
        self.falling.blockSignals(True)
        self.falling.set_lookahead(view.lookahead_seconds)
        self.falling.blockSignals(False)
        self.stage.roll_controls.set_lookahead(self.falling.lookahead())
        # A piano viewer saved with both of its parts hidden gets them back from the stage when it shows
        # (`Stage.set_slots`).
        self.stage.set_parts_visible({part: bool(view.panels.get(part, DEFAULT_PARTS_VISIBLE[part]))
                                      for part in STAGE_PARTS})
        self.tablature_instrument_id = view.tablature_instrument if find_instrument(view.tablature_instrument) else ""
        self._tab_key = None
        self.strings.set_options(view.viewer_options, view.chord_capo)
        self.fingering.set_options(view.viewer_options)
        self.stage_slots.open_work(self.paths.root, view.stage_slots if path.is_file() else None, view.read_as)
        self.song_viewers.set_options(view.viewer_options)
        self.stage.notes_modes.set_options(view.viewer_options)
        self.notes_check.blockSignals(True)
        self.notes_check.setChecked(view.is_notes_visible)
        self.notes_check.blockSignals(False)
        self.roll.set_notes_visible(view.is_notes_visible)
        self.falling.set_notes_visible(view.is_notes_visible)
        self.fingering_check.blockSignals(True)
        self.fingering_check.setChecked(view.is_fingering_visible)
        self.fingering_check.blockSignals(False)
        self._apply_fingering_visible(view.is_fingering_visible)
        statistics_action = self.stage.roll_controls.statistics_check
        statistics_action.blockSignals(True)
        statistics_action.setChecked(view.is_statistics_visible)
        statistics_action.blockSignals(False)
        self.statistics_bar.setVisible(view.is_statistics_visible)
        self.set_roll_mode(view.roll_mode, is_saved=False)
        self.stage.set_fullscreen(self.is_fullscreen, self.fullscreen_keyboard_placement(),
                                self.stage.is_viewer_overlay)
        self.stage.set_part_shares(view.part_shares)
        self.stage.apply_sizes(self.settings.splitter_sizes(self.stage.roll_mode))
        self.stage.apply_split_sizes(view.split_sizes)
        self.score_view.set_unreliable_reason(self._score_unreliable_reason)
        self.score_view.set_layout(view.score_layout)
        self.score_view.set_staff_key(find_key(view.staff_key) if view.staff_key else None)
        self.state_changed.emit()

    def _on_score_layout_chosen(self, layout: str) -> None:
        self.view_settings.score_layout = layout
        self._save_view_settings()

    def _on_staff_key_changed(self, key: Key | None) -> None:
        self.view_settings.staff_key = "" if key is None else key.label()
        self._save_view_settings()

    def _save_view_settings(self) -> None:
        if self.paths is None:
            return
        self.view_settings.panels = {part: self.stage.visible_parts[part] for part in STAGE_PARTS}
        self.view_settings.stage_slots = self.stage.slots
        self.view_settings.read_as = dict(self.stage_slots.read_as)
        self.view_settings.split_sizes = self.stage.split_sizes() or self.view_settings.split_sizes
        self.view_settings.part_shares = self.stage.part_shares_to_save()
        self.view_settings.tablature_instrument = self.tablature_instrument_id
        self.view_settings.viewer_options = merge_viewer_options(
            self.strings.options(), self.fingering.options(), self.song_viewers.options(),
            self.stage.notes_modes.options())
        self.view_settings.chord_capo = self.strings.capo
        self.view_settings.roll_mode = self.stage.roll_mode
        self.view_settings.is_notes_visible = self.notes_check.isChecked()
        self.view_settings.is_fingering_visible = self.fingering_check.isChecked()
        self.view_settings.is_statistics_visible = self.stage.roll_controls.statistics_check.isChecked()
        self.view_settings.lookahead_seconds = self.falling.lookahead()
        try:
            write_view_file(self.paths.transcription_dir / VIEW_FILE_NAME, self.view_settings)
        except ViewStateError as error:
            logger.error("Could not save the view of %s: %s", self.paths.root, error)
            self.message_posted.emit(self.tr("Could not save the view: {error}").format(error=exception_text(error)))

    # Media of the work.

    def _frame_size(self) -> tuple[int, int] | None:
        width, height = self.work_document.get("width"), self.work_document.get("height")
        return (int(width), int(height)) if width and height else None

    def _is_awaiting_render_context(self) -> bool:
        """There is media to load and the video has no render context yet. The QRhi widget creates it only when it
        shows: if the video panel hid (an audio work, a closed video or the maximized mixer) before its first frame,
        mpv would stay without media and the first play would be silent. So the panel stays shown until it loads."""
        has_pending_media = self._pending_video is not None or self._pending_silence is not None
        return has_pending_media and not self.video.is_ready_for_playback()

    def _load_pending_video(self) -> None:
        """Loads the video as soon as the widget has a render context; before that mpv cannot open the video
        output."""
        if not self.video.is_ready_for_playback():
            return
        if self._pending_silence is not None:
            duration, self._pending_silence = self._pending_silence, None
            self.controller.load_silence(duration)
        elif self._pending_video is not None:
            video, self._pending_video = self._pending_video, None
            self.controller.load(video)
        else:
            return
        QTimer.singleShot(0, self._reapply_work_layout)

    def _warn_about_optical_reading(self, paths: WorkPaths, kind: MediaKind) -> None:
        """A score read from an image whose repair dropped notes warns when it opens."""
        quality = read_quality(paths) if kind == MediaKind.SCORE else None
        if quality is not None and quality.warning():
            self.message_posted.emit(quality.warning())

    def _apply_pending_seek(self) -> None:
        if self._pending_seek is not None:
            self.controller.seek(self._pending_seek)
            self._pending_seek = None

    def _resolve_audio_only(self, paths: WorkPaths, kind: MediaKind) -> Path | None:
        """A work without video plays its audio.wav; a MIDI or a score without audio shows the notes and says why it
        is silent."""
        if paths.audio_file.is_file():
            return paths.audio_file
        duration = float(self.work_document.get("duration") or 0.0)
        if kind in (MediaKind.MIDI, MediaKind.SCORE) and duration > 0 and self._is_live_piano_expected():
            # Without a WAV the live piano plays the notes; mpv plays silence to drive the clock.
            self._pending_silence = duration
            return None
        if kind in (MediaKind.MIDI, MediaKind.SCORE):
            self._explain_missing_audio()
        else:
            self._post_missing_media_notice(
                self.tr("The audio of this work is missing. Redo the Import step to get it again."))
        return None

    def _resolve_video(self, paths: WorkPaths, document: dict) -> Path | None:
        if self.work_kind != MediaKind.VIDEO:
            return self._resolve_audio_only(paths, self.work_kind)
        video = playback_video(paths, document)
        proxy = document.get("proxy", "")
        if video is None:
            self._post_missing_media_notice(
                self.tr("The video of this work is missing. Redo the Import step to get it again."))
            logger.error("No proxy nor original for %s (proxy %r)", paths.root, proxy)
        elif video != declared_proxy(document):
            self.message_posted.emit(self.tr("The editing proxy is missing: playing the original "
                                             "(frame steps will not be instant)."))
            logger.warning("No proxy %s, playing the original %s", proxy, video)
        return video

    def _post_missing_media_notice(self, text: str) -> None:
        """Says the media of the work is gone and offers to redo the Import step, as the Redo button of the Jobs panel
        does."""
        self.notice_posted.emit(text, "error", [(self.tr("Redo Import"), self._redo_import)])

    def _redo_import(self) -> None:
        if self.paths is not None:
            self.task_requested.emit(self.runner.stage_task(self.paths.root, FETCH_STAGE, self.work_title()))

    def _explain_missing_audio(self) -> None:
        self.message_posted.emit(self.tr("This work has no rendered audio: the notes are shown but there is no "
                                         "sound. Import the file again to try to make it."))

    def _is_live_piano_expected(self) -> bool:
        return self.live_piano.is_ready() or self.live_piano.is_loading()

    # Playback.

    def _repaint_visuals(self) -> None:
        self.timeline.refresh_playhead()
        if self.multitrack.view.isVisible():
            self.multitrack.view.canvas.update()
        if self.stage.is_part_shown("roll"):
            (self.falling if self.stage.roll_mode == "falling" else self.roll).update()
        if self.stage.is_viewer_shown(STAFF_VIEWER):
            self.score_view.update_playhead()
        for viewer, notation in self.stage.notations.items():
            if self.stage.is_notation_shown(viewer):
                notation.update_playhead()
        if self.stage.is_viewer_shown(ROLL_VIEWER):
            self.generic_roll.update()
        if self.stage.is_viewer_shown(TABLATURE_VIEWER):
            self.tablature.update()
        self.strings.repaint(self.stage.is_viewer_shown)
        self.fingering.repaint(self.stage.is_viewer_shown)
        self.song_viewers.repaint(self.stage.is_viewer_shown)
        if self.stage.is_part_shown("keyboard"):
            self.keyboard.update()
        if self.stage.overlay_keyboard.isVisible():
            self.stage.overlay_keyboard.update()
        if self.stage.floating_keyboard.isVisible():
            self.stage.floating_keyboard.keyboard.update()

    def _tick(self) -> None:
        self._repaint_visuals()
        self.transport.update_time()

    def _on_position_changed(self, _position: float) -> None:
        if not self.controller.clock.is_playing:
            self.transport.update_time()
            self._repaint_visuals()

    def _on_pause_changed(self, is_paused: bool) -> None:
        """At 60 frames per second only while it plays; paused, it repaints when the position changes."""
        self.transport.set_playing(not is_paused)
        if is_paused:
            self.frame_timer.stop()
            self._show_overlay()
        else:
            self.frame_timer.start()
            self._on_overlay_activity()
        self._repaint_visuals()

    def _on_loop_changed(self, start: float | None, end: float | None) -> None:
        loop_range = (start, end) if start is not None and end is not None else None
        self.roll.set_loop_range(loop_range)
        self.generic_roll.set_loop_range(loop_range)
        self._loop_range = loop_range
        self.multitrack.set_loop(loop_range)
        self._update_score_marks()
        self.timeline.set_loop_range(loop_range, start)
        self.transport.set_loop(start, end)

    def _on_markers_changed(self) -> None:
        if self.markers is None:
            return
        self.timeline.set_markers(self.markers.data)
        marker_times = [marker.time for marker in self.markers.data.markers]
        self.roll.set_markers(marker_times)
        self.generic_roll.set_markers(marker_times)
        self._update_score_marks()
        self._update_measures()
        self._refresh_click_grid()

    def _update_score_marks(self) -> None:
        marker_times = [] if self.markers is None else [marker.time for marker in self.markers.data.markers]
        self.score_view.set_marks(marker_times, self._loop_range)
        for notation in self.stage.notations.values():
            notation.set_marks(marker_times, self._loop_range)

    def toggle_mute(self) -> None:
        is_muted = not self.controller.is_muted
        self.controller.set_muted(is_muted)
        self.transport.volume.set_muted(is_muted)

    # View: parts, notes mode, keyboard and full screen.

    def notes_targets(self) -> list[str]:
        """The viewers with pitches a Notes order reaches: the one with the focus or, without one, every one that is
        shown."""
        modes = self.stage.notes_modes
        focused = modes.viewer_of(QApplication.focusWidget(), self.stage.is_viewer_shown)
        if focused:
            return [focused]
        return [viewer for viewer in modes.widgets if self.stage.is_viewer_shown(viewer)]

    def set_notes_mode(self, mode: str) -> None:
        for viewer in self.notes_targets():
            self.stage.notes_modes.choose(viewer, mode)

    def is_notes_mode_on(self, mode: str) -> bool:
        targets = self.notes_targets()
        return bool(targets) and all(self.stage.notes_modes.mode(viewer) == mode for viewer in targets)

    def cycle_roll_mode(self) -> None:
        """V: takes the focused viewer to its next notes mode; without the focus on one with pitches, the piano
        roll."""
        focused = self.stage.notes_modes.viewer_of(QApplication.focusWidget(), self.stage.is_viewer_shown)
        if focused:
            self.stage.notes_modes.cycle(focused)
            return
        modes = ROLL_MODES
        self.set_roll_mode(modes[(modes.index(self.stage.roll_mode) + 1) % len(modes)])

    def toggle_part(self, part: str) -> None:
        """The video, or the keyboard or the notes of the piano viewer. Without the piano on the stage, it adds it
        with that part alone; the last shown part of the piano cannot be hidden (the viewer is closed from its own
        X)."""
        if part in PIANO_PARTS and PIANO_VIEWER in self.stage.shown_viewers() and self.stage.visible_parts[part] and (
                not any(self.stage.visible_parts[name] for name in PIANO_PARTS if name != part)):
            return
        if part == "video" and not self.has_video and self.paths is not None:
            self.message_posted.emit(self.tr("This work has no video"))
            return
        self._save_splitter_sizes()
        if part != "video":
            self._reveal_stage_of_multitrack()
        if part in PIANO_PARTS and PIANO_VIEWER not in self.stage.shown_viewers():
            self.stage.set_parts_visible({name: name == part for name in PIANO_PARTS})
            self.stage_slots.show_viewer(PIANO_VIEWER)
            return
        self.stage.set_parts_visible({part: not self.stage.visible_parts[part]})
        if part == "video" and self.paths is not None:
            self._apply_work_layout()
        self.stage.apply_sizes(self.settings.splitter_sizes(self.stage.roll_mode))
        self._repaint_visuals()
        self._save_view_settings()
        self.state_changed.emit()

    def close_part(self, part: str) -> None:
        """The close button of a panel: like its header button, but it only hides."""
        if self.stage.visible_parts[part]:
            self.toggle_part(part)

    def _apply_read_as_instrument(self, viewer: str, instrument_id: str) -> None:
        """"View as": the viewer that reads the track reads it with that instrument's sheet (string and fingering
        viewers; the others have no instrument option)."""
        if viewer in STRING_VIEWERS:
            self.strings.change(viewer, replace(self.strings.settings_of(viewer), instrument=instrument_id, tuning=""))
        elif viewer in FINGERING_VIEWERS:
            self.fingering.set_option(viewer, OPTION_INSTRUMENT, instrument_id)

    def _on_slots_changed(self) -> None:
        """What viewer or part shows on the stage changed: heights, notes of each viewer and view.json."""
        self.stage.apply_sizes(self.settings.splitter_sizes(self.stage.roll_mode))
        self.stage.apply_split_sizes(self.view_settings.split_sizes)
        self._reveal_stage_of_multitrack()
        self._sync_open_part()
        missing_packs = self.stage_slots.missing_sound_packs()
        if missing_packs:
            self.sound_packs_needed.emit(missing_packs)
        self._rebuild_layers()
        self._repaint_visuals()
        self._save_view_settings()
        self.state_changed.emit()

    def _on_my_part_maybe_changed(self) -> None:
        """Play along changed track: the viewers that show "my part" move to the new one."""
        track = self.stage_slots.my_track()
        if track == self._my_track:
            return
        self._my_track = track
        self.stage_slots.refresh_bars()
        self._rebuild_layers()

    def set_roll_mode(self, mode: str, is_saved: bool = True) -> None:
        if mode != self.stage.roll_mode:
            self._save_splitter_sizes()
        self.stage.set_roll_mode(mode)
        self.stage.apply_sizes(self.settings.splitter_sizes(mode))
        self._repaint_visuals()
        if is_saved:
            self._save_view_settings()
        self.state_changed.emit()

    def set_keyboard_mode(self, mode: str, is_saved: bool = True) -> None:
        self.view_settings.keyboard_mode = mode
        self.stage.set_keyboard_mode(mode)
        if is_saved:
            self._save_view_settings()

    def cycle_keyboard_mode(self) -> None:
        following = KEYBOARD_MODES[(KEYBOARD_MODES.index(self.view_settings.keyboard_mode) + 1) % len(KEYBOARD_MODES)]
        self.set_keyboard_mode(following)
        labels = {"full": self.tr("Keyboard: full width"),
                  "manual": self.tr("Keyboard: manual alignment")}
        self.message_posted.emit(labels[following])

    def _on_lookahead_changed(self, seconds: float) -> None:
        self.stage.roll_controls.set_lookahead(seconds)
        self.view_settings.lookahead_seconds = clamp_lookahead(seconds)
        self._save_view_settings()
