"""The multitrack view inside the work view: it builds the lanes of the open work, reads its waveform, notes, lyrics and
chords in the background, follows the job queue for the state of each lane and is the mixer: M, S, volume and Play along
of each header go to the same mix state as the Tracks panel and the Play along of the bar."""
from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QPoint, QTimer, Signal

from zapada.app.mixer.lane_transcription import LaneNotes, LaneTranscription
from zapada.app.mixer.mix_view import MixSection
from zapada.app.mixer.mixer_dock import MixerDock
from zapada.app.mixer.multitrack_canvas import CHORDS_ROW_KEY, SECTIONS_ROW_KEY
from zapada.app.mixer.multitrack_lanes import LaneContent, LyricSyllable, build_lyric_syllables
from zapada.app.mixer.multitrack_view import MultitrackView
from zapada.app.mixer.tracks_panel import CurationCommand, lock_reason
from zapada.app.player.controller import PlayerController
from zapada.app.player.listening import VOLUME_CURVE_EXPONENT
from zapada.app.tasks.jobs import Job, JobQueue, JobStatus
from zapada.app.ui.display_format import format_percent
from zapada.app.ui.live_text import translate
from zapada.app.ui.track_visuals import node_color, node_icon, track_caption, track_label
from zapada.app.ui.workers import KeyedTasks, LatestTask
from zapada.app.viewers.drums.drum_viewer import DrumHits
from zapada.app.viewers.note_index import HandNoteIndex, NoteIndex
from zapada.app.viewers.note_sources import read_note_source
from zapada.app.viewers.percussion.percussion_viewer import PercussionHits
from zapada.app.viewers.song_viewers import build_part_drum_hits, build_part_percussion_hits
from zapada.app.viewers.viewer_menus import part_color, part_icon
from zapada.app.viewers.voice.voice_viewer import PitchCurve, read_pitch_curve
from zapada.app.work.stage_slots import StageSlots
from zapada.audio.mix_state import MixState, PartMode
from zapada.audio.track_peaks import TrackPeaks, level_at, load_track_peaks
from zapada.audio.track_tree import (
    AudioKind,
    TrackNode,
    audible_tracks,
    find_node,
    locked_tracks,
    part_choice,
    read_node_notes,
    track_ids,
    track_settings,
    walk,
)
from zapada.chords.document import ChordsDocument, chord_spans_on_moments, document_key, restyle_chords
from zapada.errors import CodedError
from zapada.lyrics.timeline import read_lyric_lines
from zapada.score.harmony import Key
from zapada.separation.stems import LEAD_VOCALS_STEM
from zapada.structure.document import Section
from zapada.works.annotations import Annotation
from zapada.works.multitrack import (
    DRAWING_DRUMS,
    DRAWING_GROUP,
    DRAWING_KEYS,
    DRAWING_MELODIC,
    DRAWING_PERCUSSION,
    DRAWING_VOICE,
    ChordSpan,
    Lane,
    LaneRow,
    build_lanes,
    chord_moments,
    fitted_range,
    is_multitrack,
    lane_rows,
    read_work_chords,
)
from zapada.works.stages import CHORDS_STAGE, STRUCTURE_STAGE
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)


@dataclass
class LaneNotesData:
    """What is read from a row's notes in the background: its notes, the hits of the drums or the percussion, the voice
    curve and lyrics, and for a group the notes of each of its children."""

    notes: NoteIndex | None = None
    drum_hits: DrumHits | None = None
    percussion_hits: PercussionHits | None = None
    pitch_curve: PitchCurve | None = None
    syllables: list[LyricSyllable] = field(default_factory=list)
    layers: list[tuple[str, NoteIndex]] = field(default_factory=list)


@dataclass(frozen=True)
class WorkChords:
    """The global chord row and its key."""

    chords: list[ChordSpan]
    key: Key | None


def audio_stamp(audio_file: Path | None) -> tuple | None:
    """The identity of the track on disk (path, size and date): if the separation is redone it changes and the waveform
    in memory is computed again, like the disk cache."""
    if audio_file is None:
        return None
    try:
        status = audio_file.stat()
    except OSError:
        return None
    return audio_file, status.st_size, status.st_mtime_ns


