"""The beat map: repair of tracker errors, smoothing, accents per section and bars marked by hand."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))

from zapada.audio.click import build_click_grid
from zapada.errors import CodedError
from zapada.score import beat_map
from zapada.score.beat_map import build_beat_map, read_beats_file, repair_beats, smooth_beats, write_beats_file
from zapada.structure.document import Section, StructureDocument, write_structure_file


def steady(count: int, period: float = 0.5, start: float = 1.0) -> list[float]:
    return [start + period * index for index in range(count)]


def rubato_curve(count: int) -> list[float]:
    """Beats of a tempo that slows down and speeds up again by up to 15 % over 48 beats."""
    times, now = [], 1.0
    for index in range(count):
        times.append(now)
        now += 0.5 * (1.0 + 0.15 * np.sin(2 * np.pi * index / 48))
    return times


def test_repair_inserts_a_missing_beat():
    beats = steady(16)
    del beats[8]
    assert repair_beats(beats) == pytest.approx(steady(16))


def test_repair_drops_an_extra_beat():
    beats = steady(16)
    beats.insert(8, beats[8] + 0.12)
    assert repair_beats(beats) == pytest.approx(steady(16), abs=0.13)
    assert len(repair_beats(beats)) == 16


def test_repair_inserts_several_missing_beats():
    beats = steady(20)
    del beats[8:10]
    assert len(repair_beats(beats)) == 20


def test_smoothing_removes_the_jitter():
    rng = np.random.default_rng(7)
    noisy = [value + float(rng.normal(0, 0.012)) for value in steady(60)]
    truth = np.asarray(steady(60))
    before = np.abs(np.asarray(noisy) - truth).mean()
    after = np.abs(np.asarray(smooth_beats(noisy)) - truth).mean()
    assert after < 0.7 * before


def test_smoothing_keeps_a_rubato_curve_within_10_ms():
    truth = np.asarray(rubato_curve(96))
    smoothed = np.asarray(smooth_beats(list(truth)))
    assert np.abs(smoothed - truth).max() < 0.010


def test_smoothing_leaves_few_beats_alone():
    assert smooth_beats([1.0, 1.4, 2.1]) == [1.0, 1.4, 2.1]


def test_a_tempo_jump_between_sections_is_not_smoothed_across():
    slow, fast = steady(16, 0.6), steady(16, 0.4, start=1.0 + 0.6 * 16)
    beats = [*slow, *fast]
    result = build_beat_map(beats, [], section_edges=[fast[0] - 0.01])
    assert np.abs(result.beats - np.asarray(beats)).max() < 1e-6


def test_the_tempo_jump_without_sections_is_blurred_at_the_edge():
    slow, fast = steady(16, 0.6), steady(16, 0.4, start=1.0 + 0.6 * 16)
    beats = [*slow, *fast]
    result = build_beat_map(beats, [])
    assert np.abs(result.beats - np.asarray(beats)).max() > 0.01


def test_accents_follow_the_detected_downbeats():
    beats = steady(16)
    downbeats = [beats[index] for index in range(0, 16, 4)]
    result = build_beat_map(beats, downbeats)
    assert list(np.flatnonzero(result.is_downbeat)) == [0, 4, 8, 12]


def test_a_missed_downbeat_is_filled_in_by_the_meter():
    beats = steady(16)
    downbeats = [beats[0], beats[4], beats[12]]
    result = build_beat_map(beats, downbeats)
    assert list(np.flatnonzero(result.is_downbeat)) == [0, 4, 8, 12]


def test_the_meter_changes_with_the_section():
    triple = steady(12)
    quadruple = steady(16, start=triple[-1] + 0.5)
    beats = [*triple, *quadruple]
    downbeats = [triple[index] for index in range(0, 12, 3)] + [quadruple[index] for index in range(0, 16, 4)]
    result = build_beat_map(beats, downbeats, section_edges=[quadruple[0] - 0.01])
    assert list(np.flatnonzero(result.is_downbeat)) == [0, 3, 6, 9, 12, 16, 20, 24]


def test_without_downbeats_it_counts_in_fours():
    result = build_beat_map(steady(10), [])
    assert list(np.flatnonzero(result.is_downbeat)) == [0, 4, 8]


def test_too_few_beats_make_no_map():
    assert build_beat_map([1.0], []) is None


def test_marked_downbeats_win_and_keep_the_detected_inner_beats():
    beats = steady(24)
    marked = [beats[2], beats[6], beats[10], beats[13]]
    result = build_beat_map(beats, [beats[0], beats[4]], marked_downbeats=marked)
    starts = result.beats[result.is_downbeat]
    assert starts[:4] == pytest.approx(marked)
    assert result.beats[result.is_downbeat].tolist()[0] == pytest.approx(marked[0])
    inside = [value for value in result.beats if marked[0] < value < marked[1]]
    assert inside == pytest.approx(beats[3:6])


def test_beats_file_round_trip_and_errors(tmp_path):
    path = tmp_path / "analysis" / "beats.json"
    assert read_beats_file(path) is None
    path.parent.mkdir()
    write_beats_file(path, [0.5, 1.0, 1.5], [0.5])
    document = read_beats_file(path)
    assert (document.source, document.beats, document.downbeats) == ("beat_this", [0.5, 1.0, 1.5], [0.5])
    path.write_text("{", encoding="utf-8")
    with pytest.raises(CodedError) as error:
        read_beats_file(path)
    assert error.value.info.code == "beats-unreadable"


def test_the_section_edges_come_from_structure_json(tmp_path):
    path = tmp_path / "structure.json"
    sections = [Section(0.0, 10.0, "A", "A", 1), Section(10.0, 20.0, "B", "B", 1)]
    write_structure_file(path, StructureDocument(sections=sections))
    assert beat_map.read_section_edges(path) == [10.0]
    assert beat_map.read_section_edges(tmp_path / "missing.json") == []
    path.write_text(json.dumps({"version": 99}), encoding="utf-8")
    assert beat_map.read_section_edges(path) == []


def test_the_click_grid_follows_the_beats_file(tmp_path):
    beats = rubato_curve(40)
    path = tmp_path / "beats.json"
    write_beats_file(path, beats, [beats[index] for index in range(0, 40, 4)])
    grid = build_click_grid(None, [], [], 60.0, path)
    assert len(grid) == 40
    assert np.abs(grid.times - np.asarray(beats)).max() < 0.010
    assert list(np.flatnonzero(grid.is_accent))[:3] == [0, 4, 8]


def test_the_click_grid_order(tmp_path):
    beats_file = tmp_path / "beats.json"
    write_beats_file(beats_file, steady(20), [1.0, 3.0])
    fixed = build_click_grid(120.0, [1.0, 2.0], [], 10.0, beats_file)
    assert fixed.times[1] - fixed.times[0] == pytest.approx(0.5)
    marked = build_click_grid(None, [1.25, 3.25], [], 10.0, beats_file)
    assert marked.times[0] == pytest.approx(1.25)
    assert marked.is_accent[0]
    without_marks = build_click_grid(None, [], [], 10.0, beats_file)
    assert without_marks.times[0] == pytest.approx(1.0)
    assert build_click_grid(None, [], [], 10.0, tmp_path / "missing.json") is None
    old_downbeats = build_click_grid(None, [1.0, 2.0], [], 10.0, tmp_path / "missing.json")
    assert old_downbeats.times[1] == pytest.approx(1.25)


def test_the_score_step_and_the_metronome_share_the_beats_file(tmp_path, monkeypatch):
    from omr_tools import beats as beats_module
    from omr_tools import score_cli

    work = tmp_path / "Transcription"
    work.mkdir()
    (work / "audio.wav").write_bytes(b"RIFF")
    calls = []

    def fake_track(_path):
        calls.append(1)
        return steady(8), steady(8)[::4]

    monkeypatch.setattr(beats_module, "track_beats", fake_track)
    first = score_cli.tracked_beats(work, "track-piano", [])
    assert first[2] is True and len(calls) == 1
    assert read_beats_file(work / "analysis" / "beats.json").beats == pytest.approx(steady(8))
    assert score_cli.tracked_beats(work, "track-piano", []) == first
    assert len(calls) == 1


def test_the_score_step_still_reads_the_old_cache(tmp_path, monkeypatch):
    from omr_tools import beats as beats_module
    from omr_tools import score_cli

    work = tmp_path / "Transcription"
    (work / "score").mkdir(parents=True)
    (work / "audio.wav").write_bytes(b"RIFF")
    write_beats_file(work / "score" / "track-piano.beats.json", steady(6), [])

    def refuse(_path):
        raise AssertionError("the tracker must not run when a fresh cache exists")

    monkeypatch.setattr(beats_module, "track_beats", refuse)
    assert score_cli.tracked_beats(work, "track-piano", [])[0] == pytest.approx(steady(6))
