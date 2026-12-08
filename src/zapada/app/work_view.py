"""Vista de obra: escenario (video y hasta 2 visores), transporte y barra lateral plegable con los paneles."""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from functools import partial
from pathlib import Path

import numpy as np
from PySide6.QtCore import QEasingCurve, QObject, QPoint, QPropertyAnimation, QRect, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication, QGraphicsOpacityEffect, QHBoxLayout, QInputDialog, QMenu, QMessageBox, QSplitter, QVBoxLayout, QWidget,
)

from zapada import library, pipeline
from zapada.app import theme
from zapada.app.error_messages import error_text, exception_text
from zapada.app.export_dialog import ExportContext, ExportDialog, video_job_label
from zapada.errors import CodedError, ErrorInfo
from zapada.app.hand_editing import HandEditor
from zapada.app.import_quality import read_quality
from zapada.app.jobs import JobQueue, JobStatus
from zapada.app.keyboard import HAND_LEFT, HAND_RIGHT, HandNoteIndex
from zapada.app.clock import PlaybackClock
from zapada.app.live_piano import LivePiano
from zapada.app.markers_store import MarkersDocument
from zapada.app.midi_render import MidiRenderer
from zapada.app.part_render import PartRenderer
from zapada.app.mix_view import MixPlayer, MixSection
from zapada.app.mixer_dock import DEFAULT_MIXER_HEIGHT
from zapada.app.multitrack_section import MultitrackSection
from zapada.app.wait_panel import WaitPanel
from zapada.app.wait_session import MidiService, WaitSession
from zapada.app.panels import AudioPanel, LoopsPanel, MarkersPanel, PracticePanel, WorkActionsPanel
from zapada.app.piano_roll import RollLayer
from zapada.app.pipeline_runner import PipelineRunner
from zapada.app.pipeline_view import ask_score_file
from zapada.app.reset_default import enable_reset_on_right_click
from zapada.app.player import (
    DEFAULT_SPEED_PERCENT, DEFAULT_TRANSPOSE_SEMITONES, ListeningMode, MpvVideoWidget, PlayerController, listening_label,
)
from zapada.app.settings import FULLSCREEN_KEYBOARD_CHOICES, FULLSCREEN_KEYBOARD_LABELS, AppSettings, settings_label
from zapada.app.shortcuts import SHORTCUTS_BY_ID, translated
from zapada.app.live_text import Text, bind_text, translate
from zapada.app.notes_statistics import compute_statistics
from zapada.app.sidebar import Sidebar
from zapada.app.song_viewers import SongViewers
from zapada.app.sounding_notes import TRANSCRIBED_SOURCES
from zapada.app.spectrogram import SpectrogramTiles
from zapada.app.stage import KEYBOARD_MODES, PIANO_PARTS, STAGE_PARTS, Stage
from zapada.app.stage_slots import StageSlots
from zapada.app.note_choice_options import NoteChoiceController
from zapada.app.note_index import build_note_arrays
from zapada.app.fingering_lines import FINGERING_VIEWERS
from zapada.app.tablature import TabNotes, build_tab_notes
from zapada.app.score_actions import ScoreActions, ScoreFormat
from zapada.app.track_visuals import source_color
from zapada.app.transport import TransportBar, format_precise_time
from zapada.app.undo_order import UndoOrder
from zapada.app.string_viewer import FAILED_STATUS, LOADING_STATUS, NO_NOTES_STATUS
from zapada.app.view_state import (
    DEFAULT_PARTS_VISIBLE, NOTES_OWN, ROLL_MODES, STRING_VIEWERS, VIEW_FILE_NAME, VOICE_MODES, ViewSettings, ViewStateError,
    clamp_lookahead, merge_viewer_options, read_view_file, write_view_file,
)
from zapada.app.viewer_catalog import (
    DRUM_VIEWER, KARAOKE_VIEWER, PIANO_VIEWER, ROLL_VIEWER, STAFF_VIEWER, TABLATURE_VIEWER, VOICE_VIEWER,
    find_instrument, is_main_part, tablature_instrument,
)
from zapada.app.viewer_menus import part_color, part_name
from zapada.app.live_text import on_language_change
from zapada.app.work_loader import WorkSources, assign_hands, load_work_sources
from zapada.app.workers import LatestTask
from zapada.lyrics.document import read_fixed_language, read_lyrics_language
from zapada.media import MediaKind
from zapada.parts import MIX_PART, Part, section_line_parts
from zapada.mix_state import MixPreset
from zapada.score_report import MAX_TEMPO_BPM, MIN_TEMPO_BPM, read_report, tempo_bpm
from zapada.hand_overrides import HandOverrideSet
from zapada.harmony import Key, find_key
from zapada.score_reliability import REASON_TRANSCRIBED_AUDIO, find_unreliable_reason
from zapada.live_piano import PianoEvents, build_piano_events
from zapada.video_export import background_video_path, build_arguments as export_arguments
from zapada.pipeline import EXPORT_VIDEO_STAGE, read_work_document
from zapada.work import WorkPaths, load_work

logger = logging.getLogger(__name__)
# El alto máximo de un widget en Qt (QWIDGETSIZE_MAX, que PySide6 no exporta).
NOTES_MODE_ACTIONS = {"own": NOTES_OWN, "scroll": ROLL_MODES[0], "falling": ROLL_MODES[1]}
QWIDGET_MAX_SIZE = (1 << 24) - 1
MIN_WORK_AREA_HEIGHT = 160

REFRESH_INTERVAL_MS = 16
POLL_INTERVAL_MS = 2000
# La proporción del divisor de los 2 visores se guarda en view.json al soltarlo, no en cada paso del arrastre.
SPLIT_SAVE_DELAY_MS = 400
# Las historias que comparten Ctrl+Z: las manos de las notas y el mezclador.
HANDS_HISTORY = "hands"
MIX_HISTORY = "mix"
SIDEBAR_PAGES = (
    ("tracks", "ph.faders", "show_tracks"),
    ("markers", "ph.bookmarks", "show_markers"),
    ("loops", "ph.repeat", "show_loops"),
    ("practice", "ph.barbell", "show_practice"),
    ("audio", "ph.headphones", "show_audio"),
    ("work", "ph.sliders-horizontal", "show_work"),
)


@dataclass(frozen=True)
class LoadedSource:
    """Fuente de notas lista para dibujar, con la fecha del archivo del que salió."""

    modified_ns: int
    index: HandNoteIndex
    pedal: list[dict]
    measure_times: np.ndarray
    measure_numbers: np.ndarray
    overrides: HandOverrideSet | None = None