def lyrics_track(lanes: Sequence[Lane]) -> str:
    """The lane that carries the lyrics: the lead vocals, otherwise the vocals, otherwise the first voice lane."""
    voices = [lane.track for lane in lanes if lane.drawing == DRAWING_VOICE]
    for track in (LEAD_VOCALS_STEM, "vocals"):
        if track in voices:
            return track
    return voices[0] if voices else ""


def _read_layer(paths: WorkPaths, lane: Lane, layer: str, read, *arguments):
    """Reads a layer of the lane (curve, lyrics); if its file is broken, the lane only loses that layer and it is
    logged."""
    try:
        return read(*arguments)
    except (CodedError, OSError) as error:
        logger.error("Work %s: could not read %s of lane %s: %s", paths.root, layer, lane.track, error)
        return None


def _read_node_index(paths: WorkPaths, node: TrackNode, tree: tuple[TrackNode, ...]) -> NoteIndex | None:
    """The notes of a tree node (its leaves' for a group, the drums' of its lane for a derived one); a broken file
    leaves it without notes and it is logged."""
    try:
        notes = read_node_notes(paths, node, tree)
    except (CodedError, OSError, ValueError, KeyError, TypeError) as error:
        logger.error("Work %s: could not read the notes of %s: %s", paths.root, node.id, error)
        return None
    return NoteIndex(notes) if notes else None


def _read_lane_index(paths: WorkPaths, lane: Lane) -> tuple[HandNoteIndex | None, Path]:
    notes_path = paths.notes_file(lane.notes_source)
    try:
        source = read_note_source(lane.notes_source, notes_path, paths.tempo_file(lane.notes_source))
    except (CodedError, OSError, ValueError, KeyError, TypeError) as error:
        logger.error("Work %s: could not read the notes of lane %s: %s", paths.root, lane.track, error)
        return None, notes_path
    return HandNoteIndex.from_arrays(source.arrays), notes_path


def load_lanes_notes(paths: WorkPaths, rows: Sequence[LaneRow],
                     tree: tuple[TrackNode, ...]) -> dict[str, LaneNotesData]:
    """Runs in the background: the notes of each row that has them, with the drum and percussion hits, the voice curve
    and lyrics and the notes of each child of a group. A row with a broken file stays without notes and it is
    logged."""
    loaded: dict[str, LaneNotesData] = {}
    lyrics_lane = lyrics_track([row.lane for row in rows if row.lane is not None])
    for row in rows:
        lane = row.lane
        data = LaneNotesData()
        notes_path = None
        if lane is not None and lane.has_notes:
            data.notes, notes_path = _read_lane_index(paths, lane)
        elif lane is None and row.drawing != DRAWING_GROUP:
            data.notes = _read_node_index(paths, row.node, tree)
        if row.drawing == DRAWING_DRUMS:
            data.drum_hits = build_part_drum_hits(data.notes)
        elif row.drawing == DRAWING_PERCUSSION:
            data.percussion_hits = build_part_percussion_hits(data.notes)
        elif row.drawing == DRAWING_GROUP:
            children = ((child, _read_node_index(paths, child, tree)) for child in row.node.children)
            data.layers = [(child.id, notes) for child, notes in children if notes is not None]
        elif row.drawing == DRAWING_VOICE and data.notes is not None and notes_path is not None:
            data.pitch_curve = _read_layer(paths, lane, "the pitch curve", read_pitch_curve, notes_path)
        if lane is not None and lane.track == lyrics_lane:
            lines = _read_layer(paths, lane, "the lyrics", read_lyric_lines, paths.lyrics_file)
            data.syllables = build_lyric_syllables([syllable for line in lines or [] for syllable in line.syllables])
        loaded[row.track] = data
    return loaded


def read_lanes_chords(notes: dict[str, HandNoteIndex], harmonic_tracks: Sequence[str], measure_times: np.ndarray,
                      duration: float) -> WorkChords:
    """Runs in the background: the global row with the notes of the harmonic lanes."""
    note_sets = [(notes[track].starts, notes[track].ends, notes[track].pitches)
                 for track in harmonic_tracks if track in notes]
    chords, key = read_work_chords(note_sets, measure_times, duration)
    return WorkChords(chords, key)


