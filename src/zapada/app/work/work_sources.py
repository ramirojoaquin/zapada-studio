"""The note sources of the work view: which ones are shown, their reading in the background when the files change,
and the layers, tablatures and family viewers built from them."""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from PySide6.QtGui import QColor

from zapada.app.tasks.error_messages import error_message, error_text
from zapada.app.tasks.jobs import Job, JobStatus
from zapada.app.ui import theme
from zapada.app.ui.data_names import note_source_name
from zapada.app.ui.live_text import Text, relabel_combo, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.ui.track_visuals import indented_label, node_color, source_color, track_label
from zapada.app.ui.workers import LatestTask
from zapada.app.viewers.node_notes import NodeNotes, is_node_part, node_sources, read_node_notes
from zapada.app.viewers.note_index import HandNoteIndex, build_note_arrays
from zapada.app.viewers.note_sources import assign_hands
from zapada.app.viewers.piano.piano_roll import RollLayer
from zapada.app.viewers.piano.spectrogram import SpectrogramTiles
from zapada.app.viewers.song_viewers import file_stamp
from zapada.app.viewers.sounding_notes import TRANSCRIBED_SOURCES
from zapada.app.viewers.strings.string_viewer import FAILED_STATUS, LOADING_STATUS, NO_NOTES_STATUS
from zapada.app.viewers.viewer_catalog import (
    DRUM_VIEWER,
    PERCUSSION_VIEWER,
    PIANO_VIEWER,
    ROLL_VIEWER,
    STAFF_VIEWER,
    TABLATURE_VIEWER,
    VOICE_VIEWER,
    find_instrument,
    is_main_part,
    tablature_instrument,
    viewer_instrument,
)
from zapada.app.viewers.viewer_menus import part_color
from zapada.app.viewers.winds.fingering_lines import FINGERING_VIEWERS, WOODWIND_VIEWER
from zapada.app.work.notes_statistics import compute_statistics
from zapada.app.work.work_loader import WorkSources, load_work_sources
from zapada.audio.analyze_tracks import prune_track_spectrograms
from zapada.audio.live_piano import PianoEvents, build_piano_events
from zapada.audio.track_spectrogram import (
    TrackSpectrogramStatus,
    spectrogram_tracks,
    track_audio_files,
    track_spectrogram_dir,
    track_spectrogram_status,
)
from zapada.audio.track_tree import TrackNode
from zapada.errors import CodedError, ErrorInfo
from zapada.formats import OUTDATED_FORMAT
from zapada.instruments.tablature import TabNotes, build_tab_notes
from zapada.score.beat_map import read_work_beat_map
from zapada.score.score_reliability import REASON_TRANSCRIBED_AUDIO
from zapada.transcription.hand_overrides import HandOverrideSet
from zapada.works import library, pipeline
from zapada.works.parts import Part, section_line_parts
from zapada.works.stages import TRACKS_ANALYSIS_STAGE
from zapada.works.view_state import STRING_VIEWERS

if TYPE_CHECKING:
    from zapada.app.work.work_view_host import WorkViewHost
else:
    WorkViewHost = object

logger = logging.getLogger(__name__)

SPECTROGRAM_FILE_NAME = "cqt.json"


def path_state(paths: list[Path]) -> dict[Path, int | None]:
    """The modification time of each file, None while it does not exist."""
    state: dict[Path, int | None] = {}
    for path in paths:
        try:
            state[path] = path.stat().st_mtime_ns
        except FileNotFoundError:
            state[path] = None
    return state


@dataclass(frozen=True)
class LoadedSource:
    """A note source ready to draw, with the modification time of the file it came from."""

    modified_ns: int
    index: HandNoteIndex
    pedal: list[dict]
    measure_times: np.ndarray
    measure_numbers: np.ndarray
    overrides: HandOverrideSet | None = None


