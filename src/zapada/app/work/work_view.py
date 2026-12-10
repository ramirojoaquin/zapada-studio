"""Vista de obra: escenario (video y hasta 2 visores), transporte y barra lateral plegable con los paneles."""
from __future__ import annotations

import logging
import weakref
from collections.abc import Callable
from functools import partial
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QObject, QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from zapada.app.dialogs.audio_export_dialog import AudioExportDialog
from zapada.app.dialogs.clean_audio_dialog import CleanAudioDialog
from zapada.app.dialogs.export_dialog import ExportDialog
from zapada.app.library.import_quality import read_quality
from zapada.app.mixer.mix_view import MixPlayer, MixSection
from zapada.app.mixer.multitrack_section import MultitrackSection
from zapada.app.mixer.takes_strip import TakesStrip
from zapada.app.player.controller import DEFAULT_SPEED_PERCENT, DEFAULT_TRANSPOSE_SEMITONES, PlayerController
from zapada.app.player.input_services import MicrophoneService, MidiService
from zapada.app.player.listening import ListeningMode
from zapada.app.player.live_piano import LivePiano
from zapada.app.player.midi_render import MidiRenderer
from zapada.app.player.mpv_video import MpvVideoWidget
from zapada.app.player.part_render import PartRenderer
from zapada.app.player.pitch_speed import DEFAULT_FINE_CENTS, DEFAULT_REFERENCE_HZ
from zapada.app.player.transport import TransportBar
from zapada.app.settings import AppSettings
from zapada.app.shortcuts import SHORTCUTS_BY_ID, translated
from zapada.app.tasks.error_messages import error_text, exception_text
from zapada.app.tasks.jobs import JobQueue
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.ui import theme
from zapada.app.ui.live_text import on_language_change, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.ui.workers import LatestTask
from zapada.app.viewers.note_choice_options import NoteChoiceController
from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT, HandNoteIndex
from zapada.app.viewers.song_viewers import SongViewers
from zapada.app.viewers.sounding_notes import TRANSCRIBED_SOURCES
from zapada.app.viewers.viewer_catalog import (
    KARAOKE_VIEWER,
    PIANO_VIEWER,
    ROLL_VIEWER,
    STAFF_VIEWER,
    TABLATURE_VIEWER,
    find_instrument,
)
from zapada.app.viewers.viewer_menus import part_name
from zapada.app.work.annotations_panel import AnnotationsPanel
from zapada.app.work.annotations_store import AnnotationsDocument
from zapada.app.work.click_panel import ClickPanel
from zapada.app.work.markers_store import MarkersDocument
from zapada.app.work.panels import AudioPanel, LoopsPanel, MarkersPanel, PracticePanel, WorkActionsPanel
from zapada.app.work.practice_journal import PracticeJournal
from zapada.app.work.practice_tools_wiring import PracticeToolsMixin
from zapada.app.work.score_actions import ScoreActions
from zapada.app.work.sidebar import Sidebar
from zapada.app.work.stage import PIANO_PARTS, STAGE_PARTS, Stage
from zapada.app.work.stage_slots import StageSlots
from zapada.app.work.take_camera import CameraBackend
from zapada.app.work.takes_session import TakesSession
from zapada.app.work.video_frame import KEYBOARD_MODES
from zapada.app.work.wait_panel import WaitPanel
from zapada.app.work.wait_session import DEFAULT_TOLERANCE_MS, INPUT_MIDI, WaitSession
from zapada.app.work.work_actions import WorkActionsMixin
from zapada.app.work.work_annotations import WorkAnnotationsMixin
from zapada.app.work.work_editing import HANDS_HISTORY, MIX_HISTORY, WorkEditingMixin
from zapada.app.work.work_export import WorkExportMixin
from zapada.app.work.work_harmony import HarmonyMixin
from zapada.app.work.work_layout import WorkLayoutMixin
from zapada.app.work.work_listening import ListeningMixin
from zapada.app.work.work_lyrics import LyricsSourceMixin
from zapada.app.work.work_sources import LoadedSource, NoteSourcesMixin
from zapada.audio.audio_input import AudioInput
from zapada.audio.click import build_click_grid
from zapada.audio.live_piano import PianoEvents
from zapada.audio.mix_state import MixPreset
from zapada.audio.playback_clock import PlaybackClock
from zapada.errors import CodedError
from zapada.score.harmony import Key, find_key
from zapada.score.score_reliability import find_unreliable_reason
from zapada.works import library
from zapada.works.media import MediaKind
from zapada.works.parts import MIX_PART
from zapada.works.view_state import (
    DEFAULT_PARTS_VISIBLE,
    NOTES_OWN,
    ROLL_MODES,
    VIEW_FILE_NAME,
    VOICE_MODES,
    ViewSettings,
    ViewStateError,
    clamp_lookahead,
    merge_viewer_options,
    read_view_file,
    write_view_file,
)
from zapada.works.work import WorkPaths, load_work

