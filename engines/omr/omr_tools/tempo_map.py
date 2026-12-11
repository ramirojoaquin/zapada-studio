"""Tempo map of the draft: beats (seconds) and measures, from the alignment with the score, the downbeats marked in
the app or the beat tracking, in that order of priority."""
from __future__ import annotations

import itertools
import json
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

import numpy as np

from omr_tools.align import Alignment, map_score_to_time
from omr_tools.grid import beat_position, fit_beats_to_notes, measure_lengths, measure_starts
from omr_tools.score_reference import ScoreReference
from zapada.errors import CodedError

SOURCE_ALIGNMENT = "alignment"
SOURCE_ALIGNMENT_DOWNBEATS = "alignment+downbeats"
SOURCE_DOWNBEATS = "downbeats"
SOURCE_BEAT_TRACKER = "beat_this"
SOURCE_FIXED = "fixed"

TAP_MATCH_RATIO = 0.5  # a marked downbeat corrects the nearest aligned measure if it is within half a measure
CORRECTION_REACH_MEASURES = 2  # the correction of a downbeat fades out over this number of measures
INNER_BEAT_MARGIN = 0.3  # fraction of the beat: a detected beat this close to the measure edge does not count as inner
SPAN_TOLERANCE_SECONDS = 0.1  # notes that start just before the first measure are kept


@dataclass
class TempoMap:
    source: str
    beats: list[float]  # seconds; includes the end of the last measure
    measures: list[tuple[int, int]]  # (starting beat, beats of the measure), as full_score expects
    numbers: list[int]
    span: tuple[float, float] | None  # covered span; notes outside it are left out of the draft
    details: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        return {
            "version": 1,
            "source": self.source,
            "span": list(self.span) if self.span else None,
            "beats": [round(value, 4) for value in self.beats],
            "measures": [
                {"number": number, "time": round(self.beats[start], 4), "start_beat": start, "beats": length}
                for number, (start, length) in zip(self.numbers, self.measures, strict=False)
            ],
            **self.details,
        }


