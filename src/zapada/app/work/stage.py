"""Center of the work view: the stage, up to 2 viewers (piano, staff, roll or tablature), each with its bar, and the
top row that the work view puts above it (`video_splitter`: the multitrack and the video side by side, `video_row.py`;
`work_splitter` holds the row and the stage, one above the other). The piano viewer has the
keyboard and the notes, which reorder by the notes view (scroll: keyboard and notes; falling: falling notes and
keyboard) and are shown or hidden separately. In full screen the transport and, as chosen, the viewers, a keyboard over
the keys of the video or a separate floating keyboard go over the video. With the mouse over the video a full screen
button appears in the corner."""
from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtWidgets import QFrame, QStackedWidget, QVBoxLayout, QWidget

from zapada.app.player.mpv_video import MpvVideoWidget
from zapada.app.settings import FULLSCREEN_KEYBOARD_CHOICES
from zapada.app.ui.bar_layout import BarLayout, Zone
from zapada.app.ui.controls import RestorePartButton
from zapada.app.ui.resize_handle import ThemedSplitter
from zapada.app.viewers.drums.drum_viewer import DrumWidget
from zapada.app.viewers.note_choice_options import NoteChoiceOptions
from zapada.app.viewers.notes_modes import NotesModeOptions, NotesModes
from zapada.app.viewers.part_split import FALLING_PART, KIT_WIDTH_PART, MAIN_PART, PartHandle, PartSplitScene
from zapada.app.viewers.percussion.percussion_viewer import PercussionWidget
from zapada.app.viewers.piano.falling_roll import FallingRollWidget
from zapada.app.viewers.piano.floating_keyboard import FloatingKeyboard
from zapada.app.viewers.piano.keyboard import KeyboardWidget, OverlayKeyboard, visual_palette
from zapada.app.viewers.piano.piano_roll import PianoRollWidget
from zapada.app.viewers.score.part_notation import PartNotation
from zapada.app.viewers.score.score_view import ScoreView
from zapada.app.viewers.scrolling_scene import ScrollingCanvas
from zapada.app.viewers.song_viewer_options import (
    DrumOptions,
    KaraokeOptions,
    StaffPitchOptions,
    VoiceOptions,
    ZoomOptions,
)
from zapada.app.viewers.strings.string_viewer_controls import StringViewers
from zapada.app.viewers.strings.tablature import TablatureWidget
from zapada.app.viewers.viewer_catalog import (
    BASS_VIEWER,
    BOWED_VIEWER,
    DRUM_VIEWER,
    GUITAR_VIEWER,
    KARAOKE_VIEWER,
    PERCUSSION_VIEWER,
    PIANO_VIEWER,
    ROLL_VIEWER,
    STAFF_VIEWER,
    TABLATURE_VIEWER,
    UKULELE_VIEWER,
    VOICE_VIEWER,
)
from zapada.app.viewers.viewer_engine import RollLaneScene
from zapada.app.viewers.voice.karaoke import KaraokeWidget
from zapada.app.viewers.voice.voice_panel import VoicePanel
from zapada.app.viewers.winds.fingering_lines import BANDONEON_VIEWER, BUTTON_ACCORDION_VIEWER
from zapada.app.viewers.winds.fingering_viewers import FingeringViewers
from zapada.app.work.notes_statistics import NotesStatisticsBar
from zapada.app.work.stage_bars import (
    AnticipationControl,
    EmptyPartNotice,
    PianoPartsOptions,
    RollControls,
    ScoreMenuButton,
    SelectionBar,
    SpectrogramNotice,
    TablatureOptions,
    UpcomingChip,
    ViewerBar,
)
from zapada.app.work.video_frame import KeyboardStrip, VideoFrame, overlay_keyboard_band
from zapada.app.work.video_row import QWIDGET_MAX_SIZE, VideoRow
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.keyboard_geometry import ManualAlignment, VideoRect, fit_video_rect
from zapada.works.view_state import (
    DEFAULT_PARTS_VISIBLE,
    DEFAULT_ROLL_MODE,
    DEFAULT_SPLIT_SIZES,
    DEFAULT_STAGE_SLOTS,
    DRUM_KIT_WIDTH_SHARE,
    FALLING_PART_SUFFIX,
    NOTES_OWN,
    NOTES_VIEWERS,
    PART_SHARE_TOP_ROW,
    PART_SHARE_VIDEO_WIDTH,
    STAGE_SIZE_COUNT,
    VIEWERS,
    StageSlot,
)

# Parts of the stage that are shown or hidden: the video and, inside the piano viewer, the keyboard and the notes.
STAGE_PARTS = ("video", "keyboard", "roll")
# The parts of the piano viewer, shown or hidden separately.
PIANO_PARTS = ("keyboard", "roll")
PIANO_PART_ORDER = {"scroll": ("keyboard", "roll"), "falling": ("roll", "keyboard")}
# Relative heights [top row, viewers, first and second part of the piano]: the multitrack and the video on top, keyboard
# of 104 and notes of 300 below.
DEFAULT_SIZES = {"scroll": [270, 404, 104, 300], "falling": [260, 404, 300, 104]}
# The most the top row takes of the height it shares with the viewers while the work remembers no share of its own: the
# viewers below keep the larger part (the default sizes give the row exactly this much).
MAX_DEFAULT_TOP_ROW_SHARE = 0.4
SPLIT_REFERENCE_HEIGHT = 1000
DEFAULT_FRAME_SIZE = (1920, 1080)
# Where the keyboard goes in full screen, in the order of the settings choices.
KEYBOARD_HIDDEN, KEYBOARD_OVER_VIDEO, KEYBOARD_FLOATING, KEYBOARD_BELOW = FULLSCREEN_KEYBOARD_CHOICES


