"""The notes, the lyrics and the options of the drums, voice and karaoke viewers and the written or concert pitch of
the staff. The work view passes it on each layer change which part and which
notes each viewer shows; this class builds what each one draws, caches it, tells the notice of each bar and saves
their options (those of the viewers, per work in view.json `stage.viewer_options` like the other family viewers;
those of the karaoke, in the app settings)."""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, Signal

from zapada.app.player.input_services import VOICE_INPUT_OWNER, MicrophoneService
from zapada.app.settings import AppSettings
from zapada.app.tasks.error_messages import error_text, exception_text
from zapada.app.ui.track_visuals import node_icon, track_label
from zapada.app.viewers.drums.drum_viewer import LANE_TRACKS, DrumHits, build_drum_hits
from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.percussion.percussion_viewer import (
    LANES_MODE,
    SET_MODE,
    STROKES_MODE,
    PercussionHits,
    build_percussion_hits,
)
from zapada.app.viewers.row_headers import merged_order
from zapada.app.viewers.song_viewer_options import STAFF_PITCH_CONCERT, KaraokeSettingsDialog
from zapada.app.viewers.viewer_catalog import (
    DRUM_VIEWER,
    KARAOKE_VIEWER,
    PERCUSSION_VIEWER,
    STAFF_VIEWER,
    VOICE_VIEWER,
    find_instrument,
    is_main_part,
    is_pitched_instrument,
    viewer_instrument,
)
from zapada.app.viewers.viewer_menus import part_notes_color
from zapada.app.viewers.voice.karaoke_style import KaraokeStyle
from zapada.app.viewers.voice.voice_panel import VOICE_ROLL
from zapada.app.viewers.voice.voice_viewer import PitchCurve, VoiceNotes, build_voice_notes, read_pitch_curve
from zapada.audio.playback_clock import PlaybackClock
from zapada.audio.track_tree import GroupKind
from zapada.errors import CodedError
from zapada.instruments.model import Instrument
from zapada.lyrics.editing import save_line_text
from zapada.lyrics.timeline import LyricLine, read_lyric_lines
from zapada.works.parts import REASON_DERIVED, Part
from zapada.works.view_state import (
    NOTES_OPTION,
    NOTES_OWN,
    SONG_VIEWER_OPTIONS,
    ViewerOptions,
    resolve_voice_mode,
    song_viewer_option,
    song_viewer_options,
)
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

VOICE_FAMILY = "voice"


def file_stamp(path: Path) -> int | None:
    """The date of a file in nanoseconds, None if it does not exist."""
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return None


def staff_pitch_offset(part: Part | None, pitch: str) -> int:
    """How much the staff shifts to show the written pitch: the opposite of the instrument transposition (concert
    minus written). With concert pitch, or with an instrument that sounds as written, nothing."""
    if part is None or is_main_part(part) or pitch == STAFF_PITCH_CONCERT:
        return 0
    instrument = find_instrument(part.instrument)
    return 0 if instrument is None else -instrument.transposition


def voice_instrument(part: Part | None) -> Instrument | None:
    """The instrument of the part if it is a voice (it gives the range of the voice viewer); read as something else
    (a bass, the piano), None: the grid comes from the notes and is not shifted by octaves."""
    instrument = find_instrument(viewer_instrument(part))
    return instrument if instrument is not None and instrument.family == VOICE_FAMILY else None


def build_part_voice_notes(index: HandNoteIndex | None, instrument: Instrument | None, transpose: int,
                           line_indexes: tuple[HandNoteIndex | None, ...] = ()) -> VoiceNotes:
    """The bars of the voice viewer with the notes of the part (transposed); without notes, empty. With a
    split section (`line_indexes`, the highest first), the notes of its lines, each with its number."""
    loaded = [(line, notes) for line, notes in enumerate(line_indexes, 1) if notes is not None and len(notes.starts)]
    if loaded:
        return build_voice_notes(np.concatenate([notes.starts for _, notes in loaded]),
                                 np.concatenate([notes.ends for _, notes in loaded]),
                                 np.concatenate([notes.pitches for _, notes in loaded]), instrument, transpose,
                                 np.concatenate([np.full(len(notes.starts), line) for line, notes in loaded]))
    if index is None:
        return build_voice_notes(np.zeros(0), np.zeros(0), np.zeros(0, dtype=np.int32), instrument, transpose)
    return build_voice_notes(index.starts, index.ends, index.pitches, instrument, transpose)