class WorkView(QWidget):
    library_requested = Signal()
    task_requested = Signal(object)
    message_posted = Signal(str)
    work_converted = Signal(object)
    title_changed = Signal(str)
    fullscreen_requested = Signal(bool)
    state_changed = Signal()
    hands_changed = Signal()
    stages_changed = Signal()

    def __init__(self, queue: JobQueue, settings: AppSettings | None = None, runner: PipelineRunner | None = None,
                 parent: QWidget | None = None,
                 live_piano_factory: Callable[[PlaybackClock, QObject], LivePiano] = LivePiano,
                 mix_player_factory: Callable[[QObject], MixPlayer] | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self.settings = settings or AppSettings()
        self.runner = runner or PipelineRunner(queue, self.settings)
        self.paths: WorkPaths | None = None
        self.work_document: dict = {}
        self.is_quick = False
        self.markers: MarkersDocument | None = None
        self.available_sources: tuple[str, ...] = ()
        self.view_settings = ViewSettings(lookahead_seconds=self.settings.default_lookahead)
        self._note_cache: dict[str, LoadedSource] = {}
        self._failed_sources: dict[str, int] = {}
        self._is_sources_load_failed = False
        self.sources_task = LatestTask("leer las fuentes de notas", self)
        self.sources_task.finished.connect(self._on_sources_loaded)
        self.sources_task.failed.connect(self._on_sources_failed)
        self._signature: tuple = ()
        self._pending_mode: ListeningMode | None = None
        self._rendered_source: str | None = None
        self._pending_video: Path | None = None
        self._pending_seek: float | None = None
        self._pending_silence: float | None = None
        self._live_events: tuple[LoadedSource, PianoEvents] | None = None
        self.is_fullscreen = False

        self.video = MpvVideoWidget()
        self.controller = PlayerController(self.video.player, self)
        # El piano en vivo empieza a cargar al mostrarse la ventana (main_window.run); mientras, suena el WAV.
        self.live_piano = live_piano_factory(self.controller.clock, self)
        self.controller.attach_live_piano(self.live_piano)
        self.controller.attach_job_queue(queue)
        self.renderer = MidiRenderer(self)
        self.part_renderer = PartRenderer(self)
        clock = self.controller.clock
        self.stage = Stage(self.video, clock)
        self.roll = self.stage.roll
        self.falling = self.stage.falling
        self.score_view = self.stage.score_view
        self.generic_roll = self.stage.generic_roll
        self.tablature = self.stage.tablature
        self.strings = self.stage.strings
        self.fingering = self.stage.fingering
        # Instrumento con el que la tablatura lee la parte; vacío, el de la parte (o la guitarra si no es de cuerdas).
        self.tablature_instrument_id = ""
        self.export_dialog: ExportDialog | None = None
        self._tab_key: tuple | None = None
        self._tab_shift = 0
        self._first_index: HandNoteIndex | None = None
        self._my_track = ""
        self._saved_source_choice: tuple[str, str] | None = None
        self._loop_range: tuple[float, float] | None = None
        self.keyboard = self.stage.keyboard
        toolbar = self.stage.roll_toolbar
        self.source_combo = toolbar.source_combo
        self.compare_check = toolbar.compare_check
        self.compare_combo = toolbar.compare_combo
        self.notes_check = toolbar.notes_check
        self.spectrogram_check = toolbar.spectrogram_check
        self.spectrogram_slider = toolbar.spectrogram_slider
        self.statistics_bar = self.stage.statistics_bar
        self.transport = TransportBar(clock)
        self.timeline = self.transport.timeline
        self.markers_panel = MarkersPanel()
        self.loops_panel = LoopsPanel()
        self._score_unreliable_reason: str | None = None
        self.midi = MidiService(parent=self)
        self.midi.configure(self.settings.midi_input, self.settings.midi_output)
        self.wait_session = WaitSession(self.controller, self.midi, parent=self)
        self.practice_panel = PracticePanel(self.controller)
        self.wait_panel = WaitPanel(self.wait_session)
        self.wait_session.feedback_changed.connect(self._on_feedback_changed)
        self.wait_session.state_changed.connect(self._update_staff_live_input)
        self.score_view.attach_midi(self.midi)
        self.practice_panel.add_section(self.wait_panel)
        self.audio_panel = AudioPanel()
        self.actions_panel = WorkActionsPanel()
        # El reproductor de la mezcla es el de la obra; las pruebas de la interfaz pasan un doble por mix_player_factory.
        self.mix = MixSection(self.controller if mix_player_factory is None else mix_player_factory(self), self)
        self.stage_slots = StageSlots(self.stage, queue, self._play_along_track, self.work_title, self)
        self.note_choices = NoteChoiceController(
            self.stage.note_choice_options, self.stage_slots.part_of, self.stage.shown_viewers, queue,
            self.stage_slots.transcribe, self)
        self.song_viewers = SongViewers(self.stage, self.settings, self)
        self.multitrack = MultitrackSection(self.controller, self.mix, self.stage_slots, queue, self)
        # La parte abierta desde la multipista (vacío: todas las partes en sus carriles).
        self.open_part_track = ""
        self.has_video = False
        self.split_save_timer = QTimer(self)
        self.split_save_timer.setSingleShot(True)
        self.split_save_timer.setInterval(SPLIT_SAVE_DELAY_MS)
        self.split_save_timer.timeout.connect(self._save_view_settings)
        self.sidebar = Sidebar()
        self._is_sidebar_adjusting = False
        self._build_layout()
        self._build_hand_editing()
        self._connect_signals()
        self.stage.set_floating_geometry(self.settings.floating_keyboard_geometry)
        self.transport.set_keyboard_placement(self.settings.fullscreen_keyboard)

        self.frame_timer = QTimer(self)
        self.frame_timer.setInterval(REFRESH_INTERVAL_MS)
        self.frame_timer.timeout.connect(self._tick)
        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(POLL_INTERVAL_MS)
        self.poll_timer.timeout.connect(self._poll_files)
        self.overlay_timer = QTimer(self)
        self.overlay_timer.setSingleShot(True)
        self.overlay_timer.setInterval(theme.OVERLAY_HIDE_DELAY_MS)
        self.overlay_timer.timeout.connect(self._hide_overlay)
        self.overlay_effect = QGraphicsOpacityEffect(self.transport)
        self.overlay_effect.setOpacity(1.0)
        self.overlay_animation = QPropertyAnimation(self.overlay_effect, b"opacity", self)
        self.overlay_animation.setDuration(theme.DURATION_BASE)
        self.overlay_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.overlay_animation.finished.connect(self._on_overlay_faded)
        self.stage.set_roll_mode(self.view_settings.roll_mode)
        self.stage.apply_sizes(self.settings.splitter_sizes(self.stage.roll_mode))
        on_language_change(self, self._update_notices)

    def _play_along_track(self) -> str | None:
        """La pista de Yo toco (la parte del usuario en el escenario); None sin mezclador o sin pista elegida."""
        return self.mix.player.mix_state().your_part.track if self.mix.is_available() else None

    def _build_layout(self) -> None:
        panels = {"tracks": (self.mix.panel, lambda: translate("WorkView", "Tracks")),
                  "markers": (self.markers_panel, lambda: translate("WorkView", "Markers")),
                  "loops": (self.loops_panel, lambda: translate("WorkView", "Loops")),
                  "practice": (self.practice_panel, lambda: translate("WorkView", "Practice")),
                  "audio": (self.audio_panel, lambda: translate("WorkView", "Audio")),
                  "work": (self.actions_panel, lambda: translate("WorkView", "Work"))}
        for key, icon_name, action_id in SIDEBAR_PAGES:
            page, title = panels[key]
            self.sidebar.add_page(key, icon_name, title, page,
                                  lambda action_id=action_id: translated(SHORTCUTS_BY_ID[action_id].label))
        self.sidebar.show_page(self.settings.sidebar_page if self.settings.sidebar_page in self.sidebar.pages()
                               else "tracks")
        self.sidebar.set_collapsed(self.settings.sidebar_collapsed, is_animated=False)
        self.sidebar.set_page_available("tracks", self.mix.is_available())
        self.center = QWidget()
        self.center.setObjectName("Center")
        self.center_layout = QVBoxLayout(self.center)
        self.center_layout.setContentsMargins(0, 0, 0, 0)
        self.center_layout.setSpacing(0)
        self.work_area = QWidget()
        self.work_layout = QVBoxLayout(self.work_area)
        self.work_layout.setContentsMargins(0, 0, 0, 0)
        self.work_layout.setSpacing(0)
        self.work_layout.addWidget(self.multitrack.view, 1)
        self.work_layout.addWidget(self.stage, 1)
        # Debajo de la multipista (o del escenario con una parte abierta) y arriba del transporte va el mezclador.
        self.center_splitter = QSplitter(Qt.Orientation.Vertical)
        self.center_splitter.setChildrenCollapsible(False)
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
        controller = self.controller
        transport = self.transport
        transport.play_toggled.connect(controller.toggle_pause)
        transport.seek_relative_requested.connect(controller.seek_relative)
        transport.frame_step_requested.connect(controller.step_frame)
        transport.speed_requested.connect(controller.set_speed_percent)
        transport.transpose_step_requested.connect(
            lambda step: controller.set_transpose(controller.transpose_semitones + step)
        )
        transport.transpose_reset_requested.connect(lambda: controller.set_transpose(DEFAULT_TRANSPOSE_SEMITONES))
        transport.coupling_requested.connect(controller.set_coupled)
        transport.loop_start_requested.connect(controller.mark_loop_start)
        transport.loop_end_requested.connect(controller.mark_loop_end)
        transport.loop_clear_requested.connect(controller.clear_loop)
        transport.listening_requested.connect(self.request_listening_mode)
        transport.volume.volume_changed.connect(controller.set_volume)
        dock = self.multitrack.dock
        dock.set_master_volume(transport.volume.slider.value())
        transport.volume.slider.valueChanged.connect(dock.set_master_volume)
        dock.master_volume_changed.connect(transport.volume.slider.setValue)
        dock.maximize_toggled.connect(self.set_mixer_maximized)
        dock.close_requested.connect(lambda: self.set_mixer_open(False))
        self.center_splitter.splitterMoved.connect(self._on_center_splitter_moved)
        self.multitrack.view.mixer_toggled.connect(self.set_mixer_open)
        transport.volume.mute_toggled.connect(controller.set_muted)
        self.video.clicked.connect(controller.toggle_pause)
        self.video.double_clicked.connect(lambda: self.fullscreen_requested.emit(not self.is_fullscreen))
        self.stage.video_frame.fullscreen_toggled.connect(lambda: self.fullscreen_requested.emit(not self.is_fullscreen))
        transport.keyboard_placement_requested.connect(lambda code: self.set_keyboard_placement(code, is_announced=True))
        self.stage.floating_keyboard.close_requested.connect(
            lambda: self.set_keyboard_placement("hidden", is_announced=True))
        self.stage.close_requested.connect(self.close_part)
        self.stage.restore_requested.connect(self.show_part)
        self.stage_slots.part_toggle_requested.connect(self.toggle_part)
        self.stage.floating_geometry_changed.connect(self._on_floating_geometry_changed)
        self.video.render_ready.connect(self._load_pending_video)
        self.stage.video_frame.mouse_moved.connect(self._on_overlay_activity)
        controller.pause_changed.connect(self._on_pause_changed)
        controller.position_changed.connect(self._on_position_changed)
        controller.speed_changed.connect(transport.set_speed)
        controller.coupling_changed.connect(transport.set_coupled)
        controller.transpose_changed.connect(transport.set_transpose)
        controller.transpose_changed.connect(self._on_transpose_changed)
        controller.duration_changed.connect(lambda _duration: self.timeline.update())
        controller.loop_changed.connect(self._on_loop_changed)
        controller.error_occurred.connect(self.message_posted)
        controller.file_loaded.connect(self._apply_pending_seek)
        self.roll.seek_requested.connect(controller.seek)
        self.falling.seek_requested.connect(controller.seek)
        self.score_view.seek_requested.connect(controller.seek)
        self.score_view.generate_requested.connect(self._generate_score_for_view)
        self.score_view.layout_chosen.connect(self._on_score_layout_chosen)
        self.score_view.key_changed.connect(self._on_staff_key_changed)
        self.timeline.seek_requested.connect(controller.seek)
        self.markers_panel.jump_requested.connect(controller.seek)
        self.markers_panel.add_requested.connect(self.add_marker_here)
        self.loops_panel.play_requested.connect(controller.play_loop)
        self.loops_panel.save_requested.connect(self.save_current_loop)
        self.audio_panel.balance_changed.connect(controller.set_mix_balance)
        self.renderer.rendered.connect(self._on_rendered)
        self.live_piano.ready.connect(self._on_live_piano_ready)
        self.live_piano.failed.connect(self._on_live_piano_failed)
        self.renderer.failed.connect(self._on_render_failed)
        self.part_renderer.rendered.connect(self._on_parts_rendered)
        self.part_renderer.progress.connect(self._on_parts_render_progress)
        self.part_renderer.failed.connect(self._on_parts_render_failed)
        controller.mix_state_changed.connect(lambda _state: self._render_line_fallback())
        self.source_combo.activated.connect(lambda _index: self._on_source_choice_changed())
        self.compare_combo.activated.connect(lambda _index: self._on_source_choice_changed())
        self.compare_check.toggled.connect(self._on_compare_toggled)
        self.notes_check.toggled.connect(self._on_notes_toggled)
        self.stage.roll_toolbar.statistics_toggled.connect(self._on_statistics_toggled)
        self.spectrogram_check.toggled.connect(self._on_spectrogram_toggled)
        self.spectrogram_slider.valueChanged.connect(self._on_spectrogram_opacity_changed)
        toolbar = self.stage.roll_toolbar
        toolbar.view_mode.selected.connect(self.set_roll_mode)
        toolbar.lookahead_requested.connect(self.falling.set_lookahead)
        toolbar.zoom_in_button.clicked.connect(lambda: self.roll.zoom(1))
        toolbar.zoom_out_button.clicked.connect(lambda: self.roll.zoom(-1))
        self.falling.lookahead_changed.connect(self._on_lookahead_changed)
        strip = self.stage.keyboard_strip
        strip.mode_requested.connect(self.set_keyboard_mode)
        strip.align_toggled.connect(self.set_alignment_editing)
        strip.reset_requested.connect(self.reset_alignment)
        self.keyboard.alignment_changed.connect(self.stage.set_manual_alignment)
        self.keyboard.alignment_committed.connect(self._on_alignment_committed)
        self.keyboard.alignment_reset.connect(self.reset_alignment)
        self.stage.splitter.splitterMoved.connect(lambda _position, _index: self._save_splitter_sizes())
        self.stage.piano_splitter.splitterMoved.connect(lambda _position, _index: self._save_splitter_sizes())
        slots = self.stage_slots
        slots.slots_changed.connect(self._on_slots_changed)
        slots.split_moved.connect(self.split_save_timer.start)
        slots.stage_task_requested.connect(self.run_step)
        slots.message_posted.connect(self.message_posted)
        self.generic_roll.seek_requested.connect(controller.seek)
        self.tablature.seek_requested.connect(controller.seek)
        for family in (self.strings, self.fingering, self.song_viewers, self.stage.notes_modes):
            family.options_changed.connect(self._on_viewer_options_changed)
        for canvas in (*self.strings.canvases.values(), *self.fingering.canvases.values(), self.stage.drums,
                       self.stage.voice):
            canvas.seek_requested.connect(controller.seek)
        self.song_viewers.staff_offset_changed.connect(self._apply_staff_transpose)
        self.song_viewers.message_posted.connect(self.message_posted)
        self.stage.roll_options.zoom_in_button.clicked.connect(lambda: self.generic_roll.zoom(1))
        self.stage.roll_options.zoom_out_button.clicked.connect(lambda: self.generic_roll.zoom(-1))
        tablature_zoom = self.stage.tablature_options.zoom
        tablature_zoom.zoom_in_button.clicked.connect(lambda: self.tablature.zoom(1))
        tablature_zoom.zoom_out_button.clicked.connect(lambda: self.tablature.zoom(-1))
        self.stage.tablature_options.instrument_chosen.connect(self.set_tablature_instrument)
        enable_reset_on_right_click(self.stage.tablature_options.instrument_combo,
                                    lambda: self.set_tablature_instrument(""),
                                    lambda: self.tr("the instrument of the part"))
        self.sidebar.collapsed_changed.connect(self._on_sidebar_collapsed)
        self.sidebar.page_changed.connect(self._on_sidebar_page)
        self.actions_panel.run_step_requested.connect(self.run_step)
        self.actions_panel.run_pipeline_requested.connect(self.run_pipeline)
        self.actions_panel.import_score_requested.connect(self.import_score)
        self.actions_panel.tempo_requested.connect(self.change_tempo)
        self.actions_panel.separate_requested.connect(self.separate_instruments)
        self.actions_panel.lyrics_language.language_chosen.connect(self.set_lyrics_language)
        self.score_actions = ScoreActions(self.runner, self.settings, self)
        self.score_actions.task_requested.connect(self.task_requested)
        self.score_actions.message_posted.connect(lambda text, _kind: self.message_posted.emit(text))
        toolbar_score = self.stage.roll_toolbar
        toolbar_score.score_view_requested.connect(self.view_score)
        toolbar_score.score_export_requested.connect(self.export_score)
        self.actions_panel.convert_requested.connect(self.convert_to_project)
        self.actions_panel.export_video_requested.connect(self.open_export_dialog)
        self.queue.job_finished.connect(self._on_job_finished)
        self.stage_slots.bars_refreshed.connect(self.note_choices.refresh)
        self.note_choices.message_posted.connect(self.message_posted)
        self.note_choices.preview_requested.connect(self._preview_track_notes)
        self.note_choices.notes_applied.connect(self._refresh_after_new_notes)
        self.note_choices.bar_refresh_requested.connect(self._refresh_viewer_bar)
        self.note_choices.engine_transcription_requested.connect(self._transcribe_with_engine)
        self.queue.job_added.connect(self._refresh_missing_steps)
        self.queue.job_added.connect(self._refresh_transcriptions)
        self.queue.job_changed.connect(self._refresh_transcriptions)
        self.mix.availability_changed.connect(self._on_tracks_availability_changed)
        self.mix.page_requested.connect(self.sidebar.show_page)
        self.mix.notes_requested.connect(self.show_track_notes)
        self.mix.transcribe_requested.connect(self.stage_slots.transcribe)
        self.mix.score_requested.connect(lambda: self.show_part("score"))
        self.mix.message_posted.connect(self.message_posted)
        self.mix.state_changed.connect(self.state_changed)
        self.mix.state_changed.connect(self._on_my_part_maybe_changed)
        self.mix.curation_changed.connect(self._on_curation_changed)
        self.multitrack.open_requested.connect(self.open_part)
        self.stage.all_parts_requested.connect(self.show_all_parts)
        self.multitrack.view.follow_chip.toggled.connect(lambda _checked: self.state_changed.emit())
        self.multitrack.transcribe_requested.connect(self.stage_slots.transcribe)

    def callbacks(self) -> dict:
        """Acciones de la vista de obra por identificador (ver shortcuts.SHORTCUTS)."""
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
            "go_start": lambda: controller.seek(0.0),
            "go_end": lambda: controller.seek(max(0.0, controller.clock.duration - 0.1)),
            "toggle_mute": self.toggle_mute,
            "add_marker": self.add_marker_here,
            "add_marker_named": lambda: self.add_marker_here(ask_label=True),
            "add_downbeat": self.add_downbeat_here,
            "undo_downbeat": self.undo_downbeat,
            "clear_downbeats": self.markers_panel.clear_downbeats,
            "previous_marker": self.jump_previous_marker,
            "next_marker": self.jump_next_marker,
            "cycle_loop": controller.cycle_loop_point,
            "save_loop": self.save_current_loop,
            "clear_loop": controller.clear_loop,
            "toggle_practice": self.practice_panel.toggle,
            "toggle_wait_mode": self.wait_panel.toggle,
            "cycle_listening": self.cycle_listening_mode,
            "cycle_source": self.cycle_source,
            "toggle_compare": self.compare_check.toggle,
            "toggle_notes": self.notes_check.toggle,
            "toggle_spectrogram": self.spectrogram_check.toggle,
            "zoom_in": lambda: self.zoom(1),
            "zoom_out": lambda: self.zoom(-1),
            "reload_sources": lambda: self.reload_sources(force=True),
            "toggle_sidebar": self.sidebar.toggle,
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
            "keyboard_placement_hidden": lambda: self.set_keyboard_placement("hidden", is_announced=True),
            "keyboard_placement_overlay": lambda: self.set_keyboard_placement("overlay", is_announced=True),
            "keyboard_placement_floating": lambda: self.set_keyboard_placement("floating", is_announced=True),
            "keyboard_placement_below": lambda: self.set_keyboard_placement("below", is_announced=True),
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
            "toggle_button_rings": lambda: self.fingering.toggle_rings(self.stage.shown_viewers()),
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
        })
        return actions

    def zoom(self, direction: int) -> None:
        """+ y -: en la multipista (sin una parte abierta) acercan o alejan los carriles; si no, el rollo."""
        if self.multitrack.view.isVisible() and not self.is_part_open():
            self.multitrack.view.zoom(direction)
        else:
            self.roll.zoom(direction)

    def toggle_tracks_panel(self) -> None:
        """Atajo T: abre o cierra el panel Pistas; en una obra de una sola pista explica por qué no está."""
        if self.mix.is_available():
            self.sidebar.toggle_page("tracks")
        else:
            self.mix.explain_unavailable()

    def show_part(self, part: str) -> None:
        """Muestra una parte del escenario si estaba oculta: el video, el teclado o las notas del visor de piano, o
        el visor de pentagrama ("score")."""
        if part == "score":
            self.stage_slots.show_viewer(STAFF_VIEWER)
        elif not self.stage.is_part_shown(part):
            self.toggle_part(part)

    def show_track_notes(self, track: str) -> None:
        """El botón de notas de una pista: la parte arriba, en su visor nativo (el bajo en la tablatura). En la
        multipista, la pista que tiene carril se abre como parte (franja arriba y su visor abajo)."""
        if self.multitrack.is_multitrack() and self._is_part_track(track):
            self.open_part(track)
            is_shown = self.open_part_track == track
        else:
            is_shown = self.stage_slots.show_part_in_its_viewer(track)
        if is_shown:
            if self.stage.slots[0].viewer == PIANO_VIEWER and not self.stage.visible_parts["roll"]:
                self.toggle_part("roll")
            part = next(part for part in self.stage_slots.parts if part.track == track)
            self.message_posted.emit(self.tr("Notes of {track} on the stage").format(track=part_name(part)))

    def _build_hand_editing(self) -> None:
        """Selección de notas y corrección de manos: el editor es de esta vista y lo comparten el rollo, la cascada
        y la barra de selección."""
        self.hand_editor = HandEditor(self)
        self.roll.set_editor(self.hand_editor)
        self.falling.set_editor(self.hand_editor)
        bar = self.stage.selection_bar
        bar.left_requested.connect(lambda: self.move_selection_to_hand(HAND_LEFT))
        bar.right_requested.connect(lambda: self.move_selection_to_hand(HAND_RIGHT))
        bar.swap_requested.connect(self.swap_selection_hands)
        bar.clear_requested.connect(self.hand_editor.clear)
        self.hand_editor.selection_changed.connect(self._update_selection_bar)
        self.hand_editor.hands_changed.connect(self._on_hands_changed)
        self.hand_editor.save_failed.connect(lambda error: self.message_posted.emit(
            self.tr("Could not save the hand changes: {error}").format(error=error)))
        self.undo_order = UndoOrder({HANDS_HISTORY: self.hand_editor, MIX_HISTORY: self.mix})
        self.mix.edited.connect(self._note_mix_edit)
        self.hand_menu = QMenu(self)
        for text, handler in ((lambda: self.tr("Move to left hand"), lambda: self.move_selection_to_hand(HAND_LEFT)),
                              (lambda: self.tr("Move to right hand"), lambda: self.move_selection_to_hand(HAND_RIGHT)),
                              (lambda: self.tr("Swap hands"), self.swap_selection_hands)):
            action = self.hand_menu.addAction("")
            bind_text(action, text)
            action.triggered.connect(handler)
        for widget in (self.roll, self.falling):
            widget.context_menu_requested.connect(self.hand_menu.popup)

    def escape(self) -> None:
        """Esc limpia la selección de notas; sin selección, sale de pantalla completa."""
        if self.hand_editor.has_selection():
            self.hand_editor.clear()
        elif self.is_part_open() and not self.is_fullscreen:
            self.show_all_parts()
        else:
            self.fullscreen_requested.emit(False)

    def move_selection_to_hand(self, code: int) -> None:
        if self.hand_editor.move_selection(code):
            self.undo_order.note_edit(HANDS_HISTORY)

    def swap_selection_hands(self) -> None:
        if self.hand_editor.swap_selection():
            self.undo_order.note_edit(HANDS_HISTORY)

    def _note_mix_edit(self) -> None:
        self.undo_order.note_edit(MIX_HISTORY)

    def undo(self, history: str | None = None) -> None:
        """Ctrl+Z: deshace el último cambio de la sesión, de las manos o del mezclador (o el de la historia pedida desde
        la paleta)."""
        if self.undo_order.undo(history) is None:
            self.message_posted.emit(self.tr("Nothing to undo"))

    def redo(self, history: str | None = None) -> None:
        if self.undo_order.redo(history) is None:
            self.message_posted.emit(self.tr("Nothing to redo"))

    def hand_counts(self) -> tuple[int, int]:
        """Notas de la izquierda y de la derecha en la fuente que se puede corregir (0, 0 si no hay)."""
        index = self.hand_editor.index
        return index.hand_counts() if index is not None else (0, 0)

    def _update_selection_bar(self) -> None:
        editor = self.hand_editor
        left, right = editor.selected_hand_counts()
        self.stage.selection_bar.set_selection(editor.count(), left, right)

    def _on_transpose_changed(self, semitones: int) -> None:
        """Todo lo que se ve sigue al audio: rollo, cascada, teclados y rango de la barra de estadísticas."""
        self.roll.set_transpose(semitones)
        self.generic_roll.set_transpose(semitones)
        self._apply_staff_transpose()
        for widget in (*self.stage.visual_widgets(), self.stage.floating_keyboard.keyboard):
            widget.set_transpose(semitones)
        self._apply_tablature()
        self._apply_family_viewers()
        if not self.statistics_bar.shows_message():
            self.refresh_statistics()

    def _on_feedback_changed(self, pressed: dict, expected: dict) -> None:
        """Teclas tocadas (acierto o error) y las que esperan, en todos los teclados que encienden notas."""
        for widget in self.stage.note_keyboards():
            widget.set_feedback(pressed, expected)

    def _on_hands_changed(self) -> None:
        self.wait_session.rebuild()
        self._update_selection_bar()
        self.refresh_statistics()
        for widget in (*self.stage.visual_widgets(), self.stage.floating_keyboard.keyboard):
            widget.update()
        self.hands_changed.emit()

    def checked_states(self) -> dict[str, bool]:
        """El estado de las acciones que se marcan (encabezado y paleta), todas juntas: quien recorre todas las acciones
        lo pide una sola vez en vez de rearmarlo por cada una."""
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
            "toggle_button_rings": self.fingering.is_rings_on(self.stage.shown_viewers()),
            "button_system_c": self.fingering.accordion_choice("system") == "C",
            "button_system_b": self.fingering.accordion_choice("system") == "B",
            "button_rows_3": self.fingering.accordion_choice("rows") == "3",
            "button_rows_5": self.fingering.accordion_choice("rows") == "5",
            "toggle_sidebar": not self.sidebar.is_collapsed(),
            "toggle_fullscreen": self.is_fullscreen,
            "keyboard_placement_hidden": self.settings.fullscreen_keyboard == "hidden",
            "keyboard_placement_overlay": self.settings.fullscreen_keyboard == "overlay",
            "keyboard_placement_floating": self.settings.fullscreen_keyboard == "floating",
            "keyboard_placement_below": self.settings.fullscreen_keyboard == "below",
            "align_keyboard": self.keyboard.is_alignment_editing(),
            "toggle_compare": self.compare_check.isChecked(),
            "toggle_notes": self.notes_check.isChecked(),
            "toggle_spectrogram": self.spectrogram_check.isChecked(),
            **{f"notes_mode_{name}": self.is_notes_mode_on(mode) for name, mode in NOTES_MODE_ACTIONS.items()},
        }

    def checked_state(self, action_id: str, states: dict[str, bool] | None = None) -> bool | None:
        """Estado de una acción que se marca; None si la acción no se marca. `states` es el resultado ya calculado de
        `checked_states`."""
        states = self.checked_states() if states is None else states
        if action_id in states:
            return states[action_id]
        return self.mix.checked_state(action_id)

    def _is_piano_part_on_stage(self, part: str) -> bool:
        return PIANO_VIEWER in self.stage.shown_viewers() and self.stage.visible_parts[part]

    def open_work(self, root: Path) -> None:
        """Carga una obra: video (proxy), marcadores, fuentes de notas y la vista guardada."""
        if self.paths is not None:
            self.close_work()
        paths, document = load_work(root)
        self.paths, self.work_document = paths, document
        self.note_choices.open_work(paths.root)
        self.undo_order.clear()
        self.is_quick = library.is_quick_work(paths.root)
        self.title_changed.emit(str(document.get("title") or paths.root.name))
        self.stage.set_frame_size(self._frame_size())
        self.actions_panel.set_is_quick(self.is_quick)
        kind = self.runner.work_kind(paths.root)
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
        self.controller.set_coupled(self.settings.work_is_coupled(paths.root))
        self.controller.set_listening_mode(ListeningMode.ORIGINAL)
        self.transport.set_listening(ListeningMode.ORIGINAL)
        self.controller.clock.duration = float(document.get("duration") or 0.0)
        self._rendered_source = None
        self._pending_mode = None
        self._pending_silence = None
        self._live_events = None
        self.live_piano.set_events(None)
        position = self.settings.work_position(paths.root)
        self._pending_seek = position if position > 1.0 else None
        self._warn_about_optical_reading(paths, kind)
        video = self._resolve_video(paths, document)
        self._pending_video = video
        self._load_pending_video()
        if self.markers is not None:
            self.markers.deleteLater()
        self.markers = MarkersDocument(paths.markers_file, self)
        self.markers.changed.connect(self._on_markers_changed)
        self.markers.error_occurred.connect(self._on_markers_error)
        self.markers_panel.set_document(self.markers)
        self.loops_panel.set_document(self.markers)
        self._note_cache.clear()
        self._failed_sources.clear()
        self._is_sources_load_failed = False
        self._signature = ()
        self._saved_source_choice = None
        self.source_combo.clear()
        self._score_unreliable_reason = find_unreliable_reason(kind, paths.find_original())
        self._load_view_settings()
        self.reload_sources(force=True)
        self._on_markers_changed()
        self._refresh_score_sources()
        self.mix.open_work(paths, library.work_id_of(paths.root), *self._mix_work_parts())
        self.multitrack.open_work(paths)
        self.open_part_track = self.view_settings.open_part_track
        self._update_measures()
        self._apply_work_layout()
        self._refresh_transcriptions()
        self._my_track = self.stage_slots.my_track()
        self.stage_slots.refresh_bars()
        self._rebuild_layers()
        self.transport.update_time()
        self.poll_timer.start()

    def _mix_work_parts(self) -> tuple[frozenset[str], bool]:
        """Lo que el mezclador muestra de la obra: las partes con notas (el piano si tiene fuentes transcriptas y las
        pistas transcriptas) y si tiene partitura."""
        tracks = {part.track for part in self.stage_slots.parts if part.has_notes and part.track != MIX_PART}
        if TRANSCRIBED_SOURCES & set(self.available_sources):
            tracks.add("piano")
        return frozenset(tracks), self.score_view.sources is not None

    def _load_view_settings(self) -> None:
        """Lee view.json (modo del teclado, alineación, anticipación, vista de notas y partes visibles)."""
        defaults = ViewSettings(lookahead_seconds=self.settings.default_lookahead)
        path = self.paths.transcription_dir / VIEW_FILE_NAME
        try:
            view = read_view_file(path) if path.is_file() else defaults
        except ViewStateError as error:
            logger.error("No se pudo leer %s: %s", path, error)
            self.message_posted.emit(self.tr("Could not read the saved view: {error}").format(error=exception_text(error)))
            view = defaults
        self.view_settings = view
        self.stage.set_manual_alignment(view.manual_alignment)
        self.set_keyboard_mode(view.keyboard_mode, is_saved=False)
        self.stage.roll_toolbar.set_default_lookahead(self.settings.default_lookahead)
        # Sin señal: guardar en medio de la carga escribiría en view.json el escenario anterior (visores y modo).
        self.falling.blockSignals(True)
        self.falling.set_lookahead(view.lookahead_seconds)
        self.falling.blockSignals(False)
        self.stage.roll_toolbar.set_lookahead(self.falling.lookahead())
        for part in STAGE_PARTS:
            self.stage.visible_parts[part] = bool(view.panels.get(part, DEFAULT_PARTS_VISIBLE[part]))
        if not any(self.stage.visible_parts[part] for part in PIANO_PARTS):
            # Un view.json anterior con el teclado y las notas ocultos: el piano ya no está en sus visores.
            self.stage.visible_parts.update({part: True for part in PIANO_PARTS})
        self.tablature_instrument_id = view.tablature_instrument if find_instrument(view.tablature_instrument) else ""
        self._tab_key = None
        self.strings.set_options(view.viewer_options)
        self.fingering.set_options(view.viewer_options)
        self.stage_slots.open_work(self.paths.root, view.stage_slots)
        self.song_viewers.set_options(view.viewer_options)
        self.stage.notes_modes.set_options(view.viewer_options)
        self.notes_check.blockSignals(True)
        self.notes_check.setChecked(view.is_notes_visible)
        self.notes_check.blockSignals(False)
        self.roll.set_notes_visible(view.is_notes_visible)
        self.falling.set_notes_visible(view.is_notes_visible)
        statistics_action = self.stage.roll_toolbar.statistics_action
        statistics_action.blockSignals(True)
        statistics_action.setChecked(view.is_statistics_visible)
        statistics_action.blockSignals(False)
        self.statistics_bar.setVisible(view.is_statistics_visible)
        self.set_roll_mode(view.roll_mode, is_saved=False)
        self.stage.set_fullscreen(self.is_fullscreen, self.settings.fullscreen_keyboard)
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

    def _update_staff_live_input(self) -> None:
        """El pentagrama escucha el teclado MIDI solo si el modo de espera no lo está usando."""
        self.score_view.set_live_input_allowed(not self.wait_session.is_enabled)

    def _save_view_settings(self) -> None:
        if self.paths is None:
            return
        self.view_settings.panels = {part: self.stage.visible_parts[part] for part in STAGE_PARTS}
        self.view_settings.stage_slots = self.stage.slots
        self.view_settings.open_part_track = self.open_part_track
        self.view_settings.split_sizes = self.stage.split_sizes() or self.view_settings.split_sizes
        self.view_settings.tablature_instrument = self.tablature_instrument_id
        self.view_settings.viewer_options = merge_viewer_options(
            self.strings.options(), self.fingering.options(), self.song_viewers.options(),
            self.stage.notes_modes.options())
        self.view_settings.roll_mode = self.stage.roll_mode
        self.view_settings.is_notes_visible = self.notes_check.isChecked()
        self.view_settings.is_statistics_visible = self.stage.roll_toolbar.statistics_action.isChecked()
        self.view_settings.lookahead_seconds = self.falling.lookahead()
        try:
            write_view_file(self.paths.transcription_dir / VIEW_FILE_NAME, self.view_settings)
        except ViewStateError as error:
            logger.error("No se pudo guardar la vista de %s: %s", self.paths.root, error)
            self.message_posted.emit(self.tr("Could not save the view: {error}").format(error=exception_text(error)))

    def _frame_size(self) -> tuple[int, int] | None:
        width, height = self.work_document.get("width"), self.work_document.get("height")
        return (int(width), int(height)) if width and height else None

    def _is_awaiting_render_context(self) -> bool:
        """Hay un medio por cargar y el video todavía no tiene contexto de render. El widget QRhi solo lo crea al
        mostrarse: con la obra en la multipista el escenario se ocultaba antes de su primer cuadro, mpv se quedaba sin
        medio y el primer play sonaba mudo hasta abrir una parte. Por eso el escenario sigue a la vista hasta cargar."""
        has_pending_media = self._pending_video is not None or self._pending_silence is not None
        return has_pending_media and not self.video.is_ready_for_playback()

    def _load_pending_video(self) -> None:
        """Carga el video apenas el widget tiene contexto de render; antes mpv no puede abrir el vo."""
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

    def _reapply_work_layout(self) -> None:
        """Con el medio cargado, la multipista puede volver a ocultar el escenario (va fuera del dibujo del video)."""
        if self.paths is not None:
            self._apply_work_layout()

    def _warn_about_optical_reading(self, paths: WorkPaths, kind: MediaKind) -> None:
        """Una partitura leída de una imagen a la que la reparación le cortó notas avisa al abrirla."""
        quality = read_quality(paths) if kind == MediaKind.SCORE else None
        if quality is not None and quality.warning():
            self.message_posted.emit(quality.warning())

    def _apply_pending_seek(self) -> None:
        if self._pending_seek is not None:
            self.controller.seek(self._pending_seek)
            self._pending_seek = None

    def _resolve_audio_only(self, paths: WorkPaths, kind: MediaKind) -> Path | None:
        """Una obra sin video suena desde su audio.wav; un MIDI o una partitura sin audio muestran las notas y avisan
        por qué."""
        if paths.audio_file.is_file():
            return paths.audio_file
        duration = float(self.work_document.get("duration") or 0.0)
        if kind in (MediaKind.MIDI, MediaKind.SCORE) and duration > 0 and self._is_live_piano_expected():
            # Sin WAV, el piano en vivo toca las notas; mpv reproduce silencio para llevar el reloj.
            self._pending_silence = duration
            return None
        if kind in (MediaKind.MIDI, MediaKind.SCORE):
            self._explain_missing_audio()
        else:
            self.message_posted.emit(self.tr("The audio of this work was not found. Run zapada-studio fetch again."))
        return None

    def _resolve_video(self, paths: WorkPaths, document: dict) -> Path | None:
        kind = self.runner.work_kind(paths.root)
        if kind != MediaKind.VIDEO:
            return self._resolve_audio_only(paths, kind)
        proxy = Path(document.get("proxy", ""))
        if proxy.is_file():
            return proxy
        original = paths.root / document.get("original", "Video/original.mkv")
        if original.is_file():
            self.message_posted.emit(self.tr("The editing proxy is missing: playing the original "
                                             "(frame steps will not be instant)."))
            logger.warning("Sin proxy %s, se reproduce el original %s", proxy, original)
            return original
        self.message_posted.emit(self.tr("The video of this work was not found (proxy {proxy}). "
                                         "Run zapada-studio fetch again.").format(proxy=proxy))
        logger.error("No hay proxy ni original para %s", paths.root)
        return None

    def close_work(self) -> None:
        self.frame_timer.stop()
        self.poll_timer.stop()
        self.sources_task.cancel()
        if self.paths is not None and not self.controller.is_terminated:
            self.settings.set_work_state(self.paths.root, self.controller.current_time(),
                                         self.controller.independent_speed_percent, self.controller.is_coupled)
        self.controller.pause()
        self.part_renderer.cancel()
        self.mix.close_work()
        self.multitrack.close_work()
        self.note_choices.open_work(None)

    def _explain_missing_audio(self) -> None:
        self.message_posted.emit(self.tr("This work has no rendered audio: the notes are shown but there is no "
                                         "sound. Install fluidsynth and a General MIDI soundfont, then import "
                                         "the file again."))

    def _is_live_piano_expected(self) -> bool:
        return self.live_piano.is_ready() or self.live_piano.is_loading()

    def shutdown(self) -> None:
        """Idempotente: closeEvent puede llegar más de una vez y mpv ya no responde tras terminarlo."""
        if self.controller.is_terminated:
            return
        self.wait_session.set_enabled(False)
        self.close_work()
        self.video.release_render_context()
        self.controller.shutdown()

    def _repaint_visuals(self) -> None:
        self.timeline.refresh_playhead()
        if self.multitrack.view.isVisible():
            self.multitrack.view.canvas.update()
        if self.stage.is_part_shown("roll"):
            (self.falling if self.stage.roll_mode == "falling" else self.roll).update()
        if self.stage.is_viewer_shown(STAFF_VIEWER):
            self.score_view.update_playhead()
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
        self.wait_session.on_tick()
        self._repaint_visuals()
        self.transport.update_time()

    def _on_position_changed(self, _position: float) -> None:
        if not self.controller.clock.is_playing:
            self.transport.update_time()
            self._repaint_visuals()

    def _on_pause_changed(self, is_paused: bool) -> None:
        """A 60 cuadros por segundo solo mientras suena; en pausa se repinta cuando cambia la posición."""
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

    def _update_score_marks(self) -> None:
        marker_times = [] if self.markers is None else [marker.time for marker in self.markers.data.markers]
        self.score_view.set_marks(marker_times, self._loop_range)

    def _refresh_score_sources(self, is_forced: bool = True) -> None:
        """El visor de partitura lee los archivos de la obra abierta; sin MusicXML muestra el botón para crearla.
        Sin forzar, no regrabar si los archivos siguen siendo los mismos."""
        sources = None if self.paths is None else self.score_actions.score_sources(self.paths)
        if not is_forced and sources == self.score_view.sources:
            return
        self.score_view.set_sources(sources)

    def _generate_score_for_view(self) -> None:
        if self.paths is None:
            return
        self.score_actions.show_in_view(self.paths.root, self.work_title(), lambda _paths: self._refresh_score_sources())

    def notes_targets(self) -> list[str]:
        """Los visores con alturas a los que llega una orden de Notas: el que tiene el foco o, si ninguno, todos los que
        se ven."""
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
        """V: pasa el visor con el foco a su siguiente modo de notas; sin foco en uno con alturas, el rollo del piano."""
        focused = self.stage.notes_modes.viewer_of(QApplication.focusWidget(), self.stage.is_viewer_shown)
        if focused:
            self.stage.notes_modes.cycle(focused)
            return
        modes = ROLL_MODES
        self.set_roll_mode(modes[(modes.index(self.stage.roll_mode) + 1) % len(modes)])

    def _update_measures(self) -> None:
        """Líneas de compás en las notas que caen y regla de la batería: los compases marcados a mano o, si no hay,
        el mapa de tempo."""
        downbeats = [] if self.markers is None else [beat.time for beat in self.markers.data.downbeats]
        if downbeats or self.paths is None:
            self.falling.set_measures(downbeats)
            self.stage.drums.set_measure_times(np.array(downbeats, dtype=np.float64))
            self.multitrack.set_measures(downbeats)
            return
        loaded = self._note_cache.get(self.chosen_source())
        if loaded is None:
            self.falling.set_measures([])
            self.stage.drums.set_measure_times(np.zeros(0))
            self.multitrack.set_measures([])
            return
        self.falling.set_measures(loaded.measure_times, loaded.measure_numbers)
        self.stage.drums.set_measure_times(loaded.measure_times)
        self.multitrack.set_measures(loaded.measure_times, loaded.measure_numbers)

    def add_marker_here(self, ask_label: bool = False) -> None:
        if self.markers is None:
            return
        label = ""
        position = self.controller.current_time()
        if ask_label:
            label, accepted = QInputDialog.getText(self, self.tr("New marker"), self.tr("Marker name:"))
            if not accepted:
                return
        marker = self.markers.add_marker(position, label.strip())
        self.markers_panel.select_marker(marker.id)
        self.message_posted.emit(self.tr("Marker added at {time}").format(time=format_precise_time(position)))

    def add_downbeat_here(self) -> None:
        if self.markers is None:
            return
        self.markers.add_downbeat(self.controller.current_time())

    def undo_downbeat(self) -> None:
        if self.markers is None:
            return
        if self.markers.undo_downbeat() is None:
            self.message_posted.emit(self.tr("There are no marked bars to undo."))

    def jump_previous_marker(self) -> None:
        target = None if self.markers is None else self.markers.previous_marker_time(self.controller.current_time())
        self.controller.seek(0.0 if target is None else target)

    def jump_next_marker(self) -> None:
        target = None if self.markers is None else self.markers.next_marker_time(self.controller.current_time())
        if target is not None:
            self.controller.seek(target)

    def save_current_loop(self) -> None:
        if self.markers is None:
            return
        if not self.controller.has_loop():
            self.message_posted.emit(self.tr("There is no A-B loop to save: set A and B with the L key."))
            return
        label, accepted = QInputDialog.getText(self, self.tr("Save loop"), self.tr("Loop name:"))
        if accepted:
            self.markers.add_loop(self.controller.loop_start, self.controller.loop_end, label.strip())
            self.sidebar.show_page("loops")

    def toggle_mute(self) -> None:
        is_muted = not self.controller.is_muted
        self.controller.set_muted(is_muted)
        self.transport.volume.set_muted(is_muted)

    # Vista: partes, modo de notas, teclado y pantalla completa.

    def toggle_part(self, part: str) -> None:
        """El video, o el teclado o las notas del visor de piano. Sin el piano en el escenario, lo suma con esa parte
        sola; ocultar la última parte que se ve del piano lo saca del escenario."""
        self._save_splitter_sizes()
        if part in PIANO_PARTS and PIANO_VIEWER not in self.stage.shown_viewers():
            self.stage.visible_parts.update({name: name == part for name in PIANO_PARTS})
            self.stage_slots.show_viewer(PIANO_VIEWER)
            return
        is_visible = not self.stage.visible_parts[part]
        if part in PIANO_PARTS and not is_visible and not any(
                self.stage.visible_parts[name] for name in PIANO_PARTS if name != part):
            self.stage.visible_parts[part] = False
            self.stage_slots.close_viewer(PIANO_VIEWER)
            return
        self.stage.set_part_visible(part, is_visible)
        self.stage.apply_sizes(self.settings.splitter_sizes(self.stage.roll_mode))
        self._repaint_visuals()
        self._save_view_settings()
        self.state_changed.emit()

    def _on_slots_changed(self) -> None:
        """Cambió qué visor o qué parte se ve en el escenario: alturas, notas de cada visor y view.json."""
        self.stage.apply_sizes(self.settings.splitter_sizes(self.stage.roll_mode))
        self.stage.apply_split_sizes(self.view_settings.split_sizes)
        self._sync_open_part()
        self._rebuild_layers()
        self._repaint_visuals()
        self._save_view_settings()
        self.state_changed.emit()

    def _on_my_part_maybe_changed(self) -> None:
        """Yo toco cambió de pista: los visores que muestran "mi parte" pasan a la nueva."""
        track = self.stage_slots.my_track()
        if track == self._my_track:
            return
        self._my_track = track
        self.stage_slots.refresh_bars()
        self._rebuild_layers()

    def set_tablature_instrument(self, instrument_id: str) -> None:
        """La ficha con la que lee la tablatura (guitarra, ukelele, bajo...); vacío, la de la parte."""
        self.tablature_instrument_id = instrument_id
        self._apply_tablature()
        self._save_view_settings()

    def close_part(self, part: str) -> None:
        """El botón de cerrar de un panel: igual que su botón del encabezado, pero solo oculta."""
        if self.stage.visible_parts[part]:
            self.toggle_part(part)

    def set_roll_mode(self, mode: str, is_saved: bool = True) -> None:
        if mode != self.stage.roll_mode:
            self._save_splitter_sizes()
        self.stage.set_roll_mode(mode)
        self.stage.apply_sizes(self.settings.splitter_sizes(mode))
        self._repaint_visuals()
        if is_saved:
            self._save_view_settings()
        self.state_changed.emit()

    def _save_splitter_sizes(self) -> None:
        if not self.is_fullscreen:
            saved = self.settings.splitter_sizes(self.stage.roll_mode)
            self.settings.set_splitter_sizes(self.stage.roll_mode, self.stage.sizes_to_save(saved))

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

    def set_alignment_editing(self, is_editing: bool) -> None:
        """Al alinear se pasa a modo manual, partiendo de lo que se ve; las manijas quedan en el teclado."""
        if is_editing:
            self.show_part("keyboard")
            if self.view_settings.keyboard_mode != "manual":
                self.view_settings.manual_alignment = self.keyboard.current_alignment()
                self.stage.set_manual_alignment(self.view_settings.manual_alignment)
                self.set_keyboard_mode("manual")
        self.keyboard.set_alignment_editing(is_editing)
        self.stage.keyboard_strip.set_aligning(is_editing)
        if is_editing:
            self.message_posted.emit(self.tr("Drag the handles to align the keyboard with the video."))
        self.state_changed.emit()

    def _on_alignment_committed(self, alignment) -> None:
        self.view_settings.manual_alignment = alignment
        self.stage.set_manual_alignment(alignment)
        self._save_view_settings()

    def reset_alignment(self) -> None:
        self.view_settings.manual_alignment = None
        self.stage.set_manual_alignment(None)
        self.set_keyboard_mode("full")
        self.message_posted.emit(self.tr("Keyboard alignment reset to full width."))

    def _on_lookahead_changed(self, seconds: float) -> None:
        self.stage.roll_toolbar.set_lookahead(seconds)
        self.view_settings.lookahead_seconds = clamp_lookahead(seconds)
        self._save_view_settings()

    def cycle_keyboard_placement(self) -> None:
        choices = FULLSCREEN_KEYBOARD_CHOICES
        current = self.settings.fullscreen_keyboard
        self.set_keyboard_placement(choices[(choices.index(current) + 1) % len(choices)], is_announced=True)

    def set_keyboard_placement(self, code: str, is_announced: bool = False) -> None:
        """Dónde va el teclado en pantalla completa: oculto, sobre las teclas del video, flotante o abajo."""
        self.settings.fullscreen_keyboard = code
        self.stage.set_fullscreen(self.is_fullscreen, code)
        self.transport.set_keyboard_placement(code)
        self.state_changed.emit()
        if is_announced:
            self.message_posted.emit(self.tr("Fullscreen keyboard: {placement}").format(
                placement=settings_label(FULLSCREEN_KEYBOARD_LABELS[code])))

    def _on_floating_geometry_changed(self, geometry) -> None:
        self.settings.floating_keyboard_geometry = geometry

    def set_fullscreen(self, is_fullscreen: bool) -> None:
        """Pantalla completa: sin barra lateral, el transporte flota sobre el video y se oculta solo."""
        if is_fullscreen == self.is_fullscreen:
            return
        if not is_fullscreen:
            self._save_splitter_sizes()
        self.is_fullscreen = is_fullscreen
        self._apply_mixer_layout()
        frame = self.stage.video_frame
        self.sidebar.setVisible(not is_fullscreen)
        self.overlay_timer.stop()
        self.overlay_animation.stop()
        if is_fullscreen:
            self.center_layout.removeWidget(self.transport)
            self.transport.setParent(frame)
            self.transport.set_overlay(True)
            self.transport.setGraphicsEffect(self.overlay_effect)
            self.overlay_effect.setEnabled(False)
            frame.overlay_transport = self.transport
            self.transport.show()
        else:
            frame.overlay_transport = None
            self.transport.setGraphicsEffect(None)
            self.overlay_effect = QGraphicsOpacityEffect(self.transport)
            self.overlay_animation.setTargetObject(self.overlay_effect)
            self.transport.set_overlay(False)
            self.center_layout.addWidget(self.transport)
            self.transport.show()
            self.video.unsetCursor()
        self.stage.set_fullscreen(is_fullscreen, self.settings.fullscreen_keyboard)
        if not is_fullscreen:
            self.stage.apply_sizes(self.settings.splitter_sizes(self.stage.roll_mode))
        frame.place_overlays()
        self._on_overlay_activity()
        self.state_changed.emit()

    def toast_area(self, window: QWidget) -> QRect:
        """Dónde van los avisos, en coordenadas de `window`: el escenario y la multipista (o su franja), que abajo a
        la derecha solo tienen el contenido de los visores o de los carriles. Afuera quedan el transporte y la barra
        lateral (abajo del panel Pistas están Optimizar y su estado); en pantalla completa, el transporte que flota
        sobre el video."""
        area = QRect()
        for widget in (self.multitrack.view, self.stage):
            if widget.isVisible():
                area = area.united(QRect(widget.mapTo(window, QPoint(0, 0)), widget.size()))
        if area.isNull():
            area = QRect(self.stage.mapTo(window, QPoint(0, 0)), self.stage.size())
        if self.is_fullscreen:
            area.setBottom(self.transport.mapTo(window, QPoint(0, 0)).y() - 1)
        return area

    def _on_overlay_activity(self) -> None:
        if not self.is_fullscreen:
            return
        self._show_overlay()
        if self.controller.clock.is_playing:
            self.overlay_timer.start()

    def _show_overlay(self) -> None:
        if not self.is_fullscreen:
            return
        self.video.unsetCursor()
        if self.overlay_effect.opacity() < 1.0:
            self.transport.show()
            self.overlay_effect.setEnabled(True)
            self.overlay_animation.stop()
            self.overlay_animation.setStartValue(self.overlay_effect.opacity())
            self.overlay_animation.setEndValue(1.0)
            self.overlay_animation.start()

    def _hide_overlay(self) -> None:
        if not self.is_fullscreen or not self.controller.clock.is_playing or self.transport.underMouse():
            return
        self.video.setCursor(Qt.CursorShape.BlankCursor)
        self.overlay_effect.setEnabled(True)
        self.overlay_animation.stop()
        self.overlay_animation.setStartValue(self.overlay_effect.opacity())
        self.overlay_animation.setEndValue(0.0)
        self.overlay_animation.start()

    def _on_overlay_faded(self) -> None:
        """Invisible, la barra se oculta (deja de repintarse a cada cuadro); opaca, sobra el efecto de opacidad,
        que la haría pintar dos veces."""
        if self.overlay_animation.endValue() == 0.0:
            if self.is_fullscreen:
                self.transport.hide()
        else:
            self.overlay_effect.setEnabled(False)

    def _on_sidebar_collapsed(self, is_collapsed: bool) -> None:
        self.settings.sidebar_collapsed = is_collapsed
        self.state_changed.emit()

    def _on_sidebar_page(self, page: str) -> None:
        if not self._is_sidebar_adjusting:
            self.settings.sidebar_page = page

    def _on_tracks_availability_changed(self, is_available: bool) -> None:
        """La obra pasó a tener (o dejó de tener) varias pistas. Con Pistas disponible y sin una sección elegida a mano
        queda abierto Pistas (la de omisión); lo que el sistema mueve solo no cuenta como elección de la persona."""
        self._is_sidebar_adjusting = True
        try:
            self.sidebar.set_page_available("tracks", is_available)
            if is_available and not self.settings.has_sidebar_page:
                self.sidebar.show_page("tracks")
        finally:
            self._is_sidebar_adjusting = False
        if self.paths is not None:
            self._apply_work_layout()

    # Multipista: todas las partes en sus carriles, o una abierta en su visor con la franja arriba.

    def _apply_work_layout(self) -> None:
        """Con más de 1 instrumento la obra se ve en la multipista y el escenario aparece al abrir una parte; con 1
        (o sin mezclador) se ve el escenario solo. La parte abierta se conserva aunque sus carriles todavía no estén
        (el mezclador llega después de abrir la obra)."""
        section = self.multitrack
        is_multitrack = section.is_multitrack()
        is_open = is_multitrack and self._is_part_track(self.open_part_track)
        self.stage_slots.open_part_track = self.open_part_track if is_open else ""
        self.stage_slots.refresh_bars()
        view = section.view
        view.set_strip(is_open, self.open_part_track if is_open else "")
        if is_open:
            view.setMinimumHeight(view.strip_minimum_height())
            view.setMaximumHeight(view.strip_height())
        else:
            view.setMinimumHeight(0)
            view.setMaximumHeight(QWIDGET_MAX_SIZE)
        self.work_layout.setStretchFactor(view, 0 if is_open else 1)
        view.setVisible(is_multitrack)
        is_awaiting_context = self._is_awaiting_render_context()
        self.stage.setVisible(not is_multitrack or is_open or is_awaiting_context)
        self.stage.set_awaiting_render_context(is_awaiting_context)
        self.stage.set_video_collapsed(is_open and not self.has_video)
        self.mix.panel.set_lane_tracks(frozenset(section.contents) if is_multitrack else frozenset())
        self._apply_mixer_layout()
        self._repaint_visuals()

    # Mezclador acoplado: abajo de la multipista, con su altura y si está maximizado en view.json.

    def is_mixer_shown(self) -> bool:
        """El mezclador se ve con la multipista y fuera de la pantalla completa."""
        return (self.view_settings.is_mixer_open and self.multitrack.is_multitrack() and not self.is_fullscreen)

    def _apply_mixer_layout(self) -> None:
        dock = self.multitrack.dock
        is_shown = self.is_mixer_shown()
        is_maximized = is_shown and self.view_settings.is_mixer_maximized
        dock.setVisible(is_shown)
        self.work_area.setVisible(not is_maximized)
        dock.set_maximized(self.view_settings.is_mixer_maximized)
        self.multitrack.view.set_mixer_open(self.view_settings.is_mixer_open)
        if is_shown and not is_maximized:
            total = max(self.center_splitter.height(), self.height() - self.transport.height())
            height = min(max(self.view_settings.mixer_height or DEFAULT_MIXER_HEIGHT, dock.minimumHeight()),
                         max(total - MIN_WORK_AREA_HEIGHT, dock.minimumHeight()))
            self.center_splitter.setSizes([max(total - height, 0), height])

    def set_mixer_open(self, is_open: bool) -> None:
        if is_open == self.view_settings.is_mixer_open:
            return
        self.view_settings.is_mixer_open = is_open
        if not is_open:
            self.view_settings.is_mixer_maximized = False
        self._apply_mixer_layout()
        self._save_view_settings()
        self.state_changed.emit()

    def set_mixer_maximized(self, is_maximized: bool) -> None:
        if is_maximized == self.view_settings.is_mixer_maximized and self.view_settings.is_mixer_open:
            return
        self.view_settings.is_mixer_open = self.view_settings.is_mixer_open or is_maximized
        self.view_settings.is_mixer_maximized = is_maximized
        self._apply_mixer_layout()
        self._save_view_settings()
        self.state_changed.emit()

    def toggle_mixer_maximized(self) -> None:
        self.set_mixer_maximized(not self.view_settings.is_mixer_maximized)

    def _on_center_splitter_moved(self, _position: int, _index: int) -> None:
        """Arrastrar el divisor guarda la altura del mezclador (con una demora, como los demás divisores)."""
        if self.multitrack.dock.isVisible() and not self.view_settings.is_mixer_maximized:
            self.view_settings.mixer_height = self.multitrack.dock.height()
            self.split_save_timer.start()

    def open_part(self, track: str) -> None:
        """Abre una parte de la multipista (doble clic, Abrir o clic en la franja): su visor abajo y la franja arriba
        con la parte resaltada."""
        if not self.multitrack.is_multitrack() or not self._is_part_track(track):
            return
        if track == self.open_part_track and self.stage.isVisible():
            return
        if not self.stage_slots.open_part(track):
            return
        self.open_part_track = track
        self.view_settings.is_mixer_maximized = False
        self._apply_work_layout()
        self._save_view_settings()
        self.state_changed.emit()

    def open_selected_part(self) -> None:
        """Abre la parte del carril elegido (clic en su cabecera o en su fila) de la multipista."""
        track = self.multitrack.view.canvas.selected_track
        if track:
            self.open_part(track)

    def _is_part_track(self, track: str) -> bool:
        """Una parte de la obra se abre aunque no tenga carril (Otros con instrumentos recuperados): la franja
        resalta su carril si lo tiene."""
        return track in self.multitrack.contents or any(part.track == track for part in self.stage_slots.parts)

    def show_all_parts(self) -> None:
        """Vuelve a todas las partes (Escape, la ruta o la X de la parte)."""
        if not self.open_part_track:
            return
        self.open_part_track = ""
        self.stage_slots.close_part()
        self._apply_work_layout()
        self._save_view_settings()
        self.state_changed.emit()

    def is_part_open(self) -> bool:
        return bool(self.stage_slots.open_part_track)

    def _sync_open_part(self) -> None:
        """Si la parte del visor de arriba cambió por el menú Parte (Ctrl+8), la franja resalta la nueva; si la nueva
        no es un carril (la mezcla), no hay a quién resaltar y se vuelve a todas las partes (una parte sin carril sí queda abierta)."""
        if not self.is_part_open() or not self.stage.slots:
            return
        part = self.stage_slots.part_of(self.stage.slots[0].viewer)
        if part is None:
            self.show_all_parts()
        elif part.track != self.open_part_track:
            self.open_part_track = part.track
            self._apply_work_layout()

    # Fuentes de notas.

    def _source_path_state(self) -> tuple:
        if self.paths is None:
            return ()
        files = [self.paths.analysis_dir / "cqt.json"] + [self.paths.notes_file(name) for name in library.NOTE_SOURCES]
        files += [self.paths.notes_file(part.notes_source) for part in self._shown_track_parts()]
        state = []
        for path in files:
            try:
                state.append((path.name, path.stat().st_mtime_ns))
            except FileNotFoundError:
                continue
        return tuple(state)

    def _poll_files(self) -> None:
        if self._source_path_state() != self._signature:
            self.stage_slots.refresh_parts()
            self.stage_slots.refresh_bars()
            self.reload_sources()

    def reload_sources(self, force: bool = False) -> None:
        """Relee las fuentes de notas y el espectrograma si cambiaron en disco."""
        if self.paths is None:
            return
        state = self._source_path_state()
        if state == self._signature and not force:
            return
        self._signature = state
        self.available_sources = library.list_available_sources(self.paths)
        default = library.pick_default_source(self.available_sources, self.settings.default_source)
        saved = self._saved_source_choice
        current = (saved[0] if saved else self.source_combo.currentText()) or default
        compare = saved[1] if saved else self.compare_combo.currentText()
        for combo in (self.source_combo, self.compare_combo):
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(list(self.available_sources))
            combo.blockSignals(False)
        if current in self.available_sources:
            self.source_combo.setCurrentText(current)
        elif self.available_sources:
            self.source_combo.setCurrentText(default)
        others = [name for name in self.available_sources if name != self.source_combo.currentText()]
        if compare in self.available_sources and compare != self.source_combo.currentText():
            self.compare_combo.setCurrentText(compare)
        elif others:
            self.compare_combo.setCurrentText(others[0])
        self.compare_check.setEnabled(len(self.available_sources) > 1)
        if len(self.available_sources) < 2:
            self.compare_check.setChecked(False)
        if saved:
            self._saved_source_choice = (self.source_combo.currentText(), self.compare_combo.currentText())
            self._show_part_in_source_combos(self.stage_slots.part_of(PIANO_VIEWER))
        tiles = SpectrogramTiles.load(self.paths.analysis_dir)
        self.roll.set_spectrogram(tiles)
        self.falling.set_spectrogram(tiles)
        self.spectrogram_check.setEnabled(self.roll.spectrogram is not None)
        self._rebuild_layers()

    def _shown_sources(self) -> list[str]:
        """Las fuentes de la obra elegidas en el visor de piano (Fuente y, si está encendido, Comparar)."""
        names = [self.chosen_source()]
        if self.compare_check.isChecked():
            names.append(self.chosen_compare())
        return [name for name in names if name]

    def _shown_track_parts(self) -> list[Part]:
        """Las partes de los visores del escenario que se leen de su transcripción por pista (no el piano ni la
        mezcla), una vez cada una."""
        parts: list[Part] = []
        for viewer in self.stage.shown_viewers():
            part = self.stage_slots.part_of(viewer)
            if is_main_part(part):
                continue
            for shown in [part, *section_line_parts(self.stage_slots.parts, part)]:
                if shown not in parts:
                    parts.append(shown)
        return parts

    def _wanted_sources(self) -> list[str]:
        names = self._shown_sources()
        names += [part.notes_source for part in self._shown_track_parts()
                  if part.has_notes and part.notes_source not in names]
        return names

    def _is_source_current(self, name: str) -> bool:
        """Ya leída (o ya fallida) y sin cambios en disco desde entonces."""
        try:
            modified_ns = self.paths.notes_file(name).stat().st_mtime_ns
        except OSError:
            return name in self._failed_sources
        cached = self._note_cache.get(name)
        return (cached is not None and cached.modified_ns == modified_ns) or self._failed_sources.get(name) == modified_ns

    def chosen_source(self) -> str:
        """La fuente de notas elegida en Fuente, aunque el combo muestre el nombre de la parte abierta."""
        return self._saved_source_choice[0] if self._saved_source_choice else self.source_combo.currentText()

    def chosen_compare(self) -> str:
        return self._saved_source_choice[1] if self._saved_source_choice else self.compare_combo.currentText()

    def _sync_source_combos(self) -> None:
        """Con una parte que no es la de piano en el visor de piano, el rollo dibuja las notas de esa parte: Fuente
        muestra su nombre y Fuente, Comparar y su casilla quedan quietos; al volver al piano recuperan lo elegido."""
        part = self.stage_slots.part_of(PIANO_VIEWER)
        if is_main_part(part):
            if self._saved_source_choice is None:
                return
            source, compare = self._saved_source_choice
            self._saved_source_choice = None
            for combo in (self.source_combo, self.compare_combo):
                combo.blockSignals(True)
                combo.clear()
                combo.addItems(list(self.available_sources))
                combo.blockSignals(False)
            self.source_combo.setCurrentText(source)
            self.compare_combo.setCurrentText(compare)
            self.compare_check.setEnabled(len(self.available_sources) > 1)
            self.compare_combo.setEnabled(self.compare_check.isChecked())
            self.source_combo.setEnabled(True)
            return
        if self._saved_source_choice is None:
            self._saved_source_choice = (self.source_combo.currentText(), self.compare_combo.currentText())
        self._show_part_in_source_combos(part)

    def _show_part_in_source_combos(self, part: Part) -> None:
        for combo in (self.source_combo, self.compare_combo):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(part_name(part))
            combo.blockSignals(False)
            combo.setEnabled(False)
        self.compare_check.setEnabled(False)

    def _rebuild_layers(self) -> None:
        """Las fuentes que faltan se leen en segundo plano; mientras, la barra del piano roll dice que se cargan."""
        if self.paths is None:
            return
        self._sync_source_combos()
        missing = [name for name in self._wanted_sources() if not self._is_source_current(name)]
        if not missing:
            self._apply_layers()
            return
        requests = [(name, self.paths.notes_file(name), self.paths.score_dir / f"{name}.tempo.json")
                    for name in missing]
        self._set_roll_status(lambda: translate("WorkView", "Loading notes..."))
        self._is_sources_load_failed = False
        self.sources_task.start(load_work_sources, requests)
        # Mientras se leen, los visores de familia ya mostrados toman lo que hay en memoria (o dicen que cargan):
        # ninguno queda con la escena vacía hasta que termine la lectura.
        self._apply_family_viewers()

    def _set_roll_status(self, text: Text, tone: str = "") -> None:
        """El estado de las notas, en la barra de estadísticas; una función lo rearma al cambiar el idioma."""
        self.statistics_bar.set_message(text, tone)

    def refresh_statistics(self) -> None:
        """Recalcula la barra de estadísticas con las notas que hoy hay en memoria de las fuentes que se ven. Es el
        único lugar que la actualiza: lo llaman el cambio de fuente o de capas y, más adelante, la corrección de
        manos."""
        statistics = []
        piano_part = self.stage_slots.part_of(PIANO_VIEWER)
        if is_main_part(piano_part):
            shown = [(name, source_color(name, is_second=position == 1))
                     for position, name in enumerate(self._shown_sources())]
        else:
            shown = [(piano_part.notes_source, part_color(piano_part))]
        for name, color in shown:
            loaded = self._note_cache.get(name)
            if loaded is None:
                continue
            index = loaded.index
            statistics.append(compute_statistics(name, color, index.starts, index.ends, index.pitches, index.hands,
                                                 self.controller.transpose_semitones))
        if statistics:
            self.statistics_bar.set_statistics(statistics)
        else:
            self._set_roll_status(lambda: translate("WorkView", "No notes yet: run the steps from the Jobs panel."))

    def _on_sources_loaded(self, loaded: WorkSources) -> None:
        for data in loaded.sources:
            self._note_cache[data.name] = LoadedSource(data.modified_ns, HandNoteIndex.from_arrays(data.arrays),
                                                       data.pedal, data.measure_times, data.measure_numbers,
                                                       data.overrides)
            self._failed_sources.pop(data.name, None)
            if data.measures_error:
                logger.error("Obra %s: %s", self.paths.root, data.measures_error)
        for failure in loaded.failures:
            self._failed_sources[failure.name] = failure.modified_ns
            self.message_posted.emit(self.tr("Could not read the notes of {source}: {error}").format(
                source=failure.name, error=error_text(failure.error)))
        self._rebuild_layers()

    def _on_sources_failed(self, error: str) -> None:
        self._is_sources_load_failed = True
        self._apply_family_viewers()
        self._set_roll_status(lambda: translate("WorkView", "Could not load the notes."), "danger")
        self.message_posted.emit(self.tr("Could not load the notes: {error}").format(error=error))

    def _apply_layers(self) -> None:
        """Las notas de cada visor: el piano con las fuentes de la obra (Fuente y Comparar) o con la parte elegida en
        su menú Parte; el pentagrama, el rollo y la tablatura con la parte de su lugar (TRK-13: todos transponen)."""
        layers: list[RollLayer] = []
        indexes: list[HandNoteIndex] = []
        first_name = ""
        pedal: list[dict] = []
        editable: tuple[HandNoteIndex, HandOverrideSet | None, Path] | None = None
        for position, name in enumerate(self._shown_sources()):
            loaded = self._note_cache.get(name)
            if loaded is None:
                continue
            if position == 0:
                pedal = loaded.pedal
                editable = (loaded.index, loaded.overrides, self.paths.notes_file(name))
            if not indexes:
                first_name = name
            indexes.append(loaded.index)
            layers.append(RollLayer(name, loaded.index, source_color(name, is_second=position == 1),
                                    is_hand_colored=position == 0))
        first = indexes[0] if indexes else None
        second = indexes[1] if len(indexes) > 1 else None
        self._first_index = first
        piano_part = self.stage_slots.part_of(PIANO_VIEWER)
        if is_main_part(piano_part):
            if editable:
                self.hand_editor.bind(*editable)
            else:
                self.hand_editor.bind(None, None, None)
            self.roll.set_layers(layers)
            piano_notes, piano_second, piano_pedal = first, second, pedal
        else:
            # Las manos se corrigen solo en las fuentes de la obra; la parte de una pista se ve tal cual.
            self.hand_editor.bind(None, None, None)
            self.roll.set_layers(self._track_layers(piano_part))
            piano_notes, piano_second, piano_pedal = self._track_index(piano_part), None, []
        for widget in self.stage.visual_widgets():
            widget.set_notes(piano_notes, piano_second)
        self.stage.floating_keyboard.keyboard.set_notes(piano_notes, piano_second)
        for widget in self.stage.note_keyboards():
            widget.set_pedal(piano_pedal)
        staff_part = self.stage_slots.part_of(STAFF_VIEWER)
        if is_main_part(staff_part):
            self.score_view.set_unreliable_reason(self._score_unreliable_reason)
            self.score_view.set_layout(self.view_settings.score_layout)
            self.score_view.set_notes_source(first, first_name in TRANSCRIBED_SOURCES, pedal)
        else:
            # La parte de una pista sale de transcribir audio: sin compases fiables, solo el pentagrama fijo.
            self.score_view.set_unreliable_reason(REASON_TRANSCRIBED_AUDIO)
            self.score_view.set_notes_source(self._track_index(staff_part), True, [])
        roll_part = self.stage_slots.part_of(ROLL_VIEWER)
        self.generic_roll.set_layers(layers if is_main_part(roll_part) else self._track_layers(roll_part))
        if self.song_viewers.set_staff_part(staff_part):
            self._apply_staff_transpose()
        self._apply_tablature()
        self._apply_family_viewers()
        self._update_live_notes()
        self.wait_session.set_notes(first)
        self.refresh_statistics()
        self._update_measures()

    def _track_index(self, part: Part) -> HandNoteIndex | None:
        loaded = self._note_cache.get(part.notes_source) if part.has_notes else None
        return None if loaded is None else loaded.index

    def _track_layers(self, part: Part) -> list[RollLayer]:
        index = self._track_index(part)
        if index is None:
            return []
        return [RollLayer(part_name(part), index, part_color(part), is_hand_colored=False)]

    def _apply_tablature(self) -> None:
        """La tablatura de su parte con la ficha elegida (o la de la parte), transpuesta como suena. Se arma solo
        con la tablatura en el escenario y cuando cambian las notas, la ficha o la transposición."""
        if TABLATURE_VIEWER not in self.stage.shown_viewers():
            self._update_notices()
            return
        part = self.stage_slots.part_of(TABLATURE_VIEWER)
        index = self._first_index if is_main_part(part) else self._track_index(part)
        instrument = find_instrument(self.tablature_instrument_id) or tablature_instrument(
            part.instrument if part is not None else "piano")
        transpose = self.controller.transpose_semitones
        key = (id(index), None if index is None else len(index.starts), instrument.id, transpose)
        if key != self._tab_key:
            self._tab_key = key
            tab = TabNotes() if index is None else build_tab_notes(index.starts, index.ends, index.pitches,
                                                                   instrument, transpose)
            self.tablature.set_tab(tab, instrument.strings)
            self._tab_shift = tab.octave_shift()
        self.tablature.set_note_color(theme.ACCENT if is_main_part(part) else part_color(part))
        self.stage.tablature_options.set_instrument(instrument.id)
        self._update_notices()

    def _shown_string_viewers(self) -> tuple[str, ...]:
        return tuple(viewer for viewer in STRING_VIEWERS if self.stage.is_viewer_shown(viewer))

    def _apply_staff_transpose(self) -> None:
        """El pentagrama se corre como el audio y, con altura escrita, lo que pide la ficha de su parte (VIS-18)."""
        self.score_view.set_transpose(self.controller.transpose_semitones + self.song_viewers.staff_offset())

    def _apply_family_viewers(self) -> None:
        """Los visores de cuerdas (VIS-10, VIS-13, VIS-19, VIS-21, VIS-24), de digitación (llaves, pistones, vara,
        armónica y bandoneón), batería, voz y karaoke del escenario con las notas de su parte, la ficha y las opciones
        elegidas y la transposición de la app; cada uno se rearma solo si algo cambió. El bajo lee el acorde de la
        fuente principal de la obra; la parte del piano o la mezcla se lee de la fuente elegida."""
        transpose = self.controller.transpose_semitones
        for viewer in self.stage.shown_viewers():
            if viewer not in STRING_VIEWERS and viewer not in FINGERING_VIEWERS:
                continue
            part = self.stage_slots.part_of(viewer)
            index = self._first_index if is_main_part(part) else self._track_index(part)
            color = theme.ACCENT if is_main_part(part) else part_color(part)
            instrument_id = part.instrument if part is not None else "piano"
            if viewer in STRING_VIEWERS:
                self.strings.apply(viewer, index, instrument_id, transpose, color, self._first_index)
                self.strings.set_status(viewer, self._notes_status(part, index))
            else:
                lines = tuple((part_name(line), self._track_index(line))
                              for line in section_line_parts(self.stage_slots.parts, part))
                self.fingering.apply(viewer, index, instrument_id, transpose, color, lines)
        song_parts = {viewer: self.stage_slots.part_of(viewer) for viewer in (DRUM_VIEWER, VOICE_VIEWER)}
        song_indexes = {viewer: self._first_index if is_main_part(part) else self._track_index(part)
                        for viewer, part in song_parts.items()}
        voice_lines = tuple(self._track_index(line)
                            for line in section_line_parts(self.stage_slots.parts, song_parts[VOICE_VIEWER]))
        self.song_viewers.apply(self.paths, song_parts, song_indexes, transpose, voice_lines)
        self._update_notices()

    def _notes_status(self, part: Part | None, index: HandNoteIndex | None) -> str:
        """Por qué un visor de cuerdas no tiene notas: la parte no tiene, se están leyendo o no se pudieron leer."""
        if part is not None and not is_main_part(part) and not part.has_notes:
            return NO_NOTES_STATUS
        if index is not None:
            return ""
        if self.sources_task.is_running:
            return LOADING_STATUS
        if self._is_sources_load_failed or (part is not None and part.notes_source in self._failed_sources):
            return FAILED_STATUS
        return NO_NOTES_STATUS

    def _on_viewer_options_changed(self) -> None:
        self._apply_family_viewers()
        self._save_view_settings()

    def _update_notices(self) -> None:
        """El aviso de cada visor en su barra: la octava corrida de la tablatura (VIS-06) o una parte sin notas."""
        for viewer in self.stage.shown_viewers():
            part = self.stage_slots.part_of(viewer)
            text = ""
            if part is not None and not is_main_part(part) and not part.has_notes:
                text = self.tr("No notes yet: Transcribe it from the Part menu")
            elif viewer == TABLATURE_VIEWER and self._tab_shift:
                text = self.tr("Octave shift {octaves:+d}: some notes do not fit this instrument").format(
                    octaves=self._tab_shift)
            elif viewer in STRING_VIEWERS and self.strings.octave_shift(viewer):
                text = self.tr("Octave shift {octaves:+d}: some notes do not fit this instrument").format(
                    octaves=self.strings.octave_shift(viewer))
            elif viewer in FINGERING_VIEWERS:
                text = self.fingering.notice(viewer)
            else:
                text = self.song_viewers.notice(viewer)
            self.stage.panes[viewer].bar.set_notice(text)

    def _update_live_notes(self) -> None:
        """El piano en vivo toca la fuente principal; sus eventos se arman una vez por lectura de la fuente."""
        loaded = self._note_cache.get(self.chosen_source())
        if loaded is None:
            self._live_events = None
            self.live_piano.set_events(None)
            return
        if self._live_events is None or self._live_events[0] is not loaded:
            index = loaded.index
            events = build_piano_events(index.starts, index.ends, index.pitches, index.velocities, loaded.pedal)
            self._live_events = (loaded, events)
        self.live_piano.set_events(self._live_events[1])

    def _on_source_choice_changed(self) -> None:
        self._rebuild_layers()
        if self._pending_mode is None and self.controller.listening_mode != ListeningMode.ORIGINAL:
            self._pending_mode = self.controller.listening_mode
        if self._pending_mode is not None:
            self._start_render()

    def _on_compare_toggled(self, is_checked: bool) -> None:
        self.compare_combo.setEnabled(is_checked)
        self._rebuild_layers()
        self.state_changed.emit()

    def _on_statistics_toggled(self, is_checked: bool) -> None:
        self.statistics_bar.setVisible(is_checked)
        self._save_view_settings()
        self.state_changed.emit()

    def _on_notes_toggled(self, is_checked: bool) -> None:
        self.roll.set_notes_visible(is_checked)
        self.falling.set_notes_visible(is_checked)
        self._save_view_settings()
        self.state_changed.emit()

    def _on_spectrogram_toggled(self, is_checked: bool) -> None:
        self.roll.set_spectrogram_visible(is_checked)
        self.falling.set_spectrogram_visible(is_checked)
        self.state_changed.emit()

    def _on_spectrogram_opacity_changed(self, value: int) -> None:
        self.roll.spectrogram_opacity = self.falling.spectrogram_opacity = value / 100
        self.roll.update()
        self.falling.update()

    def cycle_source(self) -> None:
        sources = list(self.available_sources)
        if len(sources) < 2 or self._saved_source_choice is not None:
            return
        position = sources.index(self.source_combo.currentText()) if self.source_combo.currentText() in sources else -1
        self.source_combo.setCurrentText(sources[(position + 1) % len(sources)])
        self._on_source_choice_changed()
        self.message_posted.emit(self.tr("Notes: {source}").format(source=self.source_combo.currentText()))

    # Qué se escucha.

    def request_listening_mode(self, mode: ListeningMode) -> None:
        self.transport.set_listening(mode)
        if mode == ListeningMode.ORIGINAL:
            self._pending_mode = None
            self.controller.set_listening_mode(mode)
            self.audio_panel.set_status(lambda: translate("WorkView", "Playing the original audio."))
            return
        self._pending_mode = mode
        self._start_render()
        self._start_part_render()

    def cycle_listening_mode(self) -> None:
        modes = list(ListeningMode)
        following = modes[(modes.index(self.controller.listening_mode) + 1) % len(modes)]
        self.request_listening_mode(following)
        self.message_posted.emit(self.tr("Listening: {mode}").format(mode=listening_label(following)))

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
                    source=source))
            self._apply_pending_mode()
            return
        if self._rendered_source == source and self.controller.transcription_path is not None:
            self._apply_pending_mode()
            return
        if self.renderer.is_busy():
            return
        self.audio_panel.set_status(
            lambda: translate("WorkView", "Rendering the MIDI of \"{source}\" with FluidSynth...").format(source=source))
        self.renderer.render(self.paths, source)

    def _on_rendered(self, source: str, wav: str) -> None:
        self.controller.attach_transcription(Path(wav))
        self._rendered_source = source
        self.audio_panel.set_status(
            lambda: translate("WorkView", "MIDI of \"{source}\" ready ({file}, in the work cache).").format(
                source=source, file=Path(wav).name))
        if self.source_combo.currentText() != source:
            self._start_render()
            return
        self._apply_pending_mode()

    def _start_part_render(self) -> None:
        """Con la obra separada, cada parte con notas suena en el mezclador con el sonido de su ficha: se renderizan
        las que no tienen su render al día (docs/app.md, "Sonido de cada instrumento")."""
        if self.paths is None or not self.controller.track_names():
            return
        if not self.part_renderer.is_busy():
            self.audio_panel.set_status(
                lambda: translate("WorkView", "Rendering the MIDI of each part with the sound of its instrument..."))
        self.part_renderer.render(self.paths.root)

    def _render_line_fallback(self) -> None:
        """Yo toco en una línea que no es limpia hace sonar sus hermanas en MIDI aunque se escuche el original: si
        falta su audio, se renderiza (docs/app.md, "Secciones: líneas")."""
        if self.controller.needs_line_fallback() and not self.part_renderer.is_busy():
            missing = set(self.controller.section_lines()) - set(self.controller.part_render_tracks())
            if missing:
                self._start_part_render()

    def _on_parts_render_progress(self, done: int, total: int) -> None:
        self.audio_panel.set_status(
            lambda: translate("WorkView", "Rendering the MIDI of each part: {done} of {total}...").format(
                done=done, total=total))

    def _on_parts_rendered(self, renders: dict) -> None:
        """Con el audio de las partes ya suena MIDI en el mezclador, aunque no haya una fuente de notas de piano."""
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
        self.message_posted.emit(error_text(error))
        if not self.chosen_source() and not self.controller.part_render_tracks():
            self._pending_mode = None
            self.controller.set_listening_mode(ListeningMode.ORIGINAL)
            self.transport.set_listening(ListeningMode.ORIGINAL)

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
        """Lo que esperaba un render (o lo que ya sonaba con el WAV) pasa al piano en vivo."""
        if self._pending_mode is not None:
            self._start_render()

    def _on_live_piano_failed(self, error: ErrorInfo) -> None:
        """Se avisa una vez y se sigue con el WAV; si la obra no tiene WAV, se explica como antes."""
        self.message_posted.emit(error_text(error))
        if self.controller.is_silent_source():
            self._explain_missing_audio()
        if self.controller.listening_mode != ListeningMode.ORIGINAL and self._pending_mode is None:
            self._pending_mode = self.controller.listening_mode
            self._start_render()

    def _on_markers_error(self, error: ErrorInfo) -> None:
        self.message_posted.emit(error_text(error))

    def _on_render_failed(self, message: str) -> None:
        self._pending_mode = None
        self.controller.set_listening_mode(ListeningMode.ORIGINAL)
        self.transport.set_listening(ListeningMode.ORIGINAL)
        self.audio_panel.set_status(message)
        self.message_posted.emit(message)

    # Trabajos y partitura.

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
            is_coupled=controller.is_coupled,
            gains=None if controller.is_original_active() else controller.current_source_gains(),
            pans={} if controller.is_original_active() else controller.current_source_pans(),
            roll_mode=self.stage.roll_mode, lookahead_seconds=self.falling.lookahead(),
            piano_sizes=(sizes[2], sizes[3]) if sizes else None, split_sizes=self.view_settings.split_sizes,
            tablature_instrument=self.tablature_instrument_id, sources=tuple(self._shown_sources()),
            language=self.settings.language, karaoke_style=asdict(self.settings.karaoke_style))

    def _enqueue_export(self) -> None:
        request = self.export_dialog.request()
        self.queue.enqueue(video_job_label(self.work_title()), export_arguments(request), self.paths.root,
                           EXPORT_VIDEO_STAGE, work_title=self.work_title())
        self.message_posted.emit(self.tr("Exporting the video to {path}: follow it in the Jobs panel").format(
            path=request.output))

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
        section.setVisible(state.reason not in (pipeline.REASON_NOT_AUDIO, pipeline.REASON_MODE_NO_SEPARATION))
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
            self.message_posted.emit(self.tr("Could not save the lyrics language: {error}")
                                     .format(error=exception_text(error)))
        self._refresh_lyrics_language()
        self.stages_changed.emit()

    def _on_job_finished(self, job) -> None:
        if self.paths is None or job.work_root != self.paths.root:
            return
        if job.status != JobStatus.DONE:
            self._refresh_missing_steps()
            self._refresh_transcriptions()
            return
        self._refresh_after_new_notes()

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
        title = self.tr("Tempo")
        if self.queue.has_active_jobs(self.paths.root):
            QMessageBox.warning(self, title, self.tr("This work has jobs in progress: wait for them to finish."))
            return
        source = pipeline.imported_score_source(self.paths)
        current = tempo_bpm(read_report(self.paths.score_report_file(source))) or 120.0
        bpm, accepted = QInputDialog.getDouble(
            self, title, self.tr("Beats per minute (quarter notes):"), current, MIN_TEMPO_BPM, MAX_TEMPO_BPM, 1)
        if not accepted or bpm == current:
            return
        root = self.paths.root
        self.task_requested.emit(self.runner.tempo_task(root, self.work_title(), bpm,
                                                        lambda: self.open_work(root)))

    def convert_to_project(self) -> None:
        if self.paths is None or not self.is_quick:
            return
        title = self.tr("Convert to project")
        if self.queue.has_active_jobs(self.paths.root):
            QMessageBox.warning(self, title, self.tr("This work has jobs in progress: wait for them to finish."))
            return
        suggestion = str(self.work_document.get("title") or self.paths.root.name)
        name, accepted = QInputDialog.getText(self, title, self.tr("Project name:"), text=suggestion)
        if not accepted:
            return
        try:
            target = library.convert_quick_to_project(self.paths.root, name)
        except (library.LibraryError, OSError) as error:
            logger.error("No se pudo convertir en proyecto: %s", error)
            QMessageBox.warning(self, title, self.tr("Could not convert the work into a project.\n\nDetails: {detail}")
                                .format(detail=exception_text(error)))
            return
        self.message_posted.emit(self.tr("Work converted to a project: {path}").format(path=target))
        self.work_converted.emit(target)