# Viewers without notes coming of their own to hide (the staff reads the score; the karaoke, the lyrics).
NO_UPCOMING_VIEWERS = frozenset({STAFF_VIEWER, KARAOKE_VIEWER})
# Viewers that do not draw the notes coming on the instrument: they can announce them with a cue.
CUE_VIEWERS = (PIANO_VIEWER, GUITAR_VIEWER, BASS_VIEWER, UKULELE_VIEWER, BOWED_VIEWER, BANDONEON_VIEWER,
               BUTTON_ACCORDION_VIEWER, DRUM_VIEWER, PERCUSSION_VIEWER, VOICE_VIEWER)


class ViewerPane(QFrame):
    """A viewer of the stage: its bar on top and its body (the widget of the viewer) below."""

    def __init__(self, viewer: str, body: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.viewer = viewer
        self.bar = ViewerBar()
        self.body = body
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.bar)
        layout.addWidget(body, 1)
        self.part_handle = PartHandle(body) if isinstance(body, PartSplitScene) else None
        self.empty_notice = EmptyPartNotice(self, body)
        self.notation: QWidget | None = None

    def add_notation(self, notation: QWidget) -> None:
        """The score of the part, shown in the body's place when the viewer's notes control asks for it."""
        self.notation = notation
        notation.hide()
        self.layout().addWidget(notation, 1)

    def show_notation(self, is_shown: bool) -> None:
        if self.notation is None or self.notation.isVisibleTo(self) == is_shown:
            return
        self.body.setVisible(not is_shown)
        self.notation.setVisible(is_shown)

    def is_notation_shown(self) -> bool:
        return self.notation is not None and self.notation.isVisibleTo(self)

    def resizeEvent(self, event) -> None:
        """Automatic picks the layout of the bar for the size of the whole viewer (it does not change with the
        layout, so there is no loop)."""
        super().resizeEvent(event)
        self.bar.fit_viewer(self.width(), self.height())