def save_tempo_map(tempo_map: TempoMap, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(tempo_map.to_json(), ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def read_downbeats(markers_path: Path) -> list[float]:
    """Downbeats marked in the app (`downbeats` of markers.json), sorted; empty if there are none."""
    if not markers_path.is_file():
        return []
    document = json.loads(markers_path.read_text(encoding="utf-8"))
    entries = document.get("downbeats") or []
    if not isinstance(entries, list):
        raise CodedError("downbeats-not-list", path=str(markers_path))
    times = sorted({float(entry["time"]) for entry in entries})
    return times


def _grid_from_boundaries(boundaries: list[float], numerators: list[int],
                          inner_beats: list[list[float] | None]) -> tuple[list[float], list[tuple[int, int]]]:
    """Beats and measures from the measure starts (plus the end of the last one) and the inner beats."""
    beats: list[float] = []
    measures: list[tuple[int, int]] = []
    for index, numerator in enumerate(numerators):
        start, end = boundaries[index], boundaries[index + 1]
        inner = inner_beats[index]
        if inner is None or len(inner) != numerator - 1:
            inner = [start + (end - start) * step / numerator for step in range(1, numerator)]
        measures.append((len(beats), numerator))
        beats.append(start)
        beats.extend(inner)
    beats.append(boundaries[-1])
    return beats, measures


def assign_taps_to_measures(taps: list[float], measure_times: np.ndarray) -> tuple[dict[int, float], list[float]]:
    """Each marked downbeat goes to the nearest aligned measure (within half a measure).
    Returns {measure: time} and the times that matched none."""
    durations = np.diff(measure_times)
    assigned: dict[int, float] = {}
    ignored: list[float] = []
    for tap in taps:
        index = int(np.argmin(np.abs(measure_times[:-1] - tap)))
        if abs(measure_times[index] - tap) > TAP_MATCH_RATIO * durations[index]:
            ignored.append(tap)
            continue
        if index in assigned and abs(assigned[index] - measure_times[index]) <= abs(tap - measure_times[index]):
            ignored.append(tap)
            continue
        if index in assigned:
            ignored.append(assigned[index])
        assigned[index] = tap
    return assigned, sorted(ignored)


def local_correction(beat_count: int, anchors: dict[int, float], reach: dict[int, int]) -> np.ndarray:
    """Correction per beat: exact at each anchored beat, linear between neighbouring anchors and fading out
    over `reach` beats when the neighbour is farther away."""
    correction = np.zeros(beat_count)
    positions = sorted(anchors)
    for beat in range(beat_count):
        previous = [position for position in positions if position <= beat]
        following = [position for position in positions if position >= beat]
        left = previous[-1] if previous else None
        right = following[0] if following else None
        if left is not None and left == right:
            correction[beat] = anchors[left]
            continue
        if left is not None and right is not None and right - left <= reach[left] + reach[right]:
            weight = (beat - left) / (right - left)
            correction[beat] = anchors[left] * (1 - weight) + anchors[right] * weight
            continue
        if left is not None:
            correction[beat] += anchors[left] * max(0.0, 1 - (beat - left) / reach[left])
        if right is not None:
            correction[beat] += anchors[right] * max(0.0, 1 - (right - beat) / reach[right])
    return correction


def tempo_map_from_alignment(reference: ScoreReference, alignment: Alignment, taps: list[float]) -> TempoMap:
    """Measures and meters from the OMR; each beat is an even fraction of the measure in quarter notes, carried to
    seconds by the alignment map. Marked downbeats correct it locally."""
    positions: list[float] = []
    measures: list[tuple[int, int]] = []
    for measure in reference.measures:
        measures.append((len(positions), measure.numerator))
        positions.extend(measure.offset + measure.length * step / measure.numerator
                         for step in range(measure.numerator))
    last = reference.measures[-1]
    positions.append(last.offset + last.length)
    times = map_score_to_time(positions, alignment.anchors_score, alignment.anchors_time)
    warnings: list[str] = []
    if alignment.released_measures:
        numbers = [reference.measures[index].number for index in alignment.released_measures]
        warnings.append(f"The alignment piled up {len(numbers)} measures (between {numbers[0]} and {numbers[-1]}): "
                        "their anchors were released and they are spread at the tempo of the neighbouring measures")
    source = SOURCE_ALIGNMENT
    used_taps = 0
    if len(taps) >= 2:
        start_beats = [start for start, _ in measures] + [len(positions) - 1]
        assigned, ignored = assign_taps_to_measures(taps, times[start_beats])
        if ignored:
            warnings.append(f"{len(ignored)} marked downbeats match no aligned measure and are not used "
                            f"(between {ignored[0]:.2f} and {ignored[-1]:.2f} s)")
        if assigned:
            anchors = {measures[index][0]: tap - times[measures[index][0]] for index, tap in assigned.items()}
            reach = {measures[index][0]: CORRECTION_REACH_MEASURES * measures[index][1] for index in assigned}
            times = times + local_correction(len(times), anchors, reach)
            source = SOURCE_ALIGNMENT_DOWNBEATS
            used_taps = len(assigned)
    if np.any(np.diff(times) <= 0):
        raise CodedError("tempo-map-not-increasing")
    beats = [float(value) for value in times]
    details = {
        "alignment": {
            "reference": "score/omr.musicxml",
            "score_events": alignment.score_events,
            "performance_events": alignment.performance_events,
            "matched_events": alignment.matched_events,
            "path_cost": round(alignment.path_cost, 4),
            "released_measures": [reference.measures[index].number for index in alignment.released_measures],
        },
        "downbeats_used": used_taps,
        "placeholder_measures": [measure.number for measure in reference.measures if measure.is_placeholder],
    }
    return TempoMap(source, beats, measures, [measure.number for measure in reference.measures],
                    (beats[0], beats[-1]), details, warnings)


def tempo_map_from_downbeats(taps: list[float], tracked_beats: list[float], tracked_downbeats: list[float]) -> TempoMap:
    """The marked downbeats are exact measure starts (the first is measure 1). The inner beats come from the
    tracking; after the last marked one it continues with the detected downbeats."""
    if len(taps) < 2:
        raise CodedError("downbeats-too-few")
    if len(tracked_beats) < 2:
        raise CodedError("beats-missing")
    tracked = np.asarray(tracked_beats)
    global_period = float(np.median(np.diff(tracked)))
    last_tap_period = taps[-1] - taps[-2]
    continuation = [value for value in tracked_downbeats if value > taps[-1] + 0.5 * last_tap_period]
    starts = list(taps) + continuation
    final_end = starts[-1] + (starts[-1] - starts[-2])
    boundaries = [*starts, final_end]
    numerators: list[int] = []
    inner_beats: list[list[float] | None] = []
    for start, end in itertools.pairwise(boundaries):
        inside = tracked[(tracked >= start) & (tracked <= end)]
        period = float(np.median(np.diff(inside))) if len(inside) >= 3 else global_period
        numerator = max(1, round((end - start) / period))
        margin = INNER_BEAT_MARGIN * period
        inner = tracked[(tracked > start + margin) & (tracked < end - margin)]
        numerators.append(numerator)
        inner_beats.append([float(value) for value in inner])
    numerators[-1] = numerators[-2]
    inner_beats[-1] = None
    beats, measures = _grid_from_boundaries(boundaries, numerators, inner_beats)
    details = {"alignment": None, "downbeats_used": len(taps), "tracked_measures_after_downbeats": len(continuation)}
    return TempoMap(SOURCE_DOWNBEATS, beats, measures, list(range(1, len(measures) + 1)), (taps[0], final_end), details)


def tempo_map_from_beat_tracker(notes: list[dict], beats: list[float], downbeats: list[float], source: str) -> TempoMap:
    """Previous path: detected beats and downbeats, extended to cover all the notes."""
    fitted = fit_beats_to_notes(notes, beats)
    starts = measure_starts(fitted, downbeats)
    last_beat = int(np.ceil(max(beat_position(note["end"], fitted) for note in notes)))
    measures = measure_lengths([start for start in starts if start < last_beat], last_beat)
    details = {"alignment": None, "downbeats_used": 0,
               "typical_measure_beats": int(median(length for _, length in measures))}
    return TempoMap(source, fitted, measures, list(range(1, len(measures) + 1)), None, details)


def filter_notes_to_span(notes: list[dict], span: tuple[float, float] | None) -> tuple[list[dict], list[str]]:
    """Keeps the notes whose onset falls inside the span; warns of the time range of what is left outside."""
    if span is None:
        return notes, []
    start, end = span
    inside = [note for note in notes if start - SPAN_TOLERANCE_SECONDS <= note["start"] < end]
    before = [note for note in notes if note["start"] < start - SPAN_TOLERANCE_SECONDS]
    after = [note for note in notes if note["start"] >= end]
    warnings = []
    if before:
        warnings.append(f"{len(before)} notes before the first measure are left out of the draft "
                        f"({before[0]['start']:.2f} to {before[-1]['start']:.2f} s)")
    if after:
        warnings.append(f"{len(after)} notes after the last measure are left out of the draft "
                        f"({after[0]['start']:.2f} to {after[-1]['start']:.2f} s)")
    return inside, warnings