ORIGINAL_LEVELS_INTERVAL_MS = 33


def harmony_status_text(stage: str, job: Job) -> str:
    """What an empty ruler row says while the job of `stage` runs: queued or with its progress."""
    is_chords = stage == CHORDS_STAGE
    if job.status != JobStatus.RUNNING:
        return translate("Multitrack", "Chords queued") if is_chords else translate("Multitrack", "Sections queued")
    template = translate("Multitrack", "Reading chords... {percent}") if is_chords else translate(
        "Multitrack", "Finding sections... {percent}")
    return template.format(percent=format_percent(job.overall_fraction() or 0.0))


class MultitrackSection(QObject):
    """The lanes of the open work and their mix. `open_requested` asks to open a part in its viewer."""

    open_requested = Signal(str)
    transcribe_requested = Signal(str)
    annotation_requested = Signal(str)
    read_as_requested = Signal(str, QPoint)

    def __init__(self, controller: PlayerController, mix: MixSection, stage_slots: StageSlots, queue: JobQueue,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.mix = mix
        self.stage_slots = stage_slots
        self.queue = queue
        self.view = MultitrackView(controller.clock)
        self.view.hide()
        self.dock = MixerDock()
        self.dock.hide()
        self.paths: WorkPaths | None = None
        self.lanes: list[Lane] = []
        self.rows: list[LaneRow] = []
        self.contents: dict[str, LaneContent] = {}
        self._peaks: dict[str, tuple[object, TrackPeaks]] = {}
        self._notes: dict[str, HandNoteIndex] = {}
        self._audio_chords: ChordsDocument | None = None
        self._work_chords: WorkChords | None = None
        self._chord_style = "names"
        self._is_chord_simplified = False
        self._is_chord_expanded = False
        self._measure_times = np.zeros(0)
        self._measure_numbers = np.zeros(0, dtype=np.int32)
        self.peaks_tasks = KeyedTasks("read the waveform of the tracks", self)
        self.peaks_tasks.finished.connect(self._on_peaks_loaded)
        self.peaks_tasks.failed.connect(self._on_peaks_failed)
        self.notes_task = LatestTask("read the notes of the lanes", self)
        self.notes_task.finished.connect(self._on_notes_loaded)
        self.notes_task.failed.connect(lambda error: logger.error("Lane notes: %s", error))
        self.chords_task = LatestTask("read the chords of the work", self)
        self.chords_task.finished.connect(self._on_chords_loaded)
        self.chords_task.failed.connect(lambda error: logger.error("Work chords: %s", error))
        # With the original audio sounding there is no track mixer to measure: the meters follow the peaks already
        # computed for each track at the playhead (without inventing signal) and the master their power sum.
        self._original_levels_timer = QTimer(self)
        self._original_levels_timer.setInterval(ORIGINAL_LEVELS_INTERVAL_MS)
        self._original_levels_timer.timeout.connect(self._update_original_levels)
        self._connect_signals()

    def _connect_signals(self) -> None:
        view = self.view
        player = self.mix.player
        dock = self.dock
        for source in (view, dock):
            source.mute_toggled.connect(player.set_track_muted)
            source.solo_toggled.connect(player.set_track_solo)
            source.volume_changed.connect(player.set_track_volume_percent)
            source.pan_changed.connect(player.set_track_pan_percent)
        view.mine_toggled.connect(self.set_mine)
        dock.source_changed.connect(player.set_track_source)
        dock.sound_requested.connect(player.set_track_sound)
        dock.set_sound_choices(player.track_sound_choices, player.track_sound)
        dock.eq_changed.connect(player.set_track_eq)
        dock.eq_reset_requested.connect(player.reset_track_eq)
        dock.mine_toggled.connect(self.set_mine)
        dock.open_requested.connect(self.open_requested)
        self.mix.add_click_strip(dock.click_strip)
        view.open_requested.connect(self.open_requested)
        view.read_as_requested.connect(self.read_as_requested)
        view.curation_requested.connect(lambda key, action: self.mix.decide_curation(key, action))
        view.rename_requested.connect(self.mix.rename_track)
        view.annotation_requested.connect(self.annotation_requested)
        view.transcribe_requested.connect(self.transcribe_requested)
        view.seek_requested.connect(self.controller.seek)
        view.loop_requested.connect(self.controller.set_loop)
        self.controller.duration_changed.connect(lambda _duration: self._on_duration_changed())
        player.mix_state_changed.connect(self._on_mix_state_changed)
        player.track_levels_changed.connect(self._on_levels_changed)
        player.track_stereo_levels_changed.connect(self._on_stereo_levels_changed)
        player.master_levels_changed.connect(self.dock.set_master_levels)
        player.levels_cleared.connect(self._on_levels_cleared)
        player.pause_changed.connect(lambda _is_paused: self._sync_original_levels())
        player.mix_state_changed.connect(lambda _state: self._sync_original_levels())

    # Work ------------------------------------------------------------------------------------------------------

    def is_multitrack(self) -> bool:
        """The work opens in the multitrack: more than 1 instrument and the mixer for its headers."""
        return is_multitrack(self.lanes) and self.mix.is_available()

    def open_work(self, paths: WorkPaths) -> None:
        self.close_work()
        self.view.reset_view()
        self.paths = paths
        self.refresh_work()

    def refresh_work(self) -> None:
        """Rebuilds the lanes with the parts of the work (when it opens or after a finished job): the cached waveform is
        kept and the notes are read again."""
        if self.paths is None:
            return
        try:
            self.lanes = build_lanes(self.paths.root, self.stage_slots.parts)
            rows = lane_rows(self.paths.root, self.lanes)
        except CodedError as error:
            logger.error("Work %s: could not build the lanes: %s", self.paths.root, error)
            self.lanes = []
            rows = []
        lanes = {lane.track: lane for lane in self.lanes}
        self.rows = rows
        self.contents = {row.track: self._build_content(row) for row in rows}
        # Each percussion instrument sounds inside its drums file: it is a row, not a lane, but it has a strip of its
        # own after its group's (locked while the group plays the original recording, see _on_mix_state_changed).
        shared: dict[str, list[LaneContent]] = {}
        for row in rows:
            if row.lane is None and row.node.audio_kind == AudioKind.SHARED and row.node.parent is not None:
                shared.setdefault(row.node.parent, []).append(self.contents[row.track])
        played = [content for lane in self.lanes
                  for content in (self.contents[lane.track], *shared.get(lane.track, ()))]
        self.view.set_lanes(list(self.contents.values()))
        self.dock.set_lanes(played)
        self.mix.chips.set_lanes(tuple(lanes))
        self._apply_timeline()
        self.refresh_transcriptions()
        for track, audio_file in {row.track: row.audio_file for row in rows}.items():
            stamp = audio_stamp(audio_file)
            cached = self._peaks.get(track)
            if cached is not None and cached[0] == stamp:
                self.contents[track].peaks = cached[1]
            elif audio_file is not None:
                self.peaks_tasks.submit((track, stamp), load_track_peaks, self.paths, track, audio_file)
        self.notes_task.start(load_lanes_notes, self.paths, list(rows), self.mix.tree)
        if self.mix.is_available():
            self._on_mix_state_changed(self.mix.player.mix_state())

    def close_work(self) -> None:
        self.peaks_tasks.cancel_all()
        self.notes_task.cancel()
        self.chords_task.cancel()
        self.paths = None
        self.lanes = []
        self.rows = []
        self.contents = {}
        self._peaks = {}
        self._notes = {}
        self.view.set_lanes([])
        self.dock.set_lanes([])
        self.mix.chips.set_lanes(())
        self._work_chords = None
        self._audio_chords = None
        self.view.set_chords([], None)
        self.view.set_sections([])

    def _build_content(self, row: LaneRow) -> LaneContent:
        """The lane of a row: a part with its instrument's name, or a group or a derived piece or percussion
        instrument with the name of its node."""
        node = row.node
        lane = row.lane
        if lane is None:
            count = len(row.children)
            subtitle = (lambda: translate("Multitrack", "%n parts", "", count)) if count else (lambda: "")
            color = node_color(self._color_source(node))
            return LaneContent(row.track, lambda: track_label(node), subtitle, color, node_icon(node),
                               row.drawing, row.range_low, row.range_high, can_transcribe=False,
                               transcription=LaneTranscription(LaneNotes.HAS_NOTES), families=row.families,
                               is_group=row.is_group, is_family=True,
                               curation_commands=lambda: self._curation_commands(node), node=node)
        part = next(part for part in self.stage_slots.parts if part.track == lane.track)
        return LaneContent(lane.track, lambda: track_label(part), lambda: track_caption(part), part_color(part),
                           part_icon(part), lane.drawing, lane.range_low, lane.range_high, lane.can_transcribe,
                           transcription=LaneTranscription(LaneNotes.HAS_NOTES if lane.has_notes
                                                           else LaneNotes.MISSING),
                           families=row.families, is_group=row.is_group,
                           curation_commands=lambda: self._curation_commands(row.node), node=row.node)

    def _curation_commands(self, node: TrackNode) -> list[CurationCommand]:
        """Split or Join of the family or section a lane stands for: the Tracks panel's own commands."""
        return self.mix.panel.split_commands(node)

    def _color_source(self, node: TrackNode) -> TrackNode:
        """The node whose color a derived percussion instrument takes: its parent's (the drums), as it has no
        catalog family of its own."""
        parent = find_node(self.mix.tree, node.parent) if node.parent is not None and node.lanes else None
        return parent or node

    # Tiempo ----------------------------------------------------------------------------------------------------

    def set_measures(self, measure_times: Sequence[float], measure_numbers: Sequence[int] | None = None) -> None:
        """The bars of the ruler (the hand-marked ones or the tempo map); the chords change too."""
        self._measure_times = np.asarray(measure_times, dtype=np.float64)
        self._measure_numbers = (np.arange(1, len(self._measure_times) + 1, dtype=np.int32)
                                 if measure_numbers is None else np.asarray(measure_numbers, dtype=np.int32))
        self._apply_timeline()
        self._start_chords()

    def _apply_timeline(self) -> None:
        self.view.set_timeline(self.controller.clock.duration, self._measure_times, self._measure_numbers)

    def _on_duration_changed(self) -> None:
        self._apply_timeline()
        self._start_chords()

    def set_loop(self, loop: tuple[float, float] | None) -> None:
        self.view.set_loop(loop)

    def set_annotations(self, annotations: Sequence[Annotation]) -> None:
        self.view.set_annotations(annotations)

    # Background data -------------------------------------------------------------------------------------------

    def _on_peaks_loaded(self, key: tuple, peaks: TrackPeaks) -> None:
        track, stamp = key
        self._peaks[track] = (stamp, peaks)
        content = self.contents.get(track)
        if content is not None:
            content.peaks = peaks
            self._refresh_lane_views()

    def _refresh_lane_views(self) -> None:
        """The lane headers and the mixer strips are redrawn together."""
        self.view.refresh_lanes()
        self.dock.refresh_lanes()

    def _on_peaks_failed(self, key: tuple, error: str) -> None:
        root = self.paths.root if self.paths else ""
        logger.error("Work %s: could not read the waveform of %s: %s", root, key[0], error)

    def _on_notes_loaded(self, loaded: dict[str, LaneNotesData]) -> None:
        self._notes = {}
        rows = {row.track: row for row in self.rows}
        for track, data in loaded.items():
            content = self.contents.get(track)
            if content is None:
                continue
            content.notes = None if content.drawing in (DRAWING_DRUMS, DRAWING_PERCUSSION) else data.notes
            content.drum_hits = data.drum_hits
            content.percussion_hits = data.percussion_hits
            content.pitch_curve = data.pitch_curve
            content.syllables = data.syllables
            content.layers = [(node_color(find_node(self.mix.tree, child)), notes) for child, notes in data.layers]
            self._fit_range(content, rows[track])
            if isinstance(data.notes, HandNoteIndex):
                self._notes[track] = data.notes
        self._refresh_lane_views()
        self._start_chords()

    @staticmethod
    def _fit_range(content: LaneContent, row: LaneRow) -> None:
        """A roll shows the pitches its notes use: the lane's range clipped to them (zapada.works.multitrack)."""
        if content.drawing == DRAWING_MELODIC and content.notes is not None:
            pitches = content.notes.pitches
        elif content.drawing == DRAWING_GROUP and content.layers:
            pitches = np.concatenate([notes.pitches for _color, notes in content.layers])
        else:
            return
        content.range_low, content.range_high = fitted_range((row.range_low, row.range_high), pitches)

    def _start_chords(self) -> None:
        """The global row comes from the harmonic lanes (keyboards and melodic instruments: no vocals, drums, percussion
        or groups); without their notes yet, it waits."""
        if self._audio_chords is not None:
            self._show_global_chords()
        if self.paths is None or not self._notes:
            return
        harmonic = [lane.track for lane in self.lanes if lane.drawing in (DRAWING_KEYS, DRAWING_MELODIC)]
        self.chords_task.start(read_lanes_chords, dict(self._notes), harmonic, self._measure_times.copy(),
                               self.controller.clock.duration)

    def _on_chords_loaded(self, chords: WorkChords) -> None:
        self._work_chords = chords
        self._show_global_chords()
        self._refresh_lane_views()

    def set_audio_chords(self, document: ChordsDocument | None) -> None:
        """The chords of the audio for the global row; None goes back to those of the lane notes."""
        self._audio_chords = document
        if document is None and self._work_chords is None:
            self.view.set_chords([], None)
        self._show_global_chords()

    def set_chord_style(self, style: str, is_simplified: bool) -> None:
        self._chord_style, self._is_chord_simplified = style, is_simplified
        self._show_global_chords()

    def set_chord_level(self, is_expanded: bool) -> None:
        """General chords (on the grid of half bars) or expanded ones (each at the time it sounds)."""
        self._is_chord_expanded = is_expanded
        self._show_global_chords()

    def _show_global_chords(self) -> None:
        """The global row: the audio chords if chosen, otherwise those of the notes, in the chosen style."""
        if self._audio_chords is not None and self._is_chord_expanded and self._audio_chords.expanded:
            spans = [ChordSpan(segment.start, segment.end, segment.symbol) for segment in self._audio_chords.expanded]
            key = document_key(self._audio_chords)
        elif self._audio_chords is not None:
            moments = chord_moments(self._measure_times, self.controller.clock.duration)
            spans, key = chord_spans_on_moments(self._audio_chords.general, moments), document_key(self._audio_chords)
        elif self._work_chords is not None:
            spans, key = self._work_chords.chords, self._work_chords.key
        else:
            return
        self.view.set_chords(restyle_chords(spans, key, self._chord_style, self._is_chord_simplified), key)

    def set_sections(self, sections: Sequence[Section]) -> None:
        self.view.set_sections(sections)

    # Transcription state ---------------------------------------------------------------------------------------

    def refresh_transcriptions(self) -> None:
        """The state of each lane without notes follows the queue: queued, transcribing with its progress, failed or
        missing."""
        if self.paths is None:
            return
        self._refresh_harmony_progress()
        is_changed = False
        for part in self.stage_slots.parts:
            content = self.contents.get(part.track)
            if content is None:
                continue
            state = self.stage_slots.lane_transcription(part)
            if state != content.transcription:
                content.transcription = state
                is_changed = True
        if is_changed:
            self._refresh_lane_views()

    def _refresh_harmony_progress(self) -> None:
        """The empty chord and section rows follow their job in the queue: queued or with its progress."""
        status = {}
        for key, stage in ((CHORDS_ROW_KEY, CHORDS_STAGE), (SECTIONS_ROW_KEY, STRUCTURE_STAGE)):
            job = self.queue.active_job(self.paths.root, stage)
            if job is not None:
                status[key] = harmony_status_text(stage, job)
        self.view.set_harmony_progress(status)

    # Mix ----------------------------------------------------------------------------------------------------

    def set_mine(self, track: str, is_mine: bool) -> None:
        """The Play along switch of a header: chooses that part and turns Play along on, or turns it off (the bar's
        follows it)."""
        node = find_node(self.mix.tree, track)
        if not is_mine:
            self.mix.set_enabled(False)
            return
        if node is None:
            return
        self.mix.choose_part(part_choice(node))
        self.mix.set_enabled(True)

    def _on_mix_state_changed(self, state: MixState) -> None:
        if self.paths is None or not self.mix.is_available():
            return
        mine = state.your_part.track if state.is_your_part_enabled else None
        present = track_ids(self.mix.tree)
        for track in self.contents:
            settings = track_settings(state, track)
            self.view.set_lane_mix(track, settings.is_muted, settings.is_soloed, settings.volume_percent,
                                   track == mine, settings.pan_percent)
            self.dock.set_lane_mix(track, settings.is_muted, settings.is_soloed, settings.volume_percent,
                                   settings.pan_percent, track == mine, settings.eq, settings.source)
            header = self.view.headers.get(track)
            if header is not None:
                for widget in (header.mute_button, header.solo_button, header.volume, header.pan,
                               header.mine_switch):
                    widget.setEnabled(track in present)
        self.dock.set_available(present)
        locked = locked_tracks(self.mix.tree, state)
        reasons = {track: lock_reason(group) for track, group in locked.items()}
        for track, header in self.view.headers.items():
            header.set_locked(reasons.get(track, ""))
        self.dock.set_locked_tracks(reasons)
        player = self.mix.player
        audible = set(audible_tracks(self.mix.tree, player.current_source_gains(), player.current_meter_gains()))
        self.view.set_audible(audible, mine or "",
                               state.your_part.guide_percent if state.your_part.mode == PartMode.GUIDE else None)

    def _on_levels_changed(self, levels: dict) -> None:
        """The meter of each header: a parent shows the higher of its own and its children's, like the panel."""
        if not self.view.isVisible():
            return
        shown = {}
        for node in walk(self.mix.tree):
            if node.id in self.contents:
                shown[node.id] = max(float(levels.get(child.id, 0.0)) for child in walk((node,)))
        self.view.set_levels(shown)

    def _sync_original_levels(self) -> None:
        """The timer runs only while the original sounds; on stop the meters go back to zero."""
        player = self.mix.player
        is_original_sounding = self.controller.clock.is_playing and not player.is_mix_sounding
        if is_original_sounding and not self._original_levels_timer.isActive():
            self._original_levels_timer.start()
        elif not is_original_sounding and self._original_levels_timer.isActive():
            self._original_levels_timer.stop()
            if not player.is_mix_sounding:
                self._on_levels_cleared()

    def _update_original_levels(self) -> None:
        player = self.mix.player
        if player.is_mix_sounding or not self.controller.clock.is_playing:
            self._sync_original_levels()
            return
        seconds = self.controller.clock.now()
        window = ORIGINAL_LEVELS_INTERVAL_MS / 1000.0
        levels = {track: level_at(peaks, seconds, window) for track, (_stamp, peaks) in self._peaks.items()}
        power = sum(level * level for level in levels.values()) ** 0.5
        master = min(1.0, power * (player.volume_percent / 100.0) ** VOLUME_CURVE_EXPONENT)
        self._on_stereo_levels_changed({track: (level, level) for track, level in levels.items()})
        self._on_levels_changed(levels)
        self.dock.set_master_levels((master, master))

    def _on_levels_cleared(self) -> None:
        self.view.reset_levels()
        self.dock.reset_levels()

    def _on_stereo_levels_changed(self, levels: dict) -> None:
        """The stereo meters of the headers and of the mixer strips; a parent shows the higher of its own and its
        children's per channel."""
        if not self.view.isVisible() and not self.dock.isVisible():
            return
        shown = {}
        for node in walk(self.mix.tree):
            if node.id in self.contents:
                pairs = [levels.get(child.id, (0.0, 0.0)) for child in walk((node,))]
                shown[node.id] = (max(pair[0] for pair in pairs), max(pair[1] for pair in pairs))
        if self.view.isVisible():
            self.view.set_stereo_levels(shown)
        if self.dock.isVisible():
            self.dock.set_levels(shown)