class Stage(QWidget):
    """The stage: below the top row (multitrack and video), up to 2 viewers, each with its bar. The viewers are piano
    (keyboard with the roll or the falling notes), staff, roll, tablature, the string and
    fingering ones, drums, voice and karaoke; each one has a single pane, ordered and shown
    by the slots (`slots`). Inside the piano, the keyboard and the notes are shown or hidden separately
    (`visible_parts`). Which part each slot shows is decided by the work view; the stage only shows it and tells what
    the person asks for."""

    parts_changed = Signal()
    floating_geometry_changed = Signal(object)
    close_requested = Signal(str)
    part_toggle_requested = Signal(str)
    viewer_close_requested = Signal(str)
    part_menu_requested = Signal(str)
    viewer_menu_requested = Signal(str)
    part_source_requested = Signal(str, str)
    part_sound_requested = Signal(str)
    bar_layout_requested = Signal(str)
    upcoming_toggled = Signal(bool)
    anticipation_chosen = Signal(str)
    back_to_my_part_requested = Signal(str)
    transcribe_requested = Signal(str)
    split_requested = Signal()
    split_moved = Signal()
    layout_changed = Signal()
    all_parts_requested = Signal()
    part_score_export_requested = Signal(str)
    viewer_restore_requested = Signal()
    # The pointer described a note of a roll: its first time hint is no longer needed.
    roll_note_hovered = Signal()

    def __init__(self, video: MpvVideoWidget, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.clock = clock
        self.video = video
        self.video_frame = VideoFrame(self.video)
        self.keyboard_strip = KeyboardStrip(clock)
        self.keyboard = self.keyboard_strip.keyboard
        self.roll_controls = RollControls(self)
        self.roll = PianoRollWidget(clock)
        self.falling = FallingRollWidget(clock)
        self.falling.set_palette(visual_palette())
        self.score_view = ScoreView(clock)
        self.generic_roll = PianoRollWidget(clock)
        self.tablature = TablatureWidget(clock)
        self.drums = DrumWidget(clock)
        self.percussion = PercussionWidget(clock)
        # The score of the drums and of the percussion, the Score drawing of their notes control.
        self.notations = {DRUM_VIEWER: PartNotation(clock), PERCUSSION_VIEWER: PartNotation(clock)}
        self.notation_layouts = {DRUM_VIEWER: "", PERCUSSION_VIEWER: ""}
        self.voice_panel = VoicePanel(clock)
        self.voice = self.voice_panel.voice
        self.voice_karaoke = self.voice_panel.karaoke
        self.karaoke = KaraokeWidget(clock)
        self.roll_widgets = {"scroll": self.roll, "falling": self.falling}
        self.statistics_bar = NotesStatisticsBar()
        self.roll_stack = QStackedWidget()
        self.roll_stack.addWidget(self.roll)
        self.roll_stack.addWidget(self.falling)
        self.spectrogram_notice = SpectrogramNotice(self.roll_stack)
        self.selection_bar = SelectionBar(self.roll_stack)
        self.roll_stack.currentChanged.connect(lambda _index: self._raise_roll_overlays())
        self.roll_part = QWidget()
        roll_layout = QVBoxLayout(self.roll_part)
        roll_layout.setContentsMargins(0, 0, 0, 0)
        roll_layout.setSpacing(0)
        roll_layout.addWidget(self.roll_stack, 1)
        roll_layout.addWidget(self.statistics_bar)
        # The video itself draws it in its pass; coordinates of video_frame, where the video takes everything.
        self.overlay_keyboard = OverlayKeyboard(clock, self.video)
        self.overlay_keyboard.set_palette(visual_palette())
        self.video.overlays.append(self.overlay_keyboard)
        self.floating_keyboard = FloatingKeyboard(clock, visual_palette(), self.video_frame)
        self.floating_keyboard.hide()
        self.floating_keyboard.reset_requested.connect(self.reset_floating_geometry)
        self.floating_keyboard.geometry_committed.connect(self._on_floating_committed)
        self.video_frame.close_requested.connect(lambda: self.close_requested.emit("video"))
        self.piano_splitter = ThemedSplitter(Qt.Orientation.Vertical)
        self._piano_widgets = {"keyboard": self.keyboard_strip, "roll": self.roll_part}
        for name in PIANO_PART_ORDER["scroll"]:
            self.piano_splitter.addWidget(self._piano_widgets[name])
        # The strip to show a viewer again goes outside the splitters (their saved heights do not change). The video
        # comes back with the header toggle and the Viewer menu; the keyboard and the notes are not closed: each is a
        # toggle of the piano viewer bar.
        self.viewer_restore_button = RestorePartButton(lambda: self.tr("Show a viewer"), "choose_viewer")
        self.viewer_restore_button.clicked.connect(self.viewer_restore_requested)
        self.piano_parts_options = PianoPartsOptions()
        self.piano_parts_options.part_clicked.connect(self._on_piano_part_clicked)
        self.roll_options = ZoomOptions()
        self.percussion_options = ZoomOptions()
        self.tablature_options = TablatureOptions()
        self.drum_options = DrumOptions()
        self.voice_options = VoiceOptions()
        self.karaoke_options = KaraokeOptions()
        self.staff_pitch_options = StaffPitchOptions()
        # Family viewers, each with its options in the bar: the string ones (guitar, bass, ukulele and bowed), the
        # fingering ones (keys, valves, slide, harmonica and bandoneon) and drums, voice and karaoke (and Written or
        # Concert pitch on the staff).
        self.strings = StringViewers(clock, self)
        self.fingering = FingeringViewers(clock, self)
        self.song_canvases = {DRUM_VIEWER: self.drums, PERCUSSION_VIEWER: self.percussion, VOICE_VIEWER: self.voice,
                              KARAOKE_VIEWER: self.karaoke}
        song_option_widgets = {DRUM_VIEWER: self.drum_options, VOICE_VIEWER: self.voice_options,
                               KARAOKE_VIEWER: self.karaoke_options, STAFF_VIEWER: self.staff_pitch_options}
        bodies = {PIANO_VIEWER: self.piano_splitter, STAFF_VIEWER: self.score_view, ROLL_VIEWER: self.generic_roll,
                  TABLATURE_VIEWER: self.tablature, **self.strings.canvases, **self.fingering.canvases,
                  **self.song_canvases, VOICE_VIEWER: self.voice_panel}
        self.panes = {viewer: ViewerPane(viewer, bodies[viewer]) for viewer in VIEWERS}
        self.panes[ROLL_VIEWER].bar.add_options(self.roll_options, Zone.VIEW)
        self.panes[PERCUSSION_VIEWER].bar.add_options(self.percussion_options, Zone.VIEW)
        for viewer, notation in self.notations.items():
            self.panes[viewer].add_notation(notation)
        piano_bar = self.panes[PIANO_VIEWER].bar
        piano_bar.add_options(self.piano_parts_options, Zone.SHOW)
        for zone, control in self.roll_controls.zone_controls():
            piano_bar.add_control(zone, control)
        self.roll_controls.bounds_widget = self.panes[PIANO_VIEWER]
        for zone, control in self.score_view.bar_controls:
            self.panes[STAFF_VIEWER].bar.add_control(zone, control)
        # The score of the work (view and export) is reached from the staff, not from the piano.
        self.score_button = ScoreMenuButton()
        self.panes[STAFF_VIEWER].bar.add_control(Zone.SETTINGS, self.score_button)
        self.panes[TABLATURE_VIEWER].bar.add_options(self.tablature_options)
        for viewer, options in {**self.strings.option_widgets, **self.fingering.option_widgets,
                                **song_option_widgets}.items():
            self.panes[viewer].bar.add_options(options)
        # Notes: the own representation or the piano roll in Scroll or Falling, in the viewers with pitches.
        notes_canvases = {viewer: bodies[viewer] for viewer in NOTES_VIEWERS}
        notes_canvases[VOICE_VIEWER] = self.voice
        self.notes_options = {viewer: NotesModeOptions(viewer) for viewer in NOTES_VIEWERS}
        for viewer, options in self.notes_options.items():
            self.panes[viewer].bar.add_options(options, Zone.VIEW)
        self.notes_modes = NotesModes(self.notes_options, notes_canvases, self)
        self.notes_modes.mode_applied.connect(lambda viewer, _mode: self._refresh_notation(viewer))
        # The percussion has no pitches for a roll: its notes control offers Lanes and Score only.
        self.percussion_notes = NotesModeOptions(PERCUSSION_VIEWER)
        self.panes[PERCUSSION_VIEWER].bar.add_options(self.percussion_notes, Zone.VIEW)
        # The ukulele's Strum or Tab is part of its notes control; the string viewers keep the choice.
        self.notes_options[UKULELE_VIEWER].variant_chosen.connect(
            lambda lane: self.strings.choose_lane(UKULELE_VIEWER, lane))
        self.strings.lane_applied.connect(lambda viewer, lane: self.notes_options[viewer].show_variant(lane))
        self.roll_canvases = tuple(notes_canvases[viewer] for viewer in NOTES_VIEWERS
                                   if isinstance(notes_canvases[viewer], RollLaneScene))
        for canvas in self.roll_canvases:
            if isinstance(canvas, ScrollingCanvas):
                canvas.note_hovered.connect(self.roll_note_hovered)
        # Sensitivity and Engine of the part, after the own options of each viewer; the karaoke shows no
        # notes.
        self.note_choice_options = {viewer: NoteChoiceOptions() for viewer in VIEWERS if viewer != KARAOKE_VIEWER}
        for viewer, options in self.note_choice_options.items():
            self.panes[viewer].bar.add_options(options, Zone.TRANSCRIPTION)
        # Upcoming notes in every viewer with notes, and the anticipation cue in those that do not show them coming.
        self.upcoming_chips = {viewer: UpcomingChip() for viewer in VIEWERS if viewer not in NO_UPCOMING_VIEWERS}
        for viewer, chip in self.upcoming_chips.items():
            self.panes[viewer].bar.add_control(Zone.SHOW, chip)
            chip.clicked.connect(self.upcoming_toggled)
        self.anticipation_controls = {viewer: AnticipationControl() for viewer in CUE_VIEWERS}
        for viewer, control in self.anticipation_controls.items():
            self.panes[viewer].bar.add_control(Zone.SETTINGS, control)
            control.selected.connect(self.anticipation_chosen)
        for viewer, pane in self.panes.items():
            pane.bar.part_requested.connect(lambda name=viewer: self.part_menu_requested.emit(name))
            pane.bar.viewer_requested.connect(lambda name=viewer: self.viewer_menu_requested.emit(name))
            pane.bar.source_requested.connect(
                lambda source, name=viewer: self.part_source_requested.emit(name, source))
            pane.bar.sound_requested.connect(lambda name=viewer: self.part_sound_requested.emit(name))
            pane.bar.layout_setting_requested.connect(self.bar_layout_requested)
            pane.bar.back_requested.connect(lambda name=viewer: self.back_to_my_part_requested.emit(name))
            pane.empty_notice.transcribe_requested.connect(lambda name=viewer: self.transcribe_requested.emit(name))
            pane.bar.split_requested.connect(self.split_requested)
            pane.bar.close_requested.connect(lambda name=viewer: self.viewer_close_requested.emit(name))
            pane.bar.all_parts_requested.connect(self.all_parts_requested)
            pane.bar.score_export_requested.connect(
                lambda name=viewer: self.part_score_export_requested.emit(name))
        self.viewer_splitter = ThemedSplitter(Qt.Orientation.Vertical)
        for viewer in VIEWERS:
            self.viewer_splitter.addWidget(self.panes[viewer])
        self.viewer_splitter.splitterMoved.connect(lambda _position, _index: self.split_moved.emit())
        # The top row: the multitrack (added by the work view) and the video side by side; the video width is the one
        # the work remembers (`part_shares["video-width"]`). Above the stage, in a splitter whose boundary the work
        # remembers as well (`part_shares["top-row"]`).
        self.video_splitter = VideoRow(self.video_frame)
        self.work_splitter = ThemedSplitter(Qt.Orientation.Vertical)
        self.work_splitter.addWidget(self.video_splitter)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.viewer_splitter, 1)
        layout.addWidget(self.viewer_restore_button)
        self.is_video_collapsed = False
        self.is_awaiting_render_context = False
        self.is_viewer_overlay = False
        self.roll_mode = DEFAULT_ROLL_MODE
        self.visible_parts = {part: DEFAULT_PARTS_VISIBLE[part] for part in STAGE_PARTS}
        self.slots: tuple[StageSlot, ...] = DEFAULT_STAGE_SLOTS
        self.is_fullscreen = False
        self.fullscreen_keyboard = KEYBOARD_OVER_VIDEO
        self.frame_size = DEFAULT_FRAME_SIZE
        self.video_frame.resized.connect(self.update_video_rect)
        self.part_shares: dict[str, float] = {}
        self.video_splitter.width_share_changed.connect(self._on_video_width_changed)
        self.work_splitter.splitterMoved.connect(self._on_work_split_moved)
        self.work_splitter.handle_reset_requested.connect(self._reset_work_split)
        self.piano_splitter.splitterMoved.connect(self._on_piano_split_moved)
        self.piano_splitter.handle_reset_requested.connect(self._reset_piano_split)
        self.viewer_splitter.handle_reset_requested.connect(self._reset_viewer_split)
        self.voice_panel.splitterMoved.connect(lambda _position, _index: self.layout_changed.emit())
        self.voice_panel.handle_reset_requested.connect(self._reset_voice_split)
        for pane in self.panes.values():
            if pane.part_handle is not None:
                pane.part_handle.shares_changed.connect(lambda name=pane.viewer: self._on_canvas_shares_changed(name))
        self.apply_sizes(DEFAULT_SIZES["scroll"])
        self._apply_visibility()

    def sizeHint(self) -> QSize:
        """The stage asks only for its minimum height: it takes the rest by stretch, so the strip of the multitrack
        (which asks for the height of all its lanes) does not shrink when there is room."""
        hint = super().sizeHint()
        hint.setHeight(self.minimumSizeHint().height())
        return hint
    def visual_widgets(self) -> tuple:
        return (self.keyboard, self.falling, self.overlay_keyboard)

    def note_keyboards(self) -> tuple[KeyboardWidget, ...]:
        """Keyboards that light notes and pedal (the floating one goes full or, if asked, aligned with the video)."""
        return (self.keyboard, self.overlay_keyboard, self.floating_keyboard.keyboard)

    def set_floating_geometry(self, geometry: tuple[float, float, float, float] | None) -> None:
        self.video_frame.floating_geometry = geometry
        self.video_frame.place_overlays()

    def reset_floating_geometry(self) -> None:
        self.set_floating_geometry(None)
        self.floating_geometry_changed.emit(None)

    def _on_floating_committed(self, geometry: tuple) -> None:
        self.video_frame.floating_geometry = geometry
        self.floating_geometry_changed.emit(geometry)

    def set_frame_size(self, frame_size: tuple[int, int] | None) -> None:
        """Size of the video frame, to know where it shows inside the widget; without data, the default."""
        if frame_size and frame_size[0] > 0 and frame_size[1] > 0:
            self.frame_size = frame_size
        else:
            self.frame_size = DEFAULT_FRAME_SIZE
        self.video_splitter.set_aspect_ratio(*self.frame_size)
        self.update_video_rect()

    def set_keyboard_mode(self, mode: str) -> None:
        for widget in (self.keyboard, self.falling):
            widget.set_geometry_mode(mode)
        self.keyboard_strip.set_mode(mode)

    def set_manual_alignment(self, alignment: ManualAlignment | None) -> None:
        for widget in self.visual_widgets():
            widget.set_manual_alignment(alignment)

    def set_measure_times(self, times) -> None:
        """The start of each bar of the work: the drum and percussion rulers and the bar grid of every roll."""
        self.drums.set_measure_times(times)
        self.percussion.set_measure_times(times)
        for canvas in self.roll_canvases:
            canvas.set_measure_times(times)

    def set_roll_help(self, is_shown: bool) -> None:
        """Shows or hides the first time hint of every roll (how to read the blocks)."""
        for canvas in self.roll_canvases:
            canvas.set_roll_help(is_shown)

    def set_roll_mode(self, mode: str) -> None:
        """Reorders the keyboard and the notes inside the piano viewer and restores the sizes of that mode."""
        if mode == self.roll_mode and self.roll_stack.currentWidget() is self.roll_widgets[mode]:
            return
        self.roll_mode = mode
        self.roll_stack.setCurrentWidget(self.roll_widgets[mode])
        self.roll_controls.set_view_mode(mode)
        for position, name in enumerate(PIANO_PART_ORDER[mode]):
            self.piano_splitter.insertWidget(position, self._piano_widgets[name])
        self.update_video_rect()

    def show_upcoming_state(self, is_shown: bool, cue: str) -> None:
        """The Upcoming toggles and the Anticipation choices of every bar, without emitting."""
        for chip in self.upcoming_chips.values():
            chip.setChecked(is_shown)
        for control in self.anticipation_controls.values():
            control.set_current(cue)
            control.setEnabled(is_shown)

    def set_bar_layout(self, setting: BarLayout | str) -> None:
        """Automatic or a fixed layout for the bars of every viewer."""
        for pane in self.panes.values():
            pane.bar.set_layout_setting(setting)
            pane.bar.fit_viewer(pane.width(), pane.height())

    def _on_piano_part_clicked(self, part: str) -> None:
        """A toggle of the piano viewer bar: the view decides (the last part cannot go) and the toggles show the
        result."""
        self.part_toggle_requested.emit(part)
        self.piano_parts_options.sync(self.visible_parts)

    # Viewers: which slot shows each one.

    def set_slots(self, slots: tuple[StageSlot, ...]) -> None:
        """The viewers of the stage from top to bottom (0, 1 or 2)."""
        self.slots = tuple(slots)
        if PIANO_VIEWER in self.shown_viewers() and not any(self.visible_parts[part] for part in PIANO_PARTS):
            # The piano comes back to the stage with the keyboard and the notes (it left when both were hidden).
            self.visible_parts.update({part: True for part in PIANO_PARTS})
        for position, slot in enumerate(self.slots):
            self.viewer_splitter.insertWidget(position, self.panes[slot.viewer])
        is_split = len(self.slots) > 1
        for pane in self.panes.values():
            pane.bar.set_split(is_split)
            pane.bar.close_button.setVisible(True)
        self._apply_visibility()
        self.parts_changed.emit()

    def shown_viewers(self) -> tuple[str, ...]:
        return tuple(slot.viewer for slot in self.slots)

    def set_notation_layout(self, viewer: str, layout: str) -> None:
        """The drawing the drums or the percussion keep (`lanes`, `staff`, `score`): with `score` and their own
        notes (not the roll), the pane shows the score of the part instead of the canvas."""
        self.notation_layouts[viewer] = layout
        self._refresh_notation(viewer)

    def _refresh_notation(self, viewer: str) -> None:
        if viewer not in self.notations:
            return
        is_own = viewer != DRUM_VIEWER or self.notes_modes.mode(DRUM_VIEWER) == NOTES_OWN
        is_shown = self.notation_layouts[viewer] == "score" and is_own
        self.panes[viewer].show_notation(is_shown)
        if viewer == DRUM_VIEWER:
            self.drum_options.set_score_shown(is_shown)

    def zoom_viewer(self, viewer: str, direction: int) -> None:
        """The zoom buttons of the drums or the percussion: the score when it is shown, otherwise the hits in time."""
        if self.panes[viewer].is_notation_shown():
            self.notations[viewer].score.change_zoom(direction)
        else:
            self.song_canvases[viewer].zoom(direction)

    def is_notation_shown(self, viewer: str) -> bool:
        return viewer in self.notations and self.is_viewer_shown(viewer) and self.panes[viewer].is_notation_shown()

    def is_viewer_shown(self, viewer: str) -> bool:
        """The viewer is on the stage and shows (in full screen with the viewers over the video, those of the slots;
        without them, only the keyboard if it goes below)."""
        if self.is_fullscreen and not self.is_viewer_overlay:
            return viewer == PIANO_VIEWER and self.fullscreen_keyboard == KEYBOARD_BELOW
        return viewer in self.shown_viewers()

    def split_sizes(self) -> tuple[int, int] | None:
        """The heights of the 2 viewers when the stage is split; None if it is not."""
        if len(self.slots) < 2:
            return None
        sizes = dict(zip(VIEWERS, self._viewer_sizes(), strict=False))
        return sizes[self.slots[0].viewer], sizes[self.slots[1].viewer]

    def apply_split_sizes(self, split: tuple[int, int]) -> None:
        if len(self.slots) < 2:
            return
        # A hidden splitter has no real heights (only what is left from its last layout, which the minimums of the
        # panes distort): a reference one is split and Qt scales it when shown.
        total = sum(self._viewer_sizes()) if self.viewer_splitter.isVisible() else 0
        total = total or SPLIT_REFERENCE_HEIGHT
        first = round(total * split[0] / max(1, sum(split)))
        sizes = {self.slots[0].viewer: first, self.slots[1].viewer: total - first}
        self.viewer_splitter.setSizes([sizes.get(self.viewer_splitter.widget(index).viewer, 0)
                                       for index in range(self.viewer_splitter.count())])

    def _viewer_sizes(self) -> list[int]:
        """Heights of the panes in the order of VIEWERS (the splitter has them in the order of the slots)."""
        by_viewer = {self.viewer_splitter.widget(index).viewer: size
                     for index, size in enumerate(self.viewer_splitter.sizes())}
        return [by_viewer[viewer] for viewer in VIEWERS]

    # Heights: video and viewers, and inside the piano the keyboard and the notes.

    def sizes_to_save(self, saved: list[int]) -> list[int]:
        """[top row, viewers below it, first and second part of the piano in the order of the mode]: the ones shown now
        and, for the hidden ones, the saved ones (or the defaults), so they get their height back when shown again."""
        sizes = list(saved) if len(saved) == STAGE_SIZE_COUNT else list(DEFAULT_SIZES[self.roll_mode])
        top_size, viewers_size = self._work_split_sizes()
        is_row_capped = self.video_splitter.maximumHeight() < QWIDGET_MAX_SIZE
        if top_size > 0 and viewers_size > 0 and not is_row_capped:
            sizes[0], sizes[1] = top_size, viewers_size
        for position, (name,
                       size) in enumerate(zip(PIANO_PART_ORDER[self.roll_mode], self.piano_splitter.sizes(),
                                              strict=False)):
            if self.is_part_shown(name) and size > 0:
                sizes[2 + position] = size
        return sizes

    def refresh_palette(self) -> None:
        """The data palette changed: the keyboard, the falling notes and the full screen keyboards take the colors of
        the theme again (the change invalidates their drawing caches)."""
        for widget in (self.keyboard, self.falling, self.overlay_keyboard, self.floating_keyboard.keyboard):
            widget.set_palette(visual_palette())
        self.update()

    def apply_sizes(self, sizes: list[int]) -> None:
        """Sets the heights (the app's), except those of the boundaries this work remembers (`part_shares`). Without a
        share of its own the top row takes at most `MAX_DEFAULT_TOP_ROW_SHARE` of its height with the viewers."""
        sizes = list(sizes if len(sizes) == STAGE_SIZE_COUNT else DEFAULT_SIZES[self.roll_mode])
        top_share = self.part_shares.get(PART_SHARE_TOP_ROW)
        if top_share is None:
            top_share = min(MAX_DEFAULT_TOP_ROW_SHARE, sizes[0] / max(1, sizes[0] + sizes[1]))
        sizes[:2] = self._divide(sizes[0] + sizes[1], top_share)
        cap = self.video_splitter.maximumHeight()
        if cap < QWIDGET_MAX_SIZE:
            sizes[:2] = [cap, max(0, sizes[0] + sizes[1] - cap)]
        piano_share = self.part_shares.get(PIANO_VIEWER)
        if piano_share is not None:
            keyboard, notes = self._divide(sizes[2] + sizes[3], piano_share)
            sizes[2:] = [keyboard, notes] if PIANO_PART_ORDER[self.roll_mode][0] == "keyboard" else [notes, keyboard]
        self.work_splitter.setSizes(sizes[:2])
        self.piano_splitter.setSizes(sizes[2:])

    @staticmethod
    def _divide(total: int, first_share: float) -> list[int]:
        first = round(total * first_share)
        return [first, total - first]

    # Boundaries the person moved: remembered per work (`part_shares`, see `works.view_state`) and given back on open.

    def set_part_shares(self, shares: Mapping[str, float]) -> None:
        """The boundaries a work remembers: the viewers' parts take theirs and the voice panel its split, the video
        its width in the top row; the top row and the piano take theirs in the next `apply_sizes`."""
        self.part_shares = dict(shares)
        self.video_splitter.set_width_share(self.part_shares.get(PART_SHARE_VIDEO_WIDTH))
        self.voice_panel.set_roll_share(self.part_shares.get(VOICE_VIEWER))
        for viewer, pane in self.panes.items():
            if pane.part_handle is not None:
                pane.body.set_part_shares({spot: self.part_shares[key] for spot, key in self._spot_keys(viewer).items()
                                           if key in self.part_shares})

    def part_shares_to_save(self) -> dict[str, float]:
        """What the person moved, to write in view.json."""
        shares = dict(self.part_shares)
        voice_share = self.voice_panel.chosen_roll_share
        if voice_share is not None:
            shares[VOICE_VIEWER] = voice_share
        return shares

    @staticmethod
    def _spot_keys(viewer: str) -> dict[str, str]:
        """The key in `part_shares` of each boundary a viewer draws itself."""
        keys = {MAIN_PART: viewer, FALLING_PART: viewer + FALLING_PART_SUFFIX}
        if viewer == DRUM_VIEWER:
            keys = {FALLING_PART: viewer + FALLING_PART_SUFFIX, KIT_WIDTH_PART: DRUM_KIT_WIDTH_SHARE}
        return keys

    def _on_canvas_shares_changed(self, viewer: str) -> None:
        """A part handle of a viewer was released or reset: its shares replace the ones remembered."""
        keys = self._spot_keys(viewer)
        for key in keys.values():
            self.part_shares.pop(key, None)
        for spot, share in self.panes[viewer].body.part_shares.items():
            if spot in keys:
                self.part_shares[keys[spot]] = share
        self.layout_changed.emit()

    def _work_split_sizes(self) -> tuple[int, int]:
        """Heights of the top row and of the viewers below it (0 for the viewers while they are hidden or the work
        view has not docked the stage)."""
        sizes = self.work_splitter.sizes()
        return sizes[0], sum(sizes[1:])

    def _on_work_split_moved(self) -> None:
        """The boundary between the top row and the viewers: remembered only with the video beside the multitrack,
        the only case where the person sets the row's height (without the video it is the height of the strip)."""
        top_size, viewers_size = self._work_split_sizes()
        if self.video_splitter.is_beside() and top_size > 0 and viewers_size > 0:
            self.part_shares[PART_SHARE_TOP_ROW] = top_size / (top_size + viewers_size)
        self.update_video_rect()
        self.layout_changed.emit()

    def _on_video_width_changed(self) -> None:
        share = self.video_splitter.width_share
        if share is None:
            self.part_shares.pop(PART_SHARE_VIDEO_WIDTH, None)
        else:
            self.part_shares[PART_SHARE_VIDEO_WIDTH] = share
        self.update_video_rect()
        self.layout_changed.emit()

    def _on_piano_split_moved(self) -> None:
        sizes = dict(zip(PIANO_PART_ORDER[self.roll_mode], self.piano_splitter.sizes(), strict=False))
        if all(self.is_part_shown(name) for name in PIANO_PARTS) and all(size > 0 for size in sizes.values()):
            self.part_shares[PIANO_VIEWER] = sizes["keyboard"] / (sizes["keyboard"] + sizes["roll"])
        self.update_video_rect()
        self.layout_changed.emit()

    def _reset_work_split(self, _index: int) -> None:
        """Double click on the handle under the top row: back to the default proportion of the row and the
        viewers."""
        self.part_shares.pop(PART_SHARE_TOP_ROW, None)
        top, viewers = DEFAULT_SIZES[self.roll_mode][:2]
        self.work_splitter.reset_sizes((top / (top + viewers), viewers / (top + viewers)), SPLIT_REFERENCE_HEIGHT)
        self.update_video_rect()
        self.layout_changed.emit()

    def _reset_piano_split(self, _index: int) -> None:
        self.part_shares.pop(PIANO_VIEWER, None)
        first, second = DEFAULT_SIZES[self.roll_mode][2:]
        self.piano_splitter.reset_sizes((first / (first + second), second / (first + second)), SPLIT_REFERENCE_HEIGHT)
        self.update_video_rect()
        self.layout_changed.emit()

    def _reset_viewer_split(self, _index: int) -> None:
        self.apply_split_sizes(DEFAULT_SPLIT_SIZES)
        self.split_moved.emit()

    def _reset_voice_split(self, _index: int) -> None:
        self.part_shares.pop(VOICE_VIEWER, None)
        self.voice_panel.set_roll_share(None)
        self.layout_changed.emit()

    def set_parts_visible(self, visibility: Mapping[str, bool]) -> None:
        """Shows or hides the video, the keyboard or the notes. The piano viewer comes back with both of its parts
        when it returns to the stage with neither (`set_slots`)."""
        self.visible_parts.update(visibility)
        self._apply_visibility()
        self.parts_changed.emit()

    def set_fullscreen(self, is_fullscreen: bool, keyboard_placement: str, is_viewer_overlay: bool = False) -> None:
        """Full screen shows the video; with `is_viewer_overlay` the viewers of the slots go over it (without their
        bars), otherwise only the keyboard if it goes below."""
        self.is_fullscreen = is_fullscreen
        self.fullscreen_keyboard = keyboard_placement
        self.is_viewer_overlay = is_fullscreen and is_viewer_overlay
        self._apply_visibility()

    def draws_keyboard(self) -> bool:
        """A viewer of the slots draws a keyboard of its own: the roll (its column of keys) or the piano with its
        keyboard or, in scroll mode, with its roll."""
        viewers = self.shown_viewers()
        if ROLL_VIEWER in viewers:
            return True
        return PIANO_VIEWER in viewers and (
            self.visible_parts["keyboard"] or (self.roll_mode == "scroll" and self.visible_parts["roll"]))

    def has_shown_viewer(self) -> bool:
        return any(self.is_viewer_shown(viewer) for viewer in VIEWERS)

    def set_video_collapsed(self, is_collapsed: bool) -> None:
        """A work without video does not show the video panel (out of full screen, where the frame says the work is
        audio only): the player still carries the audio although the frame is not shown."""
        if is_collapsed != self.is_video_collapsed:
            self.is_video_collapsed = is_collapsed
            self._apply_visibility()

    def set_awaiting_render_context(self, is_awaiting: bool) -> None:
        """The video creates its render context only when shown and mpv does not load the media (not even the audio)
        without it: until then the frame shows even if the view hides it, and then it goes back to what the person
        chose."""
        if is_awaiting != self.is_awaiting_render_context:
            self.is_awaiting_render_context = is_awaiting
            self._apply_visibility()

    def _apply_visibility(self) -> None:
        overlay = self.is_fullscreen and self.fullscreen_keyboard == KEYBOARD_OVER_VIDEO
        floating = self.is_fullscreen and self.fullscreen_keyboard == KEYBOARD_FLOATING
        self.video_frame.setVisible(self.is_awaiting_render_context or self.is_fullscreen
                                    or (self.is_part_shown("video") and not self.is_video_collapsed))
        for viewer, pane in self.panes.items():
            pane.setVisible(self.is_viewer_shown(viewer))
            pane.bar.setVisible(not self.is_fullscreen)
        for name, widget in self._piano_widgets.items():
            widget.setVisible(self.is_part_shown(name))
        self.viewer_splitter.setVisible(self.has_shown_viewer())
        self._apply_restore_buttons_visibility()
        self.overlay_keyboard.setVisible(overlay)
        self.video_frame.overlay_keyboard = self.overlay_keyboard if overlay else None
        self.floating_keyboard.setVisible(floating)
        self.video_frame.floating_keyboard = self.floating_keyboard if floating else None
        self.video_frame.set_fullscreen_state(self.is_fullscreen)
        self.piano_parts_options.sync(self.visible_parts)
        # The keys alone announce the coming notes; with the roll, the roll shows them.
        self.keyboard.set_cue_shown(not self.is_part_shown("roll"))
        self.video_splitter.fit_sizes()
        self.update_video_rect()

    def _apply_restore_buttons_visibility(self) -> None:
        """The show-again strip: only out of full screen and only without any viewer, where it opens the Viewer
        menu."""
        self.viewer_restore_button.setVisible(not self.is_fullscreen and not self.slots)

    def is_part_shown(self, part: str) -> bool:
        """In full screen the video shows and, if it goes below, the keyboard; the notes hide (with the viewers over
        the video, the parts of the piano show as out of full screen). The keyboard and the notes show only with the
        piano viewer on the stage."""
        if part == "video":
            return self.is_fullscreen or self.visible_parts["video"]
        if self.is_fullscreen and not self.is_viewer_overlay:
            return part == "keyboard" and self.fullscreen_keyboard == KEYBOARD_BELOW
        return PIANO_VIEWER in self.shown_viewers() and self.visible_parts[part]

    def _raise_roll_overlays(self) -> None:
        """The notice of the spectrogram and, above it, the selection bar stay over the roll shown (the stack raises
        the page it changes to)."""
        self.spectrogram_notice.raise_()
        self.selection_bar.raise_()

    def update_video_rect(self) -> None:
        """Tells each visualization where the video shows, in its own coordinates (the x of the stage: the video is
        beside the multitrack, so the keyboard aligned with it sits under the video, not under the stage's left edge;
        in full screen the video and the stage share the same x)."""
        frame_width, frame_height = self.frame_size
        if self.is_part_shown("video"):
            rect = fit_video_rect(self.video_frame.width(), self.video_frame.height(), frame_width, frame_height)
            offset = 0
            if not self.is_fullscreen:
                offset = self.video_frame.mapTo(self.work_splitter, QPoint(0, 0)).x() - self.x()
            shared = VideoRect(offset + rect.x, 0.0, rect.width, 0.0)
        else:
            rect, shared = None, None
        for widget in (self.keyboard, self.falling):
            widget.set_video_rect(shared)
        if rect is not None:
            top, height = overlay_keyboard_band(rect)
            self.video_frame.keyboard_band = (top, height)
            self.overlay_keyboard.set_video_rect(VideoRect(rect.x, 0.0, rect.width, height))
            self.floating_keyboard.keyboard.set_video_rect(VideoRect(rect.x, 0.0, rect.width, 0.0))
        self.video_frame.place_overlays()
