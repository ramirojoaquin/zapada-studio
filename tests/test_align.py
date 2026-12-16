"""Tests of the alignment with the score and of the tempo map (pure logic with numpy)."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))

from omr_tools.align import (
    OnsetEvent,
    align_performance,
    chroma_features,
    collapsed_measures,
    group_onsets,
    isotonic_increasing,
    map_score_to_time,
    release_collapsed_measures,
    subsequence_dtw,
)
from omr_tools.score_reference import ReferenceMeasure, ScoreReference, fill_missing_measures, infer_numerators
from omr_tools.tempo_map import (
    SOURCE_ALIGNMENT_DOWNBEATS,
    SOURCE_BEAT_TRACKER,
    SOURCE_DOWNBEATS,
    assign_taps_to_measures,
    filter_notes_to_span,
    local_correction,
    read_downbeats,
    tempo_map_from_alignment,
    tempo_map_from_beat_tracker,
    tempo_map_from_downbeats,
)

SCALE = [60, 62, 64, 65, 67, 69, 71, 72]


def scale_events(step: float, offset: float = 0.0, repeats: int = 3) -> list[OnsetEvent]:
    pitches = SCALE * repeats
    return [OnsetEvent(offset + index * step, (pitch, pitch - 12 * (index % 2))) for index, pitch in enumerate(pitches)]


def test_group_onsets_joins_chords_within_the_window():
    events = group_onsets([(0.0, 60), (0.02, 64), (0.3, 62), (0.31, 62)], 0.05)
    assert events == [OnsetEvent(0.0, (60, 64)), OnsetEvent(0.3, (62,))]


def test_subsequence_dtw_finds_the_score_inside_a_longer_performance():
    score = scale_events(1.0, repeats=1)
    intro = [OnsetEvent(index * 0.2, (61, 66, 70)) for index in range(6)]
    outro = [OnsetEvent(10 + index * 0.2, (63, 68)) for index in range(6)]
    performance = intro + scale_events(0.4, offset=2.0, repeats=1) + outro
    path, costs = subsequence_dtw(chroma_features(score), chroma_features(performance))
    assert path[0] == (0, 6) and path[-1] == (7, 13)
    assert float(np.max(costs)) < 1e-6


def test_isotonic_regression_is_non_decreasing_and_keeps_good_values():
    result = isotonic_increasing(np.array([1.0, 2.0, 1.5, 4.0]))
    assert list(result) == [1.0, 1.75, 1.75, 4.0]


def test_alignment_skips_a_wrong_note_and_maps_between_anchors():
    score = scale_events(1.0)
    performance = [OnsetEvent(event.position * 0.5 + 3, event.pitches) for event in score]
    performance[5] = OnsetEvent(performance[5].position, (61,))  # fake note: it cannot be an anchor
    alignment = align_performance(score, performance)
    assert 5.0 not in alignment.anchors_score
    assert map_score_to_time([5.0], alignment.anchors_score, alignment.anchors_time)[0] == pytest.approx(5.5)
    assert map_score_to_time([-2.0], alignment.anchors_score, alignment.anchors_time)[0] == pytest.approx(2.0)


def test_meters_come_from_the_score_unless_the_content_disagrees():
    declared = [4.0] * 7
    lengths = [4.0, 6.0, 6.0, 6.75, 6.0, 4.0, 6.0]
    assert infer_numerators(declared, lengths) == [4, 6, 6, 6, 6, 4, 6]
    assert infer_numerators([3.0, 3.0], [1.0, 3.0]) == [1, 3]  # pickup measure


def test_missing_measures_are_filled_and_later_ones_shifted():
    measures, shifts = fill_missing_measures([1, 2, 4], [0.0, 4.0, 8.0], [4.0, 4.0, 4.0], [4, 4, 4])
    assert [measure.number for measure in measures] == [1, 2, 3, 4]
    assert measures[2].is_placeholder and measures[2].offset == 8.0
    assert measures[3].offset == 12.0 and shifts == [0.0, 0.0, 4.0]


def test_read_downbeats_of_a_file_with_no_marked_downbeats_is_empty(tmp_path):
    markers = tmp_path / "markers.json"
    markers.write_text(json.dumps({"version": 1, "markers": [], "loops": []}))
    assert read_downbeats(markers) == []
    markers.write_text(json.dumps({"version": 1, "markers": [], "loops": [],
                                   "downbeats": [{"id": "d-2", "time": 3.5}, {"id": "d-1", "time": 1.25}]}))
    assert read_downbeats(markers) == [1.25, 3.5]
    assert read_downbeats(tmp_path / "missing.json") == []


def test_downbeats_only_use_taps_as_measure_starts_and_tracked_beats_inside():
    tracked = [0.1 + index * 0.5 + 0.03 * (index % 2) for index in range(40)]
    taps = [tracked[index] + 0.02 for index in (2, 6, 10, 13)]  # the third measure has 3 beats
    tempo_map = tempo_map_from_downbeats(taps, tracked, [tracked[index] for index in range(16, 40, 4)])
    assert tempo_map.source == SOURCE_DOWNBEATS
    starts = [tempo_map.beats[start] for start, _ in tempo_map.measures]
    assert starts[:4] == taps
    assert [length for _, length in tempo_map.measures[:3]] == [4, 4, 3]
    first_start, _ = tempo_map.measures[0]
    assert tempo_map.beats[first_start + 1:first_start + 4] == tracked[3:6]
    assert starts[4:] == [tracked[index] for index in range(16, 40, 4)]
    assert tempo_map.span[0] == taps[0]


def test_the_beat_tracker_draft_keeps_one_meter_where_the_tracker_hears_half_bars():
    """A 4/4 song whose tracker hears a downbeat every 2 beats in one passage (bars 5 to 8): the draft keeps 4 beats
    per bar there instead of writing 2/4 bars in the middle of the song."""
    beats = [0.5 + index * 0.6 for index in range(64)]
    downbeats = ([beats[index] for index in range(0, 16, 4)] + [beats[index] for index in range(16, 32, 2)]
                 + [beats[index] for index in range(32, 64, 4)])
    notes = [{"pitch": 36, "start": beat, "end": beat + 0.1} for beat in beats[:-1]]
    tempo_map = tempo_map_from_beat_tracker(notes, beats, downbeats, SOURCE_BEAT_TRACKER)
    assert {length for _, length in tempo_map.measures} == {4}
    assert [tempo_map.beats[start] for start, _ in tempo_map.measures][:4] == downbeats[:4]
    assert tempo_map.details["typical_measure_beats"] == 4
    assert tempo_map.beats[-1] >= notes[-1]["end"]


def test_a_note_before_the_first_tracked_beat_makes_the_first_bar_a_pickup():
    beats = [1.1 + index * 0.6 for index in range(32)]
    notes = [{"pitch": 38, "start": 0.5, "end": 0.6}, {"pitch": 36, "start": 1.1, "end": 1.2}]
    tempo_map = tempo_map_from_beat_tracker(notes, beats, beats[::4], SOURCE_BEAT_TRACKER)
    assert tempo_map.measures[0] == (0, 1) and tempo_map.beats[0] <= 0.5
    assert {length for _, length in tempo_map.measures[1:]} == {4}


def test_local_correction_is_exact_at_anchors_and_fades_away():
    correction = local_correction(30, {4: 0.2, 8: 0.1}, {4: 8, 8: 8})
    assert correction[4] == pytest.approx(0.2) and correction[8] == pytest.approx(0.1)
    assert correction[6] == pytest.approx(0.15)
    assert correction[0] == pytest.approx(0.1)
    assert correction[20] == 0.0


def test_taps_go_to_the_nearest_measure_or_are_ignored():
    assigned, ignored = assign_taps_to_measures([0.05, 2.1, 7.0], np.array([0.0, 2.0, 4.0, 6.0]))
    assert assigned == {0: 0.05, 1: 2.1} and ignored == [7.0]


def test_alignment_with_taps_corrects_only_nearby_measures():
    measures = [ReferenceMeasure(number, (number - 1) * 4.0, 4.0, 4, False) for number in range(1, 11)]
    reference = ScoreReference([], measures)

    class StraightAlignment:
        anchors_score, anchors_time = [0.0, 40.0], [1.0, 21.0]  # 0.5 s per quarter note
        score_events = performance_events = matched_events = 10
        path_cost = 0.0
        released_measures: list[int] = []

    plain = tempo_map_from_alignment(reference, StraightAlignment, [])
    corrected = tempo_map_from_alignment(reference, StraightAlignment, [plain.beats[16] + 0.3, plain.beats[20] + 0.3])
    assert corrected.source == SOURCE_ALIGNMENT_DOWNBEATS
    assert corrected.beats[16] == pytest.approx(plain.beats[16] + 0.3)
    assert corrected.beats[18] == pytest.approx(plain.beats[18] + 0.3)
    assert corrected.beats[0] == pytest.approx(plain.beats[0])
    assert corrected.beats[36] == pytest.approx(plain.beats[36])


def test_notes_outside_the_span_are_left_out_with_a_warning():
    notes = [{"start": 0.5}, {"start": 2.0}, {"start": 3.0}, {"start": 9.0}]
    kept, warnings = filter_notes_to_span(notes, (1.0, 5.0))
    assert [note["start"] for note in kept] == [2.0, 3.0]
    assert "0.50 to 0.50 s" in warnings[0] and "9.00 to 9.00 s" in warnings[1]


def tail_with_extra_events() -> tuple[list[OnsetEvent], list[OnsetEvent]]:
    """A score of 16 events; the performance adds a foreign event after each of the last 8."""
    score = scale_events(1.0, repeats=2)
    performance = []
    for index, event in enumerate(score):
        performance.append(OnsetEvent(10 + index * 0.5, event.pitches))
        if index >= 8:
            performance.append(OnsetEvent(10 + index * 0.5 + 0.25, (61, 66)))
    return score, performance


def test_open_end_does_not_collapse_a_tail_with_extra_performance_events():
    score, performance = tail_with_extra_events()
    collapsed_path, _ = subsequence_dtw(chroma_features(score), chroma_features(performance), vertical_penalty=0.1)
    assert [column for row, column in collapsed_path if 8 <= row <= 14] == [7] * 7  # the bias of the free end
    path, _costs = subsequence_dtw(chroma_features(score), chroma_features(performance))
    assert path[-1] == (15, len(performance) - 2)
    alignment = align_performance(score, performance, [0.0, 4.0, 8.0, 12.0, 16.0])
    assert alignment.released_measures == []
    assert map_score_to_time([15.0], alignment.anchors_score, alignment.anchors_time)[0] == pytest.approx(17.5)


def test_collapsed_tail_measures_are_released_and_extrapolated_at_local_tempo():
    boundaries = [4.0 * index for index in range(11)]
    anchors_score = [float(value) for value in range(0, 33)] + [33.0, 36.0, 39.0]
    anchors_time = [value * 0.5 for value in range(0, 33)] + [16.05, 16.07, 16.09]  # bars 9 and 10 crowded together
    assert collapsed_measures(boundaries, anchors_score, anchors_time) == [8, 9]
    score_values, times, released = release_collapsed_measures(boundaries, anchors_score, anchors_time)
    assert released == [8, 9]
    assert score_values[-1] == 31.0
    assert map_score_to_time([40.0], score_values, times)[0] == pytest.approx(20.0)