def build_part_drum_hits(index: HandNoteIndex | None) -> DrumHits:
    """The hits of the drums viewer from the GM notes of the part; without notes, none."""
    return DrumHits() if index is None else build_drum_hits(index.starts, index.pitches, index.velocities)


def percussion_mode(part: Part | None) -> str:
    """How the percussion viewer shows a part: the percussion-set group with the drawing of each instrument, a single
    instrument or kit piece (a derived leaf) with a row per stroke, any other part (a whole percussion track) by
    lane."""
    node = None if part is None else part.node
    if node is not None and node.group_kind == GroupKind.PERCUSSION_SET:
        return SET_MODE
    if part is not None and part.reason == REASON_DERIVED:
        return STROKES_MODE
    return LANES_MODE


def build_part_percussion_hits(index: HandNoteIndex | None, mode: str = LANES_MODE) -> PercussionHits:
    """The hits of the percussion viewer from the notes of the part; without notes, none."""
    if index is None:
        return PercussionHits(mode=mode)
    return build_percussion_hits(index.starts, index.pitches, index.velocities, mode)


def drum_row_tracks(part: Part | None) -> tuple[dict[str, str], dict[str, str]]:
    """The track of each lane's piece when the part is a kit split into tracks (kick, snare, ... in the track tree),
    with the name of that track."""
    node = None if part is None else part.node
    if node is None or node.group_kind != GroupKind.DRUM_KIT:
        return {}, {}
    children = {child.id: child for child in node.children}
    rows = {lane: children[track] for lane, track in LANE_TRACKS.items() if track in children}
    return {lane: child.id for lane, child in rows.items()}, {lane: track_label(child) for lane, child in rows.items()}


def percussion_row_tracks(part: Part | None) -> tuple[dict[str, str], dict[str, str]]:
    """The track of each instrument's row when the part is a percussion set split into tracks, with its name (a
    track that holds 2 instruments keeps the instruments' own names)."""
    node = None if part is None else part.node
    if node is None or node.group_kind != GroupKind.PERCUSSION_SET:
        return {}, {}
    tracks: dict[str, str] = {}
    names: dict[str, str] = {}
    for child in node.children:
        for lane in child.lanes:
            tracks[lane] = child.id
            if len(child.lanes) == 1:
                names[lane] = track_label(child)
    return tracks, names


