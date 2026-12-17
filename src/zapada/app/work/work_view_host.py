"""What the areas of the work view (the `work_<area>.py` mixins) use from the rest of `WorkView`.

Each mixin inherits from `WorkViewHost` only for the type checker (at run time it inherits from `object`), so what it
reads from another area or from the view itself is written here; `tests/test_work_view_contract.py` checks that no
mixin uses a member that is neither its own nor listed here, and that `WorkView` has every member."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from PySide6.QtCore import QTimer, SignalInstance
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QSlider, QSplitter, QVBoxLayout

if TYPE_CHECKING:
    from zapada.app.mixer.mix_view import MixSection
    from zapada.app.mixer.multitrack_section import MultitrackSection
    from zapada.app.player.controller import PlayerController
    from zapada.app.player.live_piano import LivePiano
    from zapada.app.player.live_voices import LiveVoices
    from zapada.app.player.midi_render import MidiRenderer
    from zapada.app.player.mpv_video import MpvVideoWidget
    from zapada.app.player.part_render import PartRenderer
    from zapada.app.player.transport import TransportBar
    from zapada.app.settings import AppSettings
    from zapada.app.tasks.jobs import Job, JobQueue
    from zapada.app.tasks.pipeline_runner import PipelineRunner
    from zapada.app.ui.controls import ChipButton, FittedComboBox
    from zapada.app.viewers.note_choice_options import NoteChoiceController
    from zapada.app.viewers.piano.falling_roll import FallingRollWidget
    from zapada.app.viewers.piano.hand_editing import HandEditor
    from zapada.app.viewers.piano.keyboard import KeyboardWidget
    from zapada.app.viewers.piano.piano_roll import PianoRollWidget
    from zapada.app.viewers.score.score_view import ScoreView
    from zapada.app.viewers.song_viewers import SongViewers
    from zapada.app.viewers.strings.string_viewer_controls import StringViewers
    from zapada.app.viewers.strings.tablature import TablatureWidget
    from zapada.app.viewers.winds.fingering_viewers import FingeringViewers
    from zapada.app.work.annotations_panel import AnnotationsPanel
    from zapada.app.work.export_panel import ExportPanel
    from zapada.app.work.markers_store import MarkersDocument
    from zapada.app.work.notes_statistics import NotesStatisticsBar
    from zapada.app.work.panels import AudioPanel, LoopsPanel, MarkersPanel, WorkActionsPanel
    from zapada.app.work.score_actions import ScoreActions
    from zapada.app.work.sidebar import Sidebar
    from zapada.app.work.singing_actions import SingingActions
    from zapada.app.work.stage import Stage
    from zapada.app.work.stage_slots import StageSlots
    from zapada.app.work.video_row import VideoRow
    from zapada.works.media import MediaKind
    from zapada.works.view_state import ViewSettings
    from zapada.works.work import WorkPaths


class WorkViewHost(Protocol):
    """The members of `WorkView` that more than one area uses."""

    # Signals of the view.
    message_posted: SignalInstance
    task_requested: SignalInstance
    work_converted: SignalInstance
    fullscreen_requested: SignalInstance
    state_changed: SignalInstance
    hands_changed: SignalInstance
    stages_changed: SignalInstance
    notice_posted: SignalInstance
    tuner_requested: SignalInstance

    # The open work.
    queue: JobQueue
    runner: PipelineRunner
    settings: AppSettings
    paths: WorkPaths | None
    work_document: dict
    work_kind: MediaKind | None
    is_quick: bool
    has_video: bool
    background_video: Path | None
    view_settings: ViewSettings
    markers: MarkersDocument | None
    _loop_range: tuple[float, float] | None
    _score_unreliable_reason: str | None

    # Player and its renderers.
    controller: PlayerController
    video: MpvVideoWidget
    live_piano: LivePiano
    live_voices: LiveVoices
    renderer: MidiRenderer
    part_renderer: PartRenderer
    export_renderer: PartRenderer
    transport: TransportBar

    # Stage, viewers and their bars.
    stage: Stage
    stage_slots: StageSlots
    note_choices: NoteChoiceController
    song_viewers: SongViewers
    roll: PianoRollWidget
    falling: FallingRollWidget
    generic_roll: PianoRollWidget
    tablature: TablatureWidget
    strings: StringViewers
    fingering: FingeringViewers
    keyboard: KeyboardWidget
    score_view: ScoreView
    statistics_bar: NotesStatisticsBar
    source_combo: FittedComboBox
    compare_check: ChipButton
    compare_combo: FittedComboBox
    notes_check: QAction
    fingering_check: ChipButton
    spectrogram_check: ChipButton
    spectrogram_slider: QSlider

    # Mixer, multitrack and sidebar panels.
    mix: MixSection
    multitrack: MultitrackSection
    sidebar: Sidebar
    markers_panel: MarkersPanel
    annotations_panel: AnnotationsPanel
    loops_panel: LoopsPanel
    audio_panel: AudioPanel
    actions_panel: WorkActionsPanel
    export_panel: ExportPanel
    score_actions: ScoreActions
    singing_actions: SingingActions
    _is_sung_switch_pending: bool

    # Layout of the view.
    work_area: QSplitter
    video_splitter: VideoRow
    center_layout: QVBoxLayout
    center_splitter: QSplitter
    split_save_timer: QTimer

    # Members of one area that another one uses.
    hand_editor: HandEditor
    tablature_instrument_id: str

    def work_title(self) -> str: ...
    def open_work(self, root: Path) -> None: ...
    def show_part(self, part: str) -> None: ...
    def set_keyboard_mode(self, mode: str, is_saved: bool = True) -> None: ...
    def _save_view_settings(self) -> None: ...
    def _repaint_visuals(self) -> None: ...
    def _is_awaiting_render_context(self) -> bool: ...
    def _explain_missing_audio(self) -> None: ...
    def _refresh_after_new_notes(self) -> None: ...
    def refresh_sung_offers(self) -> None: ...
    def reload_sources(self, is_forced: bool = False) -> None: ...
    def chosen_source(self) -> str: ...
    def detected_bar_starts(self) -> list[float]: ...
    def _shown_sources(self) -> list[str]: ...
    def refresh_statistics(self) -> None: ...
    def _apply_layers(self) -> None: ...
    def _rerender_current_mode(self) -> None: ...
    def _refresh_lyrics_language(self) -> None: ...
    def separate_instruments(self) -> None: ...
    def detect_beats(self) -> None: ...
    def _apply_work_layout(self) -> None: ...
    def refresh_click_grid_after_job(self, job: Job) -> None: ...
    def _refresh_solo_instrument(self) -> None: ...
    def export_score(self, extension: str) -> None: ...
    def open_part_score_export_dialog(self, viewer: str, score_format: str = ...) -> None: ...
    def reload_harmony_after_job(self, job: Job) -> None: ...
    def reload_lyrics_after_job(self, job: Job) -> None: ...
    def note_lyrics_job_ended(self, job: Job) -> None: ...
    def _update_measures(self) -> None: ...
    def show_chord_sheet(self) -> None: ...