class WorkSourcesMixin(WorkViewHost):
    """The note sources of WorkView and what is drawn with them."""

    def _init_sources_state(self) -> None:
        self.sources_task = LatestTask("read the note sources", self)
        self.available_sources: tuple[str, ...] = ()
        # The instrument the tablature reads the part with; empty, the one of the part (or the guitar if it has no
        # strings).
        self.tablature_instrument_id = ""
        self._note_cache: dict[str, LoadedSource] = {}
        self._node_cache: dict[str, tuple[tuple, NodeNotes]] = {}
        self._failed_sources: dict[str, int] = {}
        self._beat_bars_inputs: tuple | None = None
        self._beat_bars: list[float] = []
        self._is_sources_load_failed = False
        # The modification time of every watched file (None while it does not exist), by path.
        self._signature: dict[Path, int | None] = {}
        self._spectrogram_key: tuple[Path, int | None] | None = None
        # The track whose spectrogram the piano notes show ("" is the mix) and the tracks it can show, by id.
        self._spectrogram_track = ""
        self._spectrogram_nodes: dict[str, TrackNode] = {}
        self._spectrogram_depths: dict[str, int] = {}
        self._spectrogram_notice = ""
        # Source and Compare as chosen while the piano viewer shows another part (its name fills the combos).
        self._saved_source_choice: tuple[str, str] | None = None
        self._tab_key: tuple | None = None
        self._tab_shift = 0
        self._first_index: HandNoteIndex | None = None
        self._live_events: tuple[LoadedSource, PianoEvents] | None = None

    def _connect_sources_signals(self) -> None:
        self.sources_task.finished.connect(self._on_sources_loaded)
        self.sources_task.failed.connect(self._on_sources_failed)
        self.source_combo.activated.connect(lambda _index: self._on_source_choice_changed())
        self.compare_combo.activated.connect(lambda _index: self._on_source_choice_changed())
        self.compare_check.toggled.connect(self._on_compare_toggled)
        self.notes_check.toggled.connect(self._on_notes_toggled)
        self.fingering_check.toggled.connect(self._on_fingering_toggled)
        self.stage.roll_controls.statistics_toggled.connect(self._on_statistics_toggled)
        self.spectrogram_check.toggled.connect(self._on_spectrogram_toggled)
        self.spectrogram_slider.valueChanged.connect(self._on_spectrogram_opacity_changed)
        track_combo = self.stage.roll_controls.spectrogram_track_combo
        track_combo.activated.connect(lambda _index: self._on_spectrogram_track_chosen())
        relabel_combo(self, track_combo, self._spectrogram_track_name)
        enable_reset_on_right_click(track_combo, lambda: self._choose_spectrogram_track(""),
                                    lambda: translate("WorkView", "Mix"))
        self.queue.job_finished.connect(self._on_tracks_analysis_finished)
        for family in (self.strings, self.fingering, self.song_viewers, self.stage.notes_modes):
            family.options_changed.connect(self._on_viewer_options_changed)
        self.song_viewers.staff_offset_changed.connect(self._apply_staff_transpose)
        tablature_options = self.stage.tablature_options
        tablature_options.instrument_chosen.connect(self.set_tablature_instrument)
        enable_reset_on_right_click(tablature_options.instrument_combo, lambda: self.set_tablature_instrument(""),
                                    lambda: translate("WorkView", "the instrument of the part"))
        self.note_choices.preview_requested.connect(self._preview_track_notes)

    def _reset_sources(self) -> None:
        """A new work starts with nothing read: every source is read again from its files."""
        self._note_cache.clear()
        self._node_cache.clear()
        self._failed_sources.clear()
        self._is_sources_load_failed = False
        self._signature = {}
        self._spectrogram_key = None
        self._spectrogram_track = ""
        self._spectrogram_nodes = {}
        self._spectrogram_depths = {}
        self._spectrogram_notice = ""
        self._saved_source_choice = None
        self._live_events = None
        self.live_piano.set_events(None)
        self.source_combo.clear()

    def _read_beat_bars(self, marked_downbeats: list[float]) -> list[float]:
        """The bars of the beat map (the detected beats with the sections and the bars marked by hand); empty without
        detected beats. Read again only when its files or the marked bars change."""
        inputs = (self.paths.root, file_stamp(self.paths.beats_file), file_stamp(self.paths.structure_file),
                  tuple(marked_downbeats))
        if inputs != self._beat_bars_inputs:
            self._beat_bars_inputs = inputs
            try:
                beat_map = read_work_beat_map(self.paths.beats_file, self.paths.structure_file, marked_downbeats)
            except CodedError as error:
                logger.warning("The bars of %s do not follow its beats: %s", self.paths.root, error)
                beat_map = None
            self._beat_bars = [] if beat_map is None else beat_map.downbeats
        return self._beat_bars

    def detected_bar_starts(self) -> list[float]:
        """The bars every view of the work shares: those of the beat map (the detected beats, which follow the bars
        marked by hand) or, without detected beats, the bars marked by hand; empty without either."""
        downbeats = [] if self.markers is None else [beat.time for beat in self.markers.data.downbeats]
        if self.paths is None:
            return downbeats
        return self._read_beat_bars(downbeats) or downbeats

    def _update_measures(self) -> None:
        """Bar lines on the falling notes, the drum ruler and the rolls: the bars of `detected_bar_starts`; without
        them, the tempo map of the score."""
        downbeats = self.detected_bar_starts()
        if downbeats or self.paths is None:
            self.falling.set_measures(downbeats)
            self.stage.set_measure_times(np.array(downbeats, dtype=np.float64))
            self.multitrack.set_measures(downbeats)
            return
        loaded = self._note_cache.get(self.chosen_source())
        if loaded is None:
            self.falling.set_measures([])
            self.stage.set_measure_times(np.zeros(0))
            self.multitrack.set_measures([])
            return
        self.falling.set_measures(loaded.measure_times, loaded.measure_numbers)
        self.stage.set_measure_times(loaded.measure_times)
        self.multitrack.set_measures(loaded.measure_times, loaded.measure_numbers)

    def _source_path_state(self) -> dict[Path, int | None]:
        if self.paths is None:
            return {}
        files = [self.paths.analysis_dir / SPECTROGRAM_FILE_NAME, self.paths.stems_manifest_file,
                 self.paths.curation_file]
        if self._spectrogram_track:
            files.append(track_spectrogram_dir(self.paths, self._spectrogram_track) / SPECTROGRAM_FILE_NAME)
        files += [self.paths.notes_file(name) for name in library.NOTE_SOURCES]
        return path_state([*files, *self._shown_part_files()])

    def _shown_part_files(self) -> list[Path]:
        """The notes files of the parts the stage viewers read from their per-track transcription."""
        return [self.paths.notes_file(name) for part in self._shown_track_parts()
                for name in (node_sources(part) if is_node_part(part) else (part.notes_source,))]

    def _have_source_files_changed(self, state: dict[Path, int | None]) -> bool:
        """A watched file changed, appeared or disappeared, or a file is not watched yet. Files no longer watched (a
        viewer closed its part) change nothing."""
        return any(path not in self._signature or self._signature[path] != modified
                   for path, modified in state.items())

    def _watch_shown_part_files(self) -> None:
        """The notes of a part a viewer just opened are watched from how they are now: the viewer reads them itself
        (`_rebuild_layers`), so the next poll does not take them for a change and read and refit everything again
        (that reload came 2 seconds after opening a part, while the person was already using it)."""
        if self.paths is None:
            return
        for path, modified in path_state(self._shown_part_files()).items():
            self._signature.setdefault(path, modified)

    def _poll_files(self) -> None:
        if self._have_source_files_changed(self._source_path_state()):
            self.stage_slots.refresh_parts()
            self.stage_slots.refresh_bars()
            self.reload_sources()

    def reload_sources(self, is_forced: bool = False) -> None:
        """Reads the note sources and the spectrogram again if they changed on disk."""
        if self.paths is None:
            return
        state = self._source_path_state()
        if not is_forced and not self._have_source_files_changed(state):
            return
        self._signature = state
        self.available_sources = library.list_available_sources(self.paths)
        default = library.pick_default_source(self.available_sources, self.settings.default_source)
        saved = self._saved_source_choice
        current = (saved[0] if saved else self.source_combo.currentData()) or default
        compare = saved[1] if saved else self.compare_combo.currentData()
        self._fill_source_combos()
        if current in self.available_sources:
            self._select_source(self.source_combo, current)
        elif self.available_sources:
            self._select_source(self.source_combo, default)
        others = [name for name in self.available_sources if name != self.source_combo.currentData()]
        if compare in self.available_sources and compare != self.source_combo.currentData():
            self._select_source(self.compare_combo, compare)
        elif others:
            self._select_source(self.compare_combo, others[0])
        self.compare_check.setEnabled(len(self.available_sources) > 1)
        if len(self.available_sources) < 2:
            self.compare_check.setChecked(False)
        if saved:
            self._saved_source_choice = (self.source_combo.currentData(), self.compare_combo.currentData())
            self._show_part_in_source_combos(self.stage_slots.part_of(PIANO_VIEWER))
        self._reload_spectrogram()
        self._rebuild_layers()

    def _reload_spectrogram(self) -> None:
        """The spectrogram is read again only when its index changed: a part that finishes its transcription does
        not drop the tiles already in memory. It is the mix's, or the chosen track's once it is ready."""
        self._fill_spectrogram_tracks()
        directory = self._shown_spectrogram_dir()
        path = directory / SPECTROGRAM_FILE_NAME
        try:
            key = (path, path.stat().st_mtime_ns)
        except FileNotFoundError:
            key = (path, None)
        if key == self._spectrogram_key:
            return
        self._spectrogram_key = key
        tiles = SpectrogramTiles.load(directory)
        self.roll.set_spectrogram(tiles)
        self.falling.set_spectrogram(tiles)
        self.spectrogram_check.setEnabled(self.roll.spectrogram is not None)

    def _fill_spectrogram_tracks(self) -> None:
        """The track selector beside Spectrogram: the mix and every separated track with its own audio, in the order
        and with the names of the Tracks panel. A chosen track that is no longer there goes back to the mix."""
        try:
            nodes = spectrogram_tracks(self.paths)
        except CodedError as error:
            logger.warning("Cannot list the tracks of %s for the spectrogram: %s", self.paths.root, error)
            nodes = ()
        combo = self.stage.roll_controls.spectrogram_track_combo
        tracks = ["", *(node.id for node in nodes)]
        self._spectrogram_nodes = {node.id: node for node in nodes}
        listed = set(self._spectrogram_nodes)
        self._spectrogram_depths = {node.id: sum(ancestor in listed for ancestor in node.ancestors) for node in nodes}
        if self._spectrogram_track not in tracks:
            self._spectrogram_track = ""
        if [combo.itemData(index) for index in range(combo.count())] != tracks:
            combo.blockSignals(True)
            combo.clear()
            for track in tracks:
                combo.addItem(self._spectrogram_track_name(track), track)
            combo.blockSignals(False)
        combo.setCurrentIndex(tracks.index(self._spectrogram_track))
        self.stage.roll_controls.set_has_spectrogram_tracks(bool(nodes))

    def _spectrogram_track_name(self, track: str) -> str:
        node = self._spectrogram_nodes.get(track)
        if node is None:
            return translate("WorkView", "Mix")
        return indented_label(track_label(node), self._spectrogram_depths.get(track, 0))

    def _shown_spectrogram_dir(self) -> Path:
        """Where the tiles to draw are: the chosen track's when they are ready; otherwise the mix's, with a notice
        that says why (being computed, waiting for the separation, or failed). The spectrograms of the tracks are
        computed by the pipeline; a missing one is asked for here only if nothing is computing it."""
        track = self._spectrogram_track
        if not track:
            self._set_spectrogram_notice("")
            return self.paths.analysis_dir
        if track_spectrogram_status(self.paths, track, track_audio_files(self.paths)) == TrackSpectrogramStatus.READY:
            self._set_spectrogram_notice("")
            return track_spectrogram_dir(self.paths, track)
        name = self._spectrogram_track_name(track)
        last = self.queue.last_job(self.paths.root, TRACKS_ANALYSIS_STAGE)
        if last is not None and last.status == JobStatus.FAILED:
            self._set_spectrogram_notice(translate(
                "WorkView", "Could not compute the spectrogram of {track}: {error}. It shows the mix; choose the "
                            "track again to retry.").format(track=name, error=error_message(last.error)))
            return self.paths.analysis_dir
        is_computing = self.request_track_spectrograms()
        self._set_spectrogram_notice(translate(
            "WorkView", "Computing the spectrogram of {track}. Meanwhile it shows the mix.").format(track=name)
            if is_computing else translate(
                "WorkView", "The spectrogram of {track} is not ready yet. Meanwhile it shows the mix.").format(
                track=name))
        return self.paths.analysis_dir

    def request_track_spectrograms(self) -> bool:
        """Makes sure the spectrograms of the tracks are computed: queues the batch if some track lacks one (or its
        audio changed) and the separation is done, and removes those of tracks that left the work. Returns whether a
        batch is queued or running."""
        if self.paths is None:
            return False
        try:
            prune_track_spectrograms(self.paths, [node.id for node in spectrogram_tracks(self.paths)])
        except (CodedError, OSError) as error:
            logger.warning("Could not remove the spectrograms of the tracks that left %s: %s", self.paths.root, error)
        root = self.paths.root
        if self.queue.active_job(root, TRACKS_ANALYSIS_STAGE) is not None:
            return True
        if not pipeline.needs_follow_up(self.paths, TRACKS_ANALYSIS_STAGE):
            return False
        states = self.runner.states(root)
        if pipeline.missing_requirements(TRACKS_ANALYSIS_STAGE, states, self.queue.active_stages(root)):
            return False
        self.runner.run_stage(root, TRACKS_ANALYSIS_STAGE)
        return True

    def _set_spectrogram_notice(self, text: str) -> None:
        self._spectrogram_notice = text
        self.stage.spectrogram_notice.show_text(text if self.spectrogram_check.isChecked() else "")

    def _on_spectrogram_track_chosen(self) -> None:
        self._choose_spectrogram_track(self.stage.roll_controls.spectrogram_track_combo.currentData() or "")

    def _choose_spectrogram_track(self, track: str) -> None:
        """Shows the spectrogram of `track` ("" the mix). Choosing a track after the batch failed retries it."""
        if self.paths is None:
            return
        self._spectrogram_track = track
        last = self.queue.last_job(self.paths.root, TRACKS_ANALYSIS_STAGE) if track else None
        if last is not None and last.status == JobStatus.FAILED:
            self.runner.run_stage(self.paths.root, TRACKS_ANALYSIS_STAGE)
        self._reload_spectrogram()

    def _on_tracks_analysis_finished(self, job: Job) -> None:
        """The spectrograms of the tracks of the open work ended: the chosen one is shown, or the failure explained. A
        cancelled batch goes back to the mix."""
        if self.paths is None or job.work_root != self.paths.root or job.stage != TRACKS_ANALYSIS_STAGE:
            return
        if job.status == JobStatus.CANCELLED and self._spectrogram_track and not self._is_track_spectrogram_ready():
            self._spectrogram_track = ""
        self._reload_spectrogram()
        if job.status == JobStatus.DONE:
            # A curation that arrived while this batch ran asked for its tracks when no new batch could start.
            self.request_track_spectrograms()

    def _is_track_spectrogram_ready(self) -> bool:
        return track_spectrogram_status(self.paths, self._spectrogram_track) == TrackSpectrogramStatus.READY

    def _shown_sources(self) -> list[str]:
        """The sources of the work chosen in the piano viewer (Source and, if it is on, Compare)."""
        names = [self.chosen_source()]
        if self.compare_check.isChecked():
            names.append(self.chosen_compare())
        return [name for name in names if name]

    def _shown_track_parts(self) -> list[Part]:
        """The parts of the stage viewers that are read from their per-track transcription (not the piano nor the
        mix), once each."""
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
        for part in self._shown_track_parts():
            if is_node_part(part):
                wanted = [name for name in node_sources(part) if self.paths.notes_file(name).is_file()]
            else:
                wanted = [part.notes_source] if part.has_notes else []
            names += [name for name in wanted if name not in names]
        return names

    def _is_source_current(self, name: str) -> bool:
        """Already read (or already failed) and unchanged on disk since then."""
        try:
            modified_ns = self.paths.notes_file(name).stat().st_mtime_ns
        except OSError:
            return name in self._failed_sources
        cached = self._note_cache.get(name)
        return (cached is not None and cached.modified_ns
                == modified_ns) or self._failed_sources.get(name) == modified_ns

    def chosen_source(self) -> str:
        """The note source chosen in Source, even if the combo shows the name of the open part."""
        return self._saved_source_choice[0] if self._saved_source_choice else self.source_combo.currentData()

    def chosen_compare(self) -> str:
        return self._saved_source_choice[1] if self._saved_source_choice else self.compare_combo.currentData()

    def _sync_source_combos(self) -> None:
        """With a part other than the piano one in the piano viewer, the roll draws the notes of that part: Source
        shows its name and Source, Compare and its check box stay still; back on the piano they recover the choice."""
        part = self.stage_slots.part_of(PIANO_VIEWER)
        if is_main_part(part):
            if self._saved_source_choice is None:
                return
            source, compare = self._saved_source_choice
            self._saved_source_choice = None
            self._fill_source_combos()
            self._select_source(self.source_combo, source)
            self._select_source(self.compare_combo, compare)
            self.compare_check.setEnabled(len(self.available_sources) > 1)
            self.compare_combo.setEnabled(self.compare_check.isChecked())
            self.source_combo.setEnabled(True)
            return
        if self._saved_source_choice is None:
            self._saved_source_choice = (self.source_combo.currentData(), self.compare_combo.currentData())
        self._show_part_in_source_combos(part)

    def _fill_source_combos(self) -> None:
        """The sources with their name in the current language; the id stays as the data of each option."""
        for combo in (self.source_combo, self.compare_combo):
            combo.blockSignals(True)
            combo.clear()
            for source in self.available_sources:
                combo.addItem(note_source_name(source), source)
            combo.blockSignals(False)

    @staticmethod
    def _select_source(combo, source: str) -> None:
        position = combo.findData(source)
        if position >= 0:
            combo.setCurrentIndex(position)

    def _show_part_in_source_combos(self, part: Part) -> None:
        for combo in (self.source_combo, self.compare_combo):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(track_label(part))
            combo.blockSignals(False)
            combo.setEnabled(False)
        self.compare_check.setEnabled(False)

    def _rebuild_layers(self) -> None:
        """The missing sources are read in the background; meanwhile the piano roll bar says they are loading."""
        if self.paths is None:
            return
        self._sync_source_combos()
        self._watch_shown_part_files()
        missing = [name for name in self._wanted_sources() if not self._is_source_current(name)]
        if not missing:
            self._apply_layers()
            return
        requests = [(name, self.paths.notes_file(name), self.paths.tempo_file(name))
                    for name in missing]
        self._set_roll_status(lambda: translate("WorkView", "Loading notes..."))
        self._is_sources_load_failed = False
        self.sources_task.start(load_work_sources, requests)
        # While they are read, the family viewers already shown take what is in memory (or say they are loading):
        # none is left with an empty scene until the reading finishes.
        self._apply_family_viewers()

    def _set_roll_status(self, text: Text, tone: str = "") -> None:
        """The state of the notes, in the statistics bar; a function builds it again when the language changes."""
        self.statistics_bar.set_message(text, tone)

    def refresh_statistics(self) -> None:
        """Computes the statistics bar again with the notes in memory of the sources that are shown. It is the only
        place that updates it: source or layer changes and the hand corrections call it."""
        statistics = []
        piano_part = self.stage_slots.part_of(PIANO_VIEWER)
        if is_main_part(piano_part):
            shown = [(name, note_source_name(name), source_color(name, is_second=position == 1))
                     for position, name in enumerate(self._shown_sources())]
        else:
            shown = [(piano_part.notes_source, track_label(piano_part), part_color(piano_part))]
        for name, display_name, color in shown:
            loaded = self._note_cache.get(name)
            if loaded is None:
                continue
            index = loaded.index
            statistics.append(compute_statistics(display_name, color, index.starts, index.ends, index.pitches,
                                                 index.hands,
                                                 self.controller.transpose_semitones))
        if statistics:
            self.statistics_bar.set_statistics(statistics)
        else:
            self._set_roll_status(lambda: translate("WorkView", "No notes yet: run the steps from the Jobs panel."))

    def _on_sources_loaded(self, loaded: WorkSources) -> None:
        for source in loaded.sources:
            self._note_cache[source.name] = LoadedSource(
                source.modified_ns, HandNoteIndex.from_arrays(source.arrays), source.pedal, source.measure_times,
                source.measure_numbers, source.overrides)
            self._failed_sources.pop(source.name, None)
            if source.measures_error:
                logger.error("Work %s: %s", self.paths.root, source.measures_error)
        for failure in loaded.failures:
            self._failed_sources[failure.name] = failure.modified_ns
            if failure.error.code == OUTDATED_FORMAT:
                # Its step shows as outdated and the Reprocess notice offers to make it again.
                logger.info("Work %s: %s", self.paths.root, failure.error)
                continue
            self.message_posted.emit(translate("WorkView", "Could not read the notes of {source}: {error}").format(
                source=note_source_name(failure.name), error=error_text(failure.error)))
        self._rebuild_layers()

    def _on_sources_failed(self, error: str) -> None:
        self._is_sources_load_failed = True
        self._apply_family_viewers()
        self._set_roll_status(lambda: translate("WorkView", "Could not load the notes."), "danger")
        self.message_posted.emit(error_text(ErrorInfo("notes-load-failed", detail=error)))

    def _preview_track_notes(self, notes_source: str, notes: list[dict]) -> None:
        """While Sensitivity is dragged, the viewers show those notes of the part without writing them: its index in
        memory is replaced (the file is read again on release, when it changes on disk)."""
        loaded = self._note_cache.get(notes_source)
        if loaded is None:
            return
        handed = assign_hands(notes)
        arrays = build_note_arrays(loaded.overrides.apply(handed) if loaded.overrides is not None else handed)
        self._note_cache[notes_source] = replace(loaded, index=HandNoteIndex.from_arrays(arrays))
        self._apply_layers()

    def _apply_layers(self) -> None:
        """The notes of each viewer: the piano with the sources of the work (Source and Compare) or with the part
        chosen in its Part menu; the staff, the roll and the tablature with the part of their slot (all of
        them transpose)."""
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
            layers.append(RollLayer(note_source_name(name), loaded.index, source_color(name, is_second=position == 1),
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
            # Hands are corrected only in the sources of the work; the part of a track is shown as it is.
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
            # The part of a track comes from transcribing audio: without reliable bars, only the fixed staff.
            self.score_view.set_unreliable_reason(REASON_TRANSCRIBED_AUDIO)
            self.score_view.set_notes_source(self._track_index(staff_part), True, [])
        roll_part = self.stage_slots.part_of(ROLL_VIEWER)
        self.generic_roll.set_layers(layers if is_main_part(roll_part) else self._track_layers(roll_part))
        if self.song_viewers.set_staff_part(staff_part):
            self._apply_staff_transpose()
        self._apply_tablature()
        self._apply_family_viewers()
        self._update_live_notes()
        self.refresh_statistics()
        self._update_measures()

    def _track_index(self, part: Part) -> HandNoteIndex | None:
        if is_node_part(part):
            return self._node_notes(part).whole
        loaded = self._note_cache.get(part.notes_source) if part.has_notes else None
        return None if loaded is None else loaded.index

    def _node_notes(self, part: Part) -> NodeNotes:
        """The notes of a group or of a leaf derived from the drums, from the sources already loaded; built again only
        when one of those sources changes."""
        stamps = tuple(None if self._note_cache.get(name) is None else self._note_cache[name].modified_ns
                       for name in node_sources(part))
        cached = self._node_cache.get(part.track)
        if cached is not None and cached[0] == stamps:
            return cached[1]
        notes = read_node_notes(part, lambda name: None if self._note_cache.get(name) is None
                                else self._note_cache[name].index)
        self._node_cache[part.track] = (stamps, notes)
        return notes

    def _part_index(self, part: Part | None) -> HandNoteIndex | None:
        """The notes a viewer draws for its part: the first source of the work for the piano or the mix, the
        transcription of the track otherwise."""
        return self._first_index if is_main_part(part) else self._track_index(part)

    def _part_audio_file(self, part: Part | None) -> Path | None:
        """The audio file of the track of a part (the saxophone suggestion hears its timbre), None for the main part,
        a track without audio or a work whose track manifests cannot be read (logged)."""
        if self.paths is None or part is None or is_main_part(part):
            return None
        try:
            return track_audio_files(self.paths).get(part.track)
        except CodedError as error:
            logger.warning("Could not find the audio of track %s for its timbre: %s", part.track, error)
            return None

    @staticmethod
    def _part_color(part: Part | None) -> QColor:
        return theme.RIGHT_HAND if is_main_part(part) else part_color(part)

    def _track_layers(self, part: Part) -> list[RollLayer]:
        """The layers of a part in the roll: its own; a group's, one per leaf under it in the color of that child (the
        legend of the roll names them)."""
        if is_node_part(part) and part.node.children:
            leaves = self._node_notes(part).leaves
            return [RollLayer(track_label(leaf), index, node_color(leaf), is_hand_colored=False)
                    for leaf, index in leaves if index is not None]
        index = self._track_index(part)
        if index is None:
            return []
        return [RollLayer(track_label(part), index, part_color(part), is_hand_colored=False)]

    def set_tablature_instrument(self, instrument_id: str) -> None:
        """The instrument the tablature reads with (guitar, ukulele, bass...); empty, the one of the part."""
        self.tablature_instrument_id = instrument_id
        self._apply_tablature()
        self._save_view_settings()

    def _apply_tablature(self) -> None:
        """The tablature of its part with the chosen instrument (or the one of the part), transposed as it sounds.
        It is built only with the tablature on the stage and when the notes, the instrument or the transposition
        change."""
        if TABLATURE_VIEWER not in self.stage.shown_viewers():
            self._update_notices()
            return
        part = self.stage_slots.part_of(TABLATURE_VIEWER)
        index = self._part_index(part)
        instrument = find_instrument(self.tablature_instrument_id) or tablature_instrument(
            viewer_instrument(part))
        transpose = self.controller.transpose_semitones
        key = (id(index), None if index is None else len(index.starts), instrument.id, transpose)
        if key != self._tab_key:
            self._tab_key = key
            tab = TabNotes() if index is None else build_tab_notes(index.starts, index.ends, index.pitches,
                                                                   instrument, transpose)
            self.tablature.set_tab(tab, instrument.strings)
            self._tab_shift = tab.octave_shift()
        self.tablature.set_note_color(self._part_color(part))
        self.stage.tablature_options.set_instrument(instrument.id)
        self._update_notices()

    def _shown_string_viewers(self) -> tuple[str, ...]:
        return tuple(viewer for viewer in STRING_VIEWERS if self.stage.is_viewer_shown(viewer))

    def _apply_staff_transpose(self) -> None:
        """The staff shifts like the audio and, with written pitch, by what the instrument of its part asks
       ."""
        self.score_view.set_transpose(self.controller.transpose_semitones + self.song_viewers.staff_offset())

    def _apply_family_viewers(self) -> None:
        """The string viewers, the fingering viewers (keys, valves, slide,
        harmonica and bandoneon), drums, voice and karaoke of the stage with the notes of their part, the chosen
        instrument and options and the transposition of the app; each one is built again only if something changed.
        The bass reads the chord of the main source of the work; the piano part or the mix is read from the chosen
        source."""
        transpose = self.controller.transpose_semitones
        for viewer in self.stage.shown_viewers():
            if viewer not in STRING_VIEWERS and viewer not in FINGERING_VIEWERS:
                continue
            part = self.stage_slots.part_of(viewer)
            index = self._part_index(part)
            color = self._part_color(part)
            instrument_id = viewer_instrument(part)
            if viewer in STRING_VIEWERS:
                self.strings.apply(viewer, index, instrument_id, transpose, color, self._first_index)
                self.strings.set_status(viewer, self._notes_status(part, index))
            else:
                lines = tuple((track_label(line), self._track_index(line))
                              for line in section_line_parts(self.stage_slots.parts, part))
                audio_file = self._part_audio_file(part) if viewer == WOODWIND_VIEWER else None
                self.fingering.apply(viewer, index, instrument_id, transpose, color, lines, audio_file)
        song_parts = {viewer: self.stage_slots.part_of(viewer) for viewer in (DRUM_VIEWER, PERCUSSION_VIEWER,
                                                                                    VOICE_VIEWER)}
        song_indexes = {viewer: self._part_index(part) for viewer, part in song_parts.items()}
        voice_part = song_parts[VOICE_VIEWER]
        if is_node_part(voice_part) and voice_part.node.children:
            voice_lines = tuple(index for _, index in self._node_notes(voice_part).leaves)
        else:
            voice_lines = tuple(self._track_index(line)
                                for line in section_line_parts(self.stage_slots.parts, voice_part))
        self.song_viewers.apply(self.paths, song_parts, song_indexes, transpose, voice_lines)
        self._update_notices()

    def _notes_status(self, part: Part | None, index: HandNoteIndex | None) -> str:
        """Why a string viewer has no notes: the part has none, they are being read or they could not be read."""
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
        """The notice of each viewer in its bar: the octave shift of the tablature or a part without
        notes."""
        for viewer in self.stage.shown_viewers():
            part = self.stage_slots.part_of(viewer)
            text = ""
            if part is not None and not is_main_part(part) and not part.has_notes:
                text = translate("WorkView", "No notes yet")
            elif viewer == TABLATURE_VIEWER and self._tab_shift:
                text = self._octave_shift_notice(self._tab_shift)
            elif viewer in STRING_VIEWERS and self.strings.octave_shift(viewer):
                text = self._octave_shift_notice(self.strings.octave_shift(viewer))
            elif viewer in FINGERING_VIEWERS:
                text = self.fingering.notice(viewer)
            else:
                text = self.song_viewers.notice(viewer)
            self.stage.panes[viewer].bar.set_notice(text)

    @staticmethod
    def _octave_shift_notice(octaves: int) -> str:
        return translate("WorkView", "Octave shift {octaves:+d}: some notes do not fit this instrument").format(
            octaves=octaves)

    def _update_live_notes(self) -> None:
        """The live piano plays the main source; its events are built once per reading of the source."""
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
        self._rerender_current_mode()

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

    def _on_fingering_toggled(self, is_checked: bool) -> None:
        self._apply_fingering_visible(is_checked)
        self._save_view_settings()
        self.state_changed.emit()

    def _apply_fingering_visible(self, is_visible: bool) -> None:
        """The suggested finger on the falling notes, on the roll and on every keyboard."""
        self.roll.set_fingering_visible(is_visible)
        self.falling.set_fingering_visible(is_visible)
        for widget in self.stage.note_keyboards():
            widget.set_fingering_visible(is_visible)

    def _on_spectrogram_toggled(self, is_checked: bool) -> None:
        self.roll.set_spectrogram_visible(is_checked)
        self.falling.set_spectrogram_visible(is_checked)
        self._set_spectrogram_notice(self._spectrogram_notice)
        self.state_changed.emit()

    def _on_spectrogram_opacity_changed(self, value: int) -> None:
        self.roll.spectrogram_opacity = self.falling.spectrogram_opacity = value / 100
        self.roll.update()
        self.falling.update()

    def cycle_source(self) -> None:
        sources = list(self.available_sources)
        if len(sources) < 2 or self._saved_source_choice is not None:
            return
        current = self.source_combo.currentData()
        position = sources.index(current) if current in sources else -1
        self._select_source(self.source_combo, sources[(position + 1) % len(sources)])
        self._on_source_choice_changed()
        self.message_posted.emit(translate("WorkView",
                                           "Notes: {source}").format(source=self.source_combo.currentText()))
