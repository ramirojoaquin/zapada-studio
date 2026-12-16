"""Where the score viewer gets its score and its time, without Qt: the files of a work, the engraving in a
background thread (`load_score`), the clock from the tempo map, the MIDI or the sync anchors, and the parts of
the full score."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from zapada.app.viewers.score.score_engraving import EngravedScore, engrave
from zapada.app.viewers.sounding_notes import DEFAULT_MINIMUM_FIGURE_SECONDS, minimum_figure_seconds
from zapada.errors import CodedError, ErrorInfo
from zapada.score.score_sync import ScoreSyncError, SyncAnchor, read_sync_file, sync_clock
from zapada.score.score_timing import (
    QuarterClock,
    ScoreTiming,
    ScoreTimingError,
    grid_clock,
    midi_clock,
    read_tempo_grid,
)
from zapada.transcription.notes_io import read_notes_file
from zapada.works.score_export import is_score_work, score_files
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

DEFAULT_TEMPO_QUARTERS_PER_SECOND = 2.0  # 120 quarters per minute when there is neither tempo.json nor MIDI


@dataclass(frozen=True)
class ScoreSources:
    """The files of a work the score and its time come from."""

    musicxml: Path
    tempo: Path | None = None
    midi: Path | None = None
    notes: Path | None = None  # notes.json of an imported score: its notes carry the Verovio id (`score_id`)
    parts: Path | None = None  # <source>.parts.json: the parts of the full score
    # <source>.sync.json: the anchors (measure, second) that synchronize the score with the audio
    sync: Path | None = None
    markers: Path | None = None  # markers.json: its downbeats build the anchors when there is no tempo map


def work_score_sources(paths: WorkPaths) -> ScoreSources | None:
    """The files the score of the work and its time come from (the imported score of a score work, otherwise the
    draft built from the notes); None while there is no MusicXML yet."""
    files = score_files(paths)
    if not files.musicxml.is_file():
        return None
    source = files.musicxml.stem
    notes = paths.notes_file(source) if is_score_work(paths) else None
    return ScoreSources(files.musicxml, paths.tempo_file(source), paths.midi_file(source), notes, files.parts,
                        paths.sync_file(source), paths.markers_file)


@dataclass(frozen=True)
class LoadedScore:
    """The engraved score and its time. `base_clock` and `notes` keep what is needed to redo the time when the
    anchors change, without engraving again."""

    engraved: EngravedScore
    timing: ScoreTiming
    base_clock: QuarterClock
    notes: list[dict] | None = None
    anchors: tuple[SyncAnchor, ...] = ()


def measure_quarters(timemap) -> list[float]:
    return [float(entry["qstamp"]) for entry in timemap if "measureOn" in entry]


def build_timing(timemap, base_clock: QuarterClock, notes: list[dict] | None,
                 anchors: tuple[SyncAnchor, ...]) -> ScoreTiming:
    """With 2 or more valid anchors the time comes from them, that of the notes too (those of notes.json no longer
    apply: they belong to the previous tempo); without them, the usual tempo."""
    clock = sync_clock(anchors, measure_quarters(timemap))
    if clock is not None:
        return ScoreTiming(timemap, clock)
    return ScoreTiming(timemap, base_clock, notes)


def read_anchors(sources: ScoreSources, measure_count: int) -> tuple[SyncAnchor, ...]:
    """The saved anchors; empty if there is no file, it cannot be read or it belongs to a score with other measures
    (it is logged: the file is replaced on the next edit)."""
    if sources.sync is None or not sources.sync.is_file():
        return ()
    try:
        saved = read_sync_file(sources.sync)
    except ScoreSyncError as error:
        logger.warning("Could not read the sync of %s: %s", sources.sync, error)
        return ()
    if saved.measure_count != measure_count:
        logger.warning("The sync of %s belongs to a score of %d bars and this one has %d: ignoring it",
                       sources.sync, saved.measure_count, measure_count)
        return ()
    return saved.anchors


def build_clock(timemap, sources: ScoreSources) -> QuarterClock:
    end_quarter = max(float(timemap[-1]["qstamp"]), 1.0) if timemap else 1.0
    if sources.tempo is not None and sources.tempo.is_file():
        return grid_clock(measure_quarters(timemap), end_quarter, read_tempo_grid(sources.tempo))
    if sources.midi is not None and sources.midi.is_file():
        return midi_clock(sources.midi, end_quarter)
    return QuarterClock([0.0, end_quarter], [0.0, end_quarter / DEFAULT_TEMPO_QUARTERS_PER_SECOND])


def read_minimum_figure(sources: ScoreSources | None) -> float:
    """The minimum figure of the fixed staff (a sixteenth) at the tempo of the score map; without a map, or with one
    that cannot be read (it is logged), at 120 quarters per minute."""
    if sources is None or sources.tempo is None or not sources.tempo.is_file():
        return DEFAULT_MINIMUM_FIGURE_SECONDS
    try:
        return minimum_figure_seconds(read_tempo_grid(sources.tempo).beats)
    except ScoreTimingError as error:
        logger.warning("Could not read the tempo of %s for the fixed staff: %s", sources.tempo, error)
        return DEFAULT_MINIMUM_FIGURE_SECONDS


def read_score_notes(path: Path | None, timemap) -> list[dict] | None:
    """The notes of notes.json with `score_id`; None if there is no file, it predates that field or its ids are not
    the ones Verovio gives this score (another Verovio version): the staff then uses the time map."""
    if path is None or not path.is_file():
        return None
    notes = [note for note in read_notes_file(path)[0] if note.get("score_id")]
    known = {note_id for entry in timemap for note_id in entry.get("on", ())}
    if not notes or any(note["score_id"] not in known for note in notes):
        logger.warning("The notes of %s do not match the saved score: the staff follows the tempo map", path)
        return None
    return notes


@dataclass(frozen=True)
class PartRow:
    """A row of parts.json: the name of an instrument of the full score, the indexes of its `<part>` elements, the
    track it was written from (empty in a score that does not say it) and, for a percussion part, the instrument of
    each `<part>` (`zapada.score.percussion_notation`: the drum set staff or a lane id; empty in a score that does not
    say it)."""

    name: str
    parts: tuple[int, ...]
    track: str = ""
    lanes: tuple[str, ...] = ()


def read_part_rows(path: Path | None) -> list[PartRow]:
    """The rows of parts.json (one per instrument); empty if there is no file or it cannot be read (it is logged)."""
    if path is None or not path.is_file():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8")).get("parts", [])
        return [PartRow(str(row.get("name") or row.get("track")), tuple(int(index) for index in row.get("parts", ())),
                        str(row.get("track") or ""), tuple(str(lane) for lane in row.get("lanes", ())))
                for row in rows]
    except (OSError, ValueError, TypeError, AttributeError) as error:
        logger.warning("Could not read %s: %s", path, error)
        return []


def load_score(sources: ScoreSources, layout: str, transpose: int, ink: str,
               part_indices=None) -> LoadedScore | ErrorInfo:
    """Runs in a background thread: an error with a code comes back as a value to show it translated."""
    try:
        engraved = engrave(sources.musicxml, layout, transpose, ink, part_indices)
        notes = read_score_notes(sources.notes, engraved.timemap)
        base_clock = build_clock(engraved.timemap, sources)
        anchors = read_anchors(sources, len(measure_quarters(engraved.timemap)))
        return LoadedScore(engraved, build_timing(engraved.timemap, base_clock, notes, anchors), base_clock, notes,
                           anchors)
    except CodedError as error:
        logger.error("Could not prepare the score %s: %s", sources.musicxml, error)
        return error.info