class SongViewers(QObject):
    """Data and options of the drums, voice and karaoke viewers and the staff pitch."""

    options_changed = Signal()
    staff_offset_changed = Signal()
    message_posted = Signal(str)
    lyrics_line_edited = Signal()
    # The tracks of the rows of the drums or the percussion changed: the work view shows their M and S.
    row_tracks_changed = Signal()

    def __init__(self, stage, settings: AppSettings, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.stage = stage
        self.settings = settings
        self._options: ViewerOptions = {}
        self.lines: list[LyricLine] = []
        self._lyrics_key: tuple | None = None
        self._lyrics_paths: WorkPaths | None = None
        self._drum_key: tuple | None = None
        # The hits of a drum kit or percussion part outside the kit's pieces: the percussion beside the kit (0 for a
        # part with pitches shown in the drums viewer, whose notes are not drum hits).
        self.beside_kit_hits = 0
        self._percussion_key: tuple | None = None
        self._voice_key: tuple | None = None
        self._curve_cache: dict[Path, tuple[int | None, PitchCurve | None]] = {}
        self.voice_notes = VoiceNotes()
        self.staff_part: Part | None = None
        self.microphone: MicrophoneService | None = None
        self.clock: PlaybackClock | None = None
        self.settings_dialog: KaraokeSettingsDialog | None = None
        self.stage.karaoke.set_style(settings.karaoke_style)
        self.stage.voice_karaoke.set_style(settings.karaoke_style)
        for karaoke in (self.stage.karaoke, self.stage.voice_karaoke):
            karaoke.line_editor.line_edited.connect(self._save_line_edit)
        self._connect_options()

    def _connect_options(self) -> None:
        stage = self.stage
        stage.notes_options[DRUM_VIEWER].variant_chosen.connect(self._on_drum_layout)
        stage.percussion_notes.variant_chosen.connect(self._on_percussion_layout)
        stage.drum_options.hidden_lanes_changed.connect(self._on_hidden_lanes)
        for viewer, canvas in ((DRUM_VIEWER, stage.drums), (PERCUSSION_VIEWER, stage.percussion)):
            canvas.row_headers.order_changed.connect(
                lambda order, name=viewer, scene=canvas: self._on_row_order(name, scene, order))
        stage.drum_options.kit_toggled.connect(self._on_drum_kit)
        stage.drum_options.zoom.zoom_in_button.clicked.connect(lambda: stage.zoom_viewer(DRUM_VIEWER, 1))
        stage.drum_options.zoom.zoom_out_button.clicked.connect(lambda: stage.zoom_viewer(DRUM_VIEWER, -1))
        stage.voice_options.mode_chosen.connect(self._on_voice_mode)
        stage.voice_options.lyrics_toggled.connect(self._on_voice_lyrics)
        stage.voice_options.curve_toggled.connect(self._on_voice_curve)
        stage.voice_options.my_voice_toggled.connect(self._on_my_voice)
        stage.voice_options.my_voice_bars_requested.connect(self._on_my_voice_bars_requested)
        stage.notes_modes.mode_applied.connect(self._on_notes_mode_applied)
        stage.voice_options.zoom.zoom_in_button.clicked.connect(lambda: stage.voice.zoom(1))
        stage.voice_options.zoom.zoom_out_button.clicked.connect(lambda: stage.voice.zoom(-1))
        stage.karaoke_options.settings_button.clicked.connect(self.show_karaoke_settings)
        stage.staff_pitch_options.pitch_chosen.connect(self._on_staff_pitch)

    # Options.
    def option(self, viewer: str, name: str):
        return song_viewer_option(self._options, viewer, name)

    def options(self) -> ViewerOptions:
        """The chosen options (without the default ones) for view.json `stage.viewer_options`."""
        return {viewer: dict(values) for viewer, values in self._options.items()}

    def set_options(self, options: ViewerOptions) -> None:
        """The saved options of the work (those of these viewers, among all of view.json), without notifying."""
        self._options = {viewer: {name: value for name, value in values.items() if name != NOTES_OPTION}
                         for viewer, values in options.items() if viewer in SONG_VIEWER_OPTIONS}
        self._options = {viewer: values for viewer, values in self._options.items() if values}
        stage = self.stage
        layout_name, hidden_lanes = self.option(DRUM_VIEWER, "layout"), self.option(DRUM_VIEWER, "hidden_lanes")
        is_kit_visible = self.option(DRUM_VIEWER, "kit")
        stage.drum_options.set_options(hidden_lanes, is_kit_visible)
        stage.notes_options[DRUM_VIEWER].show_variant(layout_name)
        stage.drums.set_layout(layout_name)
        stage.set_notation_layout(DRUM_VIEWER, layout_name)
        percussion_layout = self.option(PERCUSSION_VIEWER, "layout")
        stage.percussion_notes.show_variant(percussion_layout)
        stage.set_notation_layout(PERCUSSION_VIEWER, percussion_layout)
        stage.drums.set_hidden_lanes(hidden_lanes)
        stage.drums.set_kit_visible(is_kit_visible)
        stage.drums.set_row_order(self.option(DRUM_VIEWER, "row_order"))
        stage.percussion.set_row_order(self.option(PERCUSSION_VIEWER, "row_order"))
        is_lyrics_visible, is_curve_visible = self.option(VOICE_VIEWER, "lyrics"), self.option(VOICE_VIEWER,
                                                                                              "original_curve")
        stage.voice_options.set_options(is_lyrics_visible, is_curve_visible)
        stage.voice.set_lyrics_visible(is_lyrics_visible)
        stage.voice.set_curve_visible(is_curve_visible)
        self._apply_voice_mode()
        self._refresh_staff_options()

    def _change_option(self, viewer: str, name: str, value) -> None:
        """Saves an option (without the default ones, as in view.json) and notifies."""
        values = {**self._options.get(viewer, {}), name: list(value) if isinstance(value, tuple) else value}
        self._options[viewer] = song_viewer_options(viewer, values)
        if not self._options[viewer]:
            del self._options[viewer]
        self.options_changed.emit()

    def _on_drum_layout(self, layout_name: str) -> None:
        """Lanes or Staff draw the kit's canvas; Score shows the part's notation in its place (the canvas keeps its
        drawing for when it comes back)."""
        if layout_name != "score":
            self.stage.drums.set_layout(layout_name)
        self.stage.set_notation_layout(DRUM_VIEWER, layout_name)
        self._change_option(DRUM_VIEWER, "layout", layout_name)

    def _on_percussion_layout(self, layout_name: str) -> None:
        self.stage.set_notation_layout(PERCUSSION_VIEWER, layout_name)
        self._change_option(PERCUSSION_VIEWER, "layout", layout_name)

    def _on_row_order(self, viewer: str, canvas, shown: tuple) -> None:
        """A row dragged to another place: the rows shown in their new order, before the others the list had."""
        order = merged_order(self.option(viewer, "row_order"), shown)
        canvas.set_row_order(order)
        self._change_option(viewer, "row_order", order)

    def _on_hidden_lanes(self, lanes: tuple) -> None:
        self.stage.drums.set_hidden_lanes(lanes)
        self.stage.drum_options.set_options(tuple(lanes), self.option(DRUM_VIEWER, "kit"))
        self._change_option(DRUM_VIEWER, "hidden_lanes", tuple(lanes))

    def voice_mode(self) -> str:
        """The mode of the voice viewer shown: the chosen one or, without a choice, Both with lyrics and Roll without
        them."""
        return resolve_voice_mode(self.option(VOICE_VIEWER, "mode"), bool(self.lines))

    def _apply_voice_mode(self) -> None:
        mode = self.voice_mode()
        self.stage.voice_panel.set_mode(mode)
        self.stage.voice_options.set_mode(mode)

    def choose_voice_mode(self, mode: str) -> None:
        """Chooses the mode of the voice viewer from the palette (like the selector of its bar)."""
        self._on_voice_mode(mode)

    def _on_voice_mode(self, mode: str) -> None:
        self._change_option(VOICE_VIEWER, "mode", mode)
        self._apply_voice_mode()

    def _on_drum_kit(self, is_visible: bool) -> None:
        self.stage.drums.set_kit_visible(is_visible)
        self._change_option(DRUM_VIEWER, "kit", is_visible)

    def _on_voice_lyrics(self, is_visible: bool) -> None:
        self.stage.voice.set_lyrics_visible(is_visible)
        self._change_option(VOICE_VIEWER, "lyrics", is_visible)

    def _on_voice_curve(self, is_visible: bool) -> None:
        self.stage.voice.set_curve_visible(is_visible)
        self._change_option(VOICE_VIEWER, "original_curve", is_visible)

    def attach_microphone(self, microphone: MicrophoneService, clock: PlaybackClock) -> None:
        """The practice microphone and the work clock: My voice draws its readings while it plays."""
        self.microphone = microphone
        self.clock = clock
        microphone.pitch_received.connect(self._on_sung_pitch)

    def is_my_voice_on(self) -> bool:
        return self.stage.voice_options.my_voice_button.isChecked()

    def _on_notes_mode_applied(self, viewer: str, mode: str) -> None:
        if viewer == VOICE_VIEWER:
            self.stage.voice_options.set_notes_mode(mode)

    def toggle_my_voice(self) -> None:
        """My voice from the palette: in Scroll or Falling it does the same as touching the chip."""
        options = self.stage.voice_options
        if options.is_my_voice_blocked:
            self._on_my_voice_bars_requested()
        else:
            options.my_voice_button.toggle()

    def _on_my_voice_bars_requested(self) -> None:
        """My voice touched in Scroll or Falling: the viewer goes back to Bars and My voice turns on."""
        self.stage.notes_modes.choose(VOICE_VIEWER, NOTES_OWN)
        self.stage.voice_options.my_voice_button.setChecked(True)

    def _on_my_voice(self, is_visible: bool) -> None:
        """My voice: opens the microphone (a single one) or releases it; if it cannot be
        opened, it turns off and says so."""
        voice = self.stage.voice
        if self.microphone is None:
            return
        if is_visible and not self.microphone.acquire(VOICE_INPUT_OWNER):
            self.message_posted.emit(error_text(self.microphone.error) if self.microphone.error
                                     else self.tr("The microphone could not be opened"))
            button = self.stage.voice_options.my_voice_button
            button.blockSignals(True)
            button.setChecked(False)
            button.blockSignals(False)
            return
        voice.set_my_voice_visible(is_visible)
        if not is_visible:
            self.microphone.release(VOICE_INPUT_OWNER)

    def _on_sung_pitch(self, sung) -> None:
        if self.is_my_voice_on() and self.clock is not None and self.clock.state().is_playing:
            self.stage.voice.add_my_voice_point(sung.time, sung.midi)

    def _on_staff_pitch(self, pitch: str) -> None:
        self._change_option(STAFF_VIEWER, "pitch", pitch)
        self._refresh_staff_options()
        self.staff_offset_changed.emit()

    # Staff.
    def set_staff_part(self, part: Part | None) -> bool:
        """The staff part; True if with it the written pitch shift changes."""
        before = self.staff_offset()
        self.staff_part = part
        self._refresh_staff_options()
        return self.staff_offset() != before

    def staff_offset(self) -> int:
        return staff_pitch_offset(self.staff_part, self.option(STAFF_VIEWER, "pitch"))

    def _refresh_staff_options(self) -> None:
        part = self.staff_part
        instrument = None if part is None or is_main_part(part) else find_instrument(part.instrument)
        is_transposing = instrument is not None and instrument.transposition != 0
        self.stage.staff_pitch_options.set_state(self.option(STAFF_VIEWER, "pitch"), is_transposing)

    # Karaoke.
    def show_karaoke_settings(self) -> None:
        if self.settings_dialog is None:
            self.settings_dialog = KaraokeSettingsDialog(self.settings.karaoke_style, self.stage.window())
            self.settings_dialog.style_changed.connect(self.set_karaoke_style)
        else:
            self.settings_dialog.show_style(self.settings.karaoke_style)
        self.settings_dialog.show()
        self.settings_dialog.raise_()

    def set_karaoke_style(self, style: KaraokeStyle) -> None:
        self.settings.karaoke_style = style
        self.stage.karaoke.set_style(style)
        self.stage.voice_karaoke.set_style(style)

    # Notes and lyrics.
    def load_lyrics(self, paths: WorkPaths | None) -> None:
        """Reads the lyrics of the work if they changed since the last time (or forgets them if the work has none)."""
        self._lyrics_paths = paths
        path = None if paths is None else paths.lyrics_file
        key = None if path is None else (path, file_stamp(path))
        if key == self._lyrics_key:
            return
        self._lyrics_key = key
        try:
            self.lines = [] if path is None else read_lyric_lines(path)
        except CodedError as error:
            logger.error("Could not read the lyrics %s: %s", path, error)
            self.message_posted.emit(self.tr("Could not read the lyrics: {error}").format(error=exception_text(error)))
            self.lines = []
        self.stage.karaoke.set_lines(self.lines)
        self.stage.voice_karaoke.set_lines(self.lines)
        self.stage.voice.set_lyrics(self.lines)
        self._apply_voice_mode()

    def _save_line_edit(self, line: LyricLine, text: str) -> None:
        """A line corrected in place on a karaoke: it goes to `lyrics.json` through the editing logic, the viewers
        read it again and the work view is told (it marks the correction and refreshes the editor)."""
        paths = self._lyrics_paths
        if paths is None:
            return
        try:
            is_saved = save_line_text(paths.lyrics_file, line, text)
        except OSError as error:
            logger.error("Could not save the lyrics %s: %s", paths.lyrics_file, error)
            self.message_posted.emit(self.tr("Could not save the lyrics: {error}").format(error=exception_text(error)))
            return
        if is_saved:
            self.load_lyrics(paths)
            self.lyrics_line_edited.emit()

    def apply(self, paths: WorkPaths | None, parts: dict[str, Part | None], indexes: dict[str, HandNoteIndex | None],
              transpose: int, line_indexes: tuple[HandNoteIndex | None, ...] = ()) -> None:
        """What each viewer on the stage shows: the part of its slot with its notes (transposed) and, in the
        voice, the lines of the section if the part is split."""
        shown = self.stage.shown_viewers()
        if KARAOKE_VIEWER in shown or VOICE_VIEWER in shown:
            self.load_lyrics(paths)
        if DRUM_VIEWER in shown:
            self._apply_drums(parts.get(DRUM_VIEWER), indexes.get(DRUM_VIEWER))
        if PERCUSSION_VIEWER in shown:
            self._apply_percussion(parts.get(PERCUSSION_VIEWER), indexes.get(PERCUSSION_VIEWER))
        if VOICE_VIEWER in shown:
            self._apply_voice(paths, parts.get(VOICE_VIEWER), indexes.get(VOICE_VIEWER), transpose, line_indexes)

    def _apply_drums(self, part: Part | None, index: HandNoteIndex | None) -> None:
        """The hits of the part; the work view sets the ruler with the measures (`DrumScene.set_measure_times`)."""
        # The key holds the indexes themselves, compared by identity: an id() could be reused by a new index.
        key = (index,)
        if key != self._drum_key:
            self._drum_key = key
            self.stage.drums.set_hits(build_part_drum_hits(index))
        is_unpitched = part is not None and not is_pitched_instrument(viewer_instrument(part))
        self.beside_kit_hits = self.stage.drums.hits.unknown if is_unpitched else 0
        self.stage.drums.set_note_color(part_notes_color(part))
        self.stage.drums.set_row_tracks(*drum_row_tracks(part))
        self.stage.notations[DRUM_VIEWER].set_track(None if part is None else part.track)
        self.stage.notations[DRUM_VIEWER].set_part_names(None if part is None else lambda: (track_label(part), {}))
        self.row_tracks_changed.emit()

    def _apply_percussion(self, part: Part | None, index: HandNoteIndex | None) -> None:
        """The hits of the part in their lanes; the work view sets the ruler with the measures."""
        mode = percussion_mode(part)
        key = (index, mode)
        if key != self._percussion_key:
            self._percussion_key = key
            self.stage.percussion.set_hits(build_part_percussion_hits(index, mode))
        self.stage.percussion.set_note_color(part_notes_color(part))
        self.stage.percussion.set_row_tracks(*percussion_row_tracks(part))
        self.stage.percussion.set_fallback_icon(None if part is None or part.node is None else node_icon(part.node))
        self.stage.notations[PERCUSSION_VIEWER].set_track(None if part is None else part.track)
        self.stage.notations[PERCUSSION_VIEWER].set_part_names(
            None if part is None else lambda: (track_label(part), percussion_row_tracks(part)[1]))
        self.row_tracks_changed.emit()

    def _pitch_curve(self, paths: WorkPaths | None, part: Part | None) -> PitchCurve | None:
        """The original voice curve of the part (only transcribed tracks have it), read once per file date."""
        if paths is None or part is None or is_main_part(part) or not part.has_notes:
            return None
        path = paths.notes_file(part.notes_source)
        stamp = file_stamp(path)
        cached = self._curve_cache.get(path)
        if cached is not None and cached[0] == stamp:
            return cached[1]
        try:
            curve = read_pitch_curve(path) if stamp is not None else None
        except CodedError as error:
            logger.error("Could not read the pitch curve of the vocals %s: %s", path, error)
            self.message_posted.emit(self.tr("Could not read the pitch of the voice: {error}").format(
                error=exception_text(error)))
            curve = None
        self._curve_cache[path] = (stamp, curve)
        return curve

    def _apply_voice(self, paths: WorkPaths | None, part: Part | None, index: HandNoteIndex | None,
                     transpose: int, line_indexes: tuple[HandNoteIndex | None, ...] = ()) -> None:
        """The voice of the part with the range of its instrument if it is a voice (`voice_instrument`) and its
        original curve."""
        instrument = voice_instrument(part)
        curve = self._pitch_curve(paths, part)
        # The key holds the indexes themselves, compared by identity: an id() could be reused by a new index.
        key = (index, None if instrument is None else instrument.id, transpose, curve, line_indexes)
        if key != self._voice_key:
            self._voice_key = key
            self.voice_notes = build_part_voice_notes(index, instrument, transpose, line_indexes)
            self.stage.voice.set_voice(self.voice_notes, curve)
        self.stage.voice.set_note_color(part_notes_color(part))

    # Bars.
    def notice(self, viewer: str) -> str:
        """The notice of the bar of one of these viewers (empty if there is none)."""
        is_missing_lyrics = not self.lines and (viewer == KARAOKE_VIEWER
                                                or (viewer == VOICE_VIEWER and self.voice_mode() != VOICE_ROLL))
        if viewer == VOICE_VIEWER and self.voice_notes.octave_shift:
            return self.tr("Octave shift {octaves:+d}: the part does not fit this voice").format(
                octaves=self.voice_notes.octave_shift)
        if is_missing_lyrics:
            return self.tr("No lyrics yet: transcribe them from the Jobs panel")
        if viewer == DRUM_VIEWER and self.beside_kit_hits:
            return self.tr("%n hits of percussion beside the kit: see them in the Percussion viewer", "",
                           self.beside_kit_hits)
        return ""

    def repaint(self, is_shown) -> None:
        """Repaints the viewers on the stage (`is_shown(viewer)`)."""
        for viewer, canvas in self.stage.song_canvases.items():
            if is_shown(viewer):
                canvas.update()
        if is_shown(VOICE_VIEWER):
            self.stage.voice_karaoke.update()