logger = logging.getLogger(__name__)
NOTES_MODE_ACTIONS = {"own": NOTES_OWN, "scroll": ROLL_MODES[0], "falling": ROLL_MODES[1]}

REFRESH_INTERVAL_MS = 16
POLL_INTERVAL_MS = 2000
# La proporción del divisor de los 2 visores se guarda en view.json al soltarlo, no en cada paso del arrastre.
SPLIT_SAVE_DELAY_MS = 400
SIDEBAR_PAGES = (
    ("tracks", "ph.faders", "show_tracks"),
    ("markers", "ph.bookmarks", "show_markers"),
    ("annotations", "ph.note-pencil", "show_annotations"),
    ("loops", "ph.repeat", "show_loops"),
    ("practice", "ph.barbell", "show_practice"),
    ("audio", "ph.headphones", "show_audio"),
    ("work", "ph.sliders-horizontal", "show_work"),
)


class WorkView(PracticeToolsMixin, WorkEditingMixin, WorkAnnotationsMixin, WorkExportMixin, WorkLayoutMixin, NoteSourcesMixin,
               ListeningMixin, WorkActionsMixin, LyricsSourceMixin, HarmonyMixin, QWidget):
    library_requested = Signal()
    task_requested = Signal(object)
    message_posted = Signal(str)
    work_converted = Signal(object)
    title_changed = Signal(str)
    fullscreen_requested = Signal(bool)
    state_changed = Signal()
    hands_changed = Signal()
    stages_changed = Signal()
    tuner_requested = Signal()
    settings_requested = Signal()

    def __init__(self, queue: JobQueue, settings: AppSettings | None = None, runner: PipelineRunner | None = None,
                 parent: QWidget | None = None,
                 live_piano_factory: Callable[[PlaybackClock, QObject], LivePiano] = LivePiano,
                 mix_player_factory: Callable[[QObject], MixPlayer] | None = None,
                 audio_input: AudioInput | None = None, camera_backend: CameraBackend | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self.settings = settings or AppSettings()
        self.runner = runner or PipelineRunner(queue, self.settings)
        self.paths: WorkPaths | None = None
        self.work_document: dict = {}
        self.is_quick = False
        self.markers: MarkersDocument | None = None
        self.annotations: AnnotationsDocument | None = None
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
        self.audio_export_dialog: AudioExportDialog | None = None
        self.clean_audio_dialog: CleanAudioDialog | None = None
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
        self.fingering_check = toolbar.fingering_check
        self.spectrogram_check = toolbar.spectrogram_check
        self.spectrogram_slider = toolbar.spectrogram_slider
        self.statistics_bar = self.stage.statistics_bar
        self.transport = TransportBar(clock)
        self.timeline = self.transport.timeline
        self.markers_panel = MarkersPanel()
        self.annotations_panel = AnnotationsPanel()
        self.loops_panel = LoopsPanel()
        self._score_unreliable_reason: str | None = None
        self.midi = MidiService(parent=self)
        self.midi.configure(self.settings.midi_input, self.settings.midi_output)
        # El micrófono (Mi voz y el modo espera) comparte la entrada de audio de la app; sin ella no hay micrófono.
        self.microphone = None if audio_input is None else MicrophoneService(
            audio_input, clock, lambda: self.settings.input_latency_ms / 1000.0, parent=self)
        self.wait_session = WaitSession(self.controller, self.midi, microphone=self.microphone, parent=self)
        self.wait_session.guide_channel = self.settings.midi_guide_channel
        self.practice_panel = PracticePanel(self.controller)
        self.wait_panel = WaitPanel(self.wait_session)
        self.practice_journal = PracticeJournal(self.controller, self.wait_session, parent=self)
        self.click_panel = ClickPanel(self.controller, self.practice_journal)
        self._click_inputs: tuple | None = None
        # Sin retener a la vista (un método ligado guardado en un hijo la deja en un ciclo).
        find_tolerance = weakref.WeakMethod(self._find_loop_tolerance)
        self.wait_session.find_loop_tolerance = (
            lambda start, end: method(start, end) if (method := find_tolerance()) is not None else None)
        self.wait_session.tolerance_edited.connect(self._save_tolerance)
        self.controller.click_changed.connect(self._save_click_settings)
        self.click_panel.bpm_edited.connect(self._refresh_click_grid)
        self.practice_journal.error_occurred.connect(lambda info: self.message_posted.emit(error_text(info)))
        self.wait_session.feedback_changed.connect(self._on_feedback_changed)
        self.wait_session.state_changed.connect(self._update_staff_live_input)
        self.midi.pedal_changed.connect(self._on_live_pedal_changed)
        self.midi.status_changed.connect(self._release_live_pedal_if_input_lost)
        self.wait_session.state_changed.connect(self._release_live_pedal_if_input_lost)
        self.score_view.attach_midi(self.midi)
        self.practice_panel.add_section(self.wait_panel)
        self.practice_panel.add_section(self.click_panel)
        self.audio_panel = AudioPanel()
        self.actions_panel = WorkActionsPanel()
        # El reproductor de la mezcla es el de la obra; las pruebas de la interfaz pasan un doble por mix_player_factory.
        self.mix = MixSection(self.controller if mix_player_factory is None else mix_player_factory(self), self)
        # Grabarse tocando (COMP-04): sin entrada de audio no hay tomas ni tira.
        self.takes_strip = TakesStrip()
        self.takes = None if audio_input is None else TakesSession(
            self.controller, audio_input, lambda: self.settings.input_latency_ms, camera_backend,
            lambda: self.settings.take_camera_id, self)
        if self.takes is not None:
            self.mix.panel.add_footer(self.takes_strip)
        self.stage_slots = StageSlots(self.stage, queue, self._play_along_track, self.work_title, self)
        self.note_choices = NoteChoiceController(
            self.stage.note_choice_options, self.stage_slots.part_of, self.stage.shown_viewers, queue,
            self.stage_slots.transcribe, self)
        self.song_viewers = SongViewers(self.stage, self.settings, self)
        if self.microphone is not None:
            self.song_viewers.attach_microphone(self.microphone, clock)
        self.multitrack = MultitrackSection(self.controller, self.mix, self.stage_slots, queue, self)
        self.multitrack.dock.set_takes_available(self.takes is not None)
        # La parte abierta desde la multipista (vacío: todas las partes en sus carriles).
        self.open_part_track = ""
        self.has_video = False
        # The video the work plays (its proxy, or the original without one); None for works without video.
        self.background_video: Path | None = None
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
        theme.palette_notifier.changed.connect(self.refresh_palette)

    def _play_along_track(self) -> str | None:
        """La pista de Yo toco (la parte del usuario en el escenario); None sin mezclador o sin pista elegida."""
        return self.mix.player.mix_state().your_part.track if self.mix.is_available() else None

    @staticmethod
    def _scrollable(panel: QWidget) -> QScrollArea:
        """El panel Obra tiene muchas secciones: con la ventana baja se desplaza en vez de ensanchar la ventana."""
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidget(panel)
        return area

    def _build_layout(self) -> None:
        panels = {"tracks": (self.mix.panel, lambda: translate("WorkView", "Tracks")),
                  "markers": (self.markers_panel, lambda: translate("WorkView", "Markers")),
                  "annotations": (self.annotations_panel, lambda: translate("WorkView", "Annotations")),
                  "loops": (self.loops_panel, lambda: translate("WorkView", "Loops")),
                  "practice": (self.practice_panel, lambda: translate("WorkView", "Practice")),
                  "audio": (self.audio_panel, lambda: translate("WorkView", "Audio")),
                  "work": (self.actions_panel, lambda: translate("WorkView", "Work"))}
        for key, icon_name, action_id in SIDEBAR_PAGES:
            page, title = panels[key]
            if key == "work":
                page = self._scrollable(page)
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
        transport.fine_tuning_requested.connect(controller.set_fine_tuning)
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
        controller.transpose_changed.connect(self.set_chord_sheet_transpose)
        controller.tuning_changed.connect(transport.set_fine_tuning)
        controller.tuning_changed.connect(self._save_tuning)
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
        self.score_view.analyze_chords_requested.connect(self.analyze_chords)
        self.score_view.chord_options_changed.connect(self.on_chord_options_chosen)
        self.strings.options_changed.connect(self.sync_chord_sheet_capo)
        self.strings.chords_requested.connect(self.analyze_chords)
        self.multitrack.view.section_rename_requested.connect(self.rename_section_at)
        self.multitrack.view.section_boundary_moved.connect(self.move_section_boundary)
        self.connect_harmony_ruler()
        self.timeline.seek_requested.connect(controller.seek)
        self.markers_panel.jump_requested.connect(controller.seek)
        self.markers_panel.add_requested.connect(self.add_marker_here)
        self.annotations_panel.jump_requested.connect(controller.seek)
        self.annotations_panel.add_requested.connect(self.add_annotation_here)
        self.multitrack.annotation_requested.connect(self._on_annotation_clicked)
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
        self.fingering_check.toggled.connect(self._on_fingering_toggled)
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
        source_section = self.actions_panel.lyrics_source
        source_section.search_requested.connect(self.search_lyrics_online)
        source_section.paste_requested.connect(self.paste_lyrics)
        source_section.file_requested.connect(self.open_lyrics_file)
        source_section.whisper_requested.connect(self.back_to_whisper)
        source_section.edit_requested.connect(self.edit_lyrics)
        self.score_actions = ScoreActions(self.runner, self.settings, self)
        self.score_actions.task_requested.connect(self.task_requested)
        self.score_actions.message_posted.connect(lambda text, _kind: self.message_posted.emit(text))
        toolbar_score = self.stage.roll_toolbar
        toolbar_score.score_view_requested.connect(self.view_score)
        toolbar_score.score_export_requested.connect(self.export_score)
        self.actions_panel.convert_requested.connect(self.convert_to_project)
        self.actions_panel.export_video_requested.connect(self.open_export_dialog)
        self.actions_panel.export_audio_requested.connect(self.open_audio_export_dialog)
        self.actions_panel.clean_audio_requested.connect(self.open_clean_audio_dialog)
        self.actions_panel.export_midi_requested.connect(self.export_midi)
        self.actions_panel.export_musicxml_requested.connect(self.export_musicxml)
        self.actions_panel.export_daw_requested.connect(self.export_dawproject)
        self.actions_panel.export_package_requested.connect(lambda: self.export_package())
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
        self._connect_takes()
        self._connect_practice_tools()
        self.mix.state_changed.connect(self.state_changed)
        self.mix.state_changed.connect(self._on_my_part_maybe_changed)
        self.mix.curation_changed.connect(self._on_curation_changed)
        self.multitrack.open_requested.connect(self.open_part)
        self.stage.all_parts_requested.connect(self.show_all_parts)
        self.multitrack.view.follow_chip.toggled.connect(lambda _checked: self.state_changed.emit())
        self.multitrack.transcribe_requested.connect(self.stage_slots.transcribe)
        self._connect_sidebar_panels()

    def _connect_sidebar_panels(self) -> None:
        """Los bloques de la barra lateral que piden cosas a la vista: las luces del teclado y el historial van en su
        lugar de la práctica, y los botones de Práctica y de Obra llegan a lo que ya hace cada acción."""
        self.practice_panel.add_section(self.wait_panel.lights_panel)
        self.practice_panel.add_section(self.click_panel.history_panel)
        self.click_panel.separate_requested.connect(self.separate_instruments)
        self.wait_panel.lights_panel.output_settings_requested.connect(self.settings_requested)
        self.actions_panel.analyze_chords_requested.connect(self.analyze_chords)
        self.actions_panel.find_sections_requested.connect(self.analyze_structure)
        self.actions_panel.chord_sheet_requested.connect(self.show_chord_sheet)
        self.sidebar.page_changed.connect(self._refresh_harmony_buttons)

    def _refresh_harmony_buttons(self) -> None:
        """"Leer los acordes" pasa a "Leer de nuevo" cuando la obra ya los tiene (se mira al mostrar el panel)."""
        self.actions_panel.set_has_chords(self.paths is not None and self.paths.chords_file.is_file())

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
            "fine_tuning_reset": lambda: controller.set_fine_tuning(DEFAULT_FINE_CENTS, DEFAULT_REFERENCE_HZ),
            "go_start": lambda: controller.seek(0.0),
            "go_end": lambda: controller.seek(max(0.0, controller.clock.duration - 0.1)),
            "toggle_mute": self.toggle_mute,
            "add_marker": self.add_marker_here,
            "add_annotation": self.add_annotation_here,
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
            "toggle_click": self.click_panel.toggle_click,
            "cycle_count_in": self.click_panel.cycle_count_in,
            "cycle_listening": self.cycle_listening_mode,
            "cycle_source": self.cycle_source,
            "toggle_compare": self.compare_check.toggle,
            "toggle_notes": self.notes_check.toggle,
            "toggle_fingering": self.fingering_check.toggle,
            "toggle_key_lights": self.wait_panel.toggle_lights,
            "toggle_wait_microphone": self.wait_panel.toggle_microphone,
            "toggle_my_voice": self.song_viewers.toggle_my_voice,
            "toggle_take_recording": self.toggle_take_recording,
            "toggle_spectrogram": self.spectrogram_check.toggle,
            "zoom_in": lambda: self.zoom(1),
            "zoom_out": lambda: self.zoom(-1),
            "reload_sources": lambda: self.reload_sources(force=True),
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
            "export_audio": self.open_audio_export_dialog,
            "clean_audio": self.open_clean_audio_dialog,
            "export_midi": self.export_midi,
            "export_dawproject": self.export_dawproject,
            "export_package": self.export_package,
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

    def escape(self) -> None:
        """Esc limpia la selección de notas; sin selección, sale de pantalla completa."""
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

    def _on_live_pedal_changed(self, event) -> None:
        """El pedal del teclado MIDI, en el indicador "Ped." de todos los teclados en pantalla."""
        for widget in self.stage.note_keyboards():
            widget.set_live_pedal(event.is_down)

    def _release_live_pedal_if_input_lost(self) -> None:
        """"Ped." no se queda prendido si se cierra o se pierde el puerto de entrada, o si termina el modo de espera."""
        if not self.midi.input_name() or not self.wait_session.is_enabled:
            for widget in self.stage.note_keyboards():
                widget.set_live_pedal(False)

    def _on_feedback_changed(self, pressed: dict, expected: dict) -> None:
        """Teclas tocadas (acierto o error) y las que esperan, en todos los teclados que encienden notas."""
        for widget in self.stage.note_keyboards():
            widget.set_feedback(pressed, expected)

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
            "toggle_fingering": self.fingering_check.isChecked(),
            "toggle_key_lights": self.wait_session.is_lighting,
            "toggle_wait_microphone": self.wait_session.input_source != INPUT_MIDI,
            "toggle_my_voice": self.song_viewers.is_my_voice_on(),
            "toggle_take_recording": self.takes is not None and self.takes.is_recording(),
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

    def _connect_takes(self) -> None:
        """La tira de tomas y su sesión: la tira pide, la sesión graba y el reproductor mezcla."""
        if self.takes is None:
            return
        takes, controller = self.takes, self.controller
        for strip in self._takes_strips():
            strip.record_requested.connect(self.request_take_recording)
            strip.mute_requested.connect(controller.set_track_muted)
            strip.solo_requested.connect(controller.set_track_solo)
            strip.volume_requested.connect(lambda term, percent: controller.set_track_gain(term, percent / 100))
            strip.pan_requested.connect(lambda term, percent: controller.set_track_pan(term, percent / 100))
            strip.camera_selected.connect(self._on_take_camera_selected)
            strip.rename_requested.connect(takes.rename)
            strip.delete_requested.connect(takes.delete)
            takes.takes_changed.connect(lambda strip=strip: strip.set_takes(takes.takes()))
            takes.recording_changed.connect(strip.set_recording)
            controller.mix_state_changed.connect(strip.apply_state)
        takes.recording_changed.connect(lambda _is_recording: self.state_changed.emit())
        takes.error_occurred.connect(self.message_posted)

    def _takes_strips(self) -> tuple[TakesStrip, ...]:
        """La tira de tomas del panel Pistas y la del mezclador acoplado: muestran las mismas tomas."""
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

    def toggle_take_recording(self) -> None:
        self.request_take_recording()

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
        self.controller.set_fine_tuning(self.settings.work_fine_cents(paths.root),
                                        self.settings.work_reference_hz(paths.root))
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
        self._open_takes(paths)
        self.multitrack.open_work(paths)
        self.open_part_track = self.view_settings.open_part_track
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
        self.strings.set_options(view.viewer_options, view.chord_capo)
        self.fingering.set_options(view.viewer_options)
        self.stage_slots.open_work(self.paths.root, view.stage_slots)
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
        self.view_settings.chord_capo = self.strings.capo
        self.view_settings.roll_mode = self.stage.roll_mode
        self.view_settings.is_notes_visible = self.notes_check.isChecked()
        self.view_settings.is_fingering_visible = self.fingering_check.isChecked()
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
        self.practice_journal.close()
        self.part_renderer.cancel()
        if self.takes is not None:
            self.takes.close_work()
        self.mix.close_work()
        self.multitrack.close_work()
        self.close_chord_sheet()
        self.close_lyrics_editor()
        self.note_choices.open_work(None)
        self._release_work_documents()
        self.paths = None
        self.work_document = {}
        self.background_video = None

    def _release_work_documents(self) -> None:
        """The markers and annotations of the closed work leave their panels, so nothing edits a work that is gone."""
        self.markers_panel.set_document(None)
        self.loops_panel.set_document(None)
        self.annotations_panel.set_document(None)
        for document in (self.markers, self.annotations):
            if document is not None:
                document.deleteLater()
        self.markers = None
        self.annotations = None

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
        self.wait_session.set_lights_enabled(False)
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
        self._refresh_click_grid()
        self.wait_session.apply_tolerance()

    def _open_practice(self, paths: WorkPaths) -> None:
        """El historial y los ajustes de práctica de la obra: el clic, la cuenta previa y la tolerancia por omisión."""
        self._click_inputs = None
        self.practice_journal.open(paths.practice_file)
        settings = self.practice_journal.settings()
        self.controller.set_click_settings(settings.click)
        self.wait_session.default_tolerance_ms = settings.tolerance_ms or DEFAULT_TOLERANCE_MS
        self.wait_session.apply_tolerance()

    def _refresh_click_grid(self) -> None:
        """Rehace la grilla del clic si cambió lo que la define: el tempo pedido, los compases marcados o el mapa de tempo."""
        if self.paths is None or self.markers is None:
            return
        downbeats = sorted(beat.time for beat in self.markers.data.downbeats)
        bpm = self.controller.click_settings().bpm
        inputs = (bpm, tuple(downbeats), self.controller.clock.duration)
        if inputs == self._click_inputs:
            return
        self._click_inputs = inputs
        tempo_paths = [self.paths.score_dir / f"{name}.tempo.json" for name in library.NOTE_SOURCES]
        try:
            grid = build_click_grid(bpm, downbeats, tempo_paths, self.controller.clock.duration)
        except CodedError as error:
            logger.warning("No se pudo armar la grilla del clic: %s", error)
            self.message_posted.emit(error_text(error.info))
            grid = None
        self.controller.set_click_grid(grid)

    def _find_loop_tolerance(self, start: float | None, end: float | None) -> int | None:
        if self.markers is None or start is None or end is None:
            return None
        loop = self.markers.find_loop(start, end)
        return None if loop is None else loop.tolerance_ms

    def _save_tolerance(self, milliseconds: int | None) -> None:
        """La persona cambió la tolerancia: se guarda en el loop guardado que está en uso o, si no hay, en los ajustes."""
        start, end = self.controller.loop_start, self.controller.loop_end
        loop = None if self.markers is None or start is None or end is None else self.markers.find_loop(start, end)
        if loop is not None:
            self.markers.set_loop_tolerance(loop.id, milliseconds)
            return
        self.wait_session.default_tolerance_ms = milliseconds or DEFAULT_TOLERANCE_MS
        self.practice_journal.save_tolerance(milliseconds)

    def _save_click_settings(self) -> None:
        settings = self.controller.click_settings()
        if settings != self.practice_journal.settings().click:
            self.practice_journal.save_click_settings(settings)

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
        self.stage.roll_toolbar.set_lookahead(seconds)
        self.view_settings.lookahead_seconds = clamp_lookahead(seconds)
        self._save_view_settings()

    # Multipista: todas las partes en sus carriles, o una abierta en su visor con la franja arriba.

    # Mezclador acoplado: abajo de la multipista, con su altura y si está maximizado en view.json.

    # Fuentes de notas.

    # Qué se escucha.

    # Trabajos y partitura.


