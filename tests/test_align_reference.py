"""Alignment against a real MusicXML score (music21): skipped if music21 is not installed."""
import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))
sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures"))
pytest.importorskip("music21")

from omr_tools.align import ONSET_GROUP_SECONDS, align_performance, group_onsets
from omr_tools.build_score import detect_key
from omr_tools.full_score import PartInput, build_full_score
from omr_tools.grid import quantize_notes
from omr_tools.score_cli import build_tempo_map
from omr_tools.score_reference import load_reference
from omr_tools.tempo_map import (
    SOURCE_ALIGNMENT,
    SOURCE_ALIGNMENT_DOWNBEATS,
    SOURCE_BEAT_TRACKER,
    SOURCE_DOWNBEATS,
    filter_notes_to_span,
    tempo_map_from_alignment,
)
from score_make_fixture import BARS, warp

from zapada.instruments.catalog import load_catalog
from zapada.score.score_parts import build_score_part
from zapada.transcription.hands import split_hands

FIXTURES = Path(__file__).parent / "fixtures"
REFERENCE = FIXTURES / "align_reference.musicxml"
WORK = FIXTURES / "score_work" / "Transcription"
TOLERANCE_SECONDS = 0.05


def fixture_notes(shift: float = 0.0) -> list[dict]:
    notes = json.loads((WORK / "midi" / "piano-stem.notes.json").read_text())["notes"]
    return [{**note, "start": note["start"] + shift, "end": note["end"] + shift} for note in notes]


def aligned_map(notes: list[dict]):
    reference = load_reference(REFERENCE)
    events = group_onsets([(note["start"], note["pitch"]) for note in notes], ONSET_GROUP_SECONDS)
    return tempo_map_from_alignment(reference,
                                    align_performance(reference.events, events, reference.measure_boundaries()), [])


def measure_times(tempo_map) -> list[float]:
    return [tempo_map.beats[start] for start, _ in tempo_map.measures]


def test_reference_has_the_fixture_measures():
    reference = load_reference(REFERENCE)
    assert [measure.numerator for measure in reference.measures] == [4] * BARS
    assert not any(measure.is_placeholder for measure in reference.measures)


def test_alignment_recovers_the_rubato_measure_starts():
    tempo_map = aligned_map(fixture_notes())
    assert tempo_map.source == SOURCE_ALIGNMENT
    expected = [warp(bar * 4) for bar in range(BARS)]
    assert measure_times(tempo_map) == pytest.approx(expected, abs=TOLERANCE_SECONDS)
    assert tempo_map.beats[-1] == pytest.approx(warp(BARS * 4), abs=0.2)


def test_alignment_ignores_material_before_and_after_the_score():
    shift = 6.0
    intro = [{"pitch": 61 + (index % 3) * 5, "start": 0.3 + index * 0.25, "end": 0.5 + index * 0.25, "velocity": 70,
              "hand": None} for index in range(18)]
    end = warp(BARS * 4) + shift
    outro = [{"pitch": 75 + (index % 4) * 3, "start": end + 1.0 + index * 0.12, "end": end + 1.1 + index * 0.12,
              "velocity": 70, "hand": None} for index in range(40)]
    notes = intro + fixture_notes(shift) + outro
    tempo_map = aligned_map(notes)
    expected = [warp(bar * 4) + shift for bar in range(BARS)]
    assert measure_times(tempo_map) == pytest.approx(expected, abs=TOLERANCE_SECONDS)
    kept, warnings = filter_notes_to_span(notes, tempo_map.span)
    assert len(kept) == len(fixture_notes())
    assert len(warnings) == 2 and "before the first measure" in warnings[0]


def make_work(tmp_path: Path, with_reference: bool, taps: list[float]) -> Path:
    work = tmp_path / "Transcription"
    shutil.copytree(WORK, work)
    if with_reference:
        (work / "score").mkdir()
        shutil.copy(REFERENCE, work / "score" / "omr.musicxml")
    markers = {"version": 1, "updated": "2026-11-26T05:00:00.000-03:00", "markers": [], "loops": [],
               "downbeats": [{"id": f"d-{index}", "time": time} for index, time in enumerate(taps)]}
    (work / "markers.json").write_text(json.dumps(markers))
    return work


def test_cli_prefers_alignment_and_corrects_it_with_taps(tmp_path):
    taps = [warp(12) + 0.04, warp(16) + 0.04]
    work = make_work(tmp_path, with_reference=True, taps=taps)
    tempo_map = build_tempo_map(work, "audio", fixture_notes())
    assert tempo_map.source == SOURCE_ALIGNMENT_DOWNBEATS
    assert measure_times(tempo_map)[3:5] == pytest.approx(taps, abs=1e-6)
    assert tempo_map.details["downbeats_used"] == 2


def test_cli_uses_taps_without_a_reference_and_builds_a_score(tmp_path):
    taps = [warp(bar * 4) for bar in range(BARS)]
    work = make_work(tmp_path, with_reference=False, taps=taps)
    notes = fixture_notes()
    for note, hand in zip(notes, split_hands(notes), strict=True):
        note["hand"] = hand
    tempo_map = build_tempo_map(work, "audio", notes)
    assert tempo_map.source == SOURCE_DOWNBEATS
    assert measure_times(tempo_map)[:BARS] == pytest.approx(taps)
    assert [length for _, length in tempo_map.measures[:BARS]] == [4] * BARS
    kept, _ = filter_notes_to_span(notes, tempo_map.span)
    quantized = quantize_notes(kept, tempo_map.beats)
    piano = load_catalog().get("piano")
    part = PartInput(build_score_part("piano", "track-piano", piano.name, piano), quantized)
    score, _ = build_full_score([part], tempo_map.measures, tempo_map.beats, "Fixture", detect_key(quantized))
    assert len(score.parts[0].getElementsByClass("Measure")) == len(tempo_map.measures)


def test_cli_reads_the_work_beat_map_so_a_missed_beat_of_the_tracker_writes_no_short_bar(tmp_path):
    """The tracker skipped one beat (an interval twice as long) and heard a downbeat every 2 beats in one passage: the
    draft quantizes over the repaired beat map with one meter, so every bar has 4 beats."""
    work = tmp_path / "Transcription"
    (work / "analysis").mkdir(parents=True)
    beats = [0.5 + 0.5 * index for index in range(48)]
    tracked = beats[:21] + beats[22:]
    downbeats = beats[0:24:4] + beats[24:32:2] + beats[32:48:4]
    (work / "analysis" / "beats.json").write_text(json.dumps(
        {"version": 1, "source": "beat_this", "beats": tracked, "downbeats": downbeats}))
    notes = [{"pitch": 36, "start": time, "end": time + 0.1, "velocity": 90, "hand": None} for time in beats[:-1]]
    tempo_map = build_tempo_map(work, "audio", notes)
    assert tempo_map.source == SOURCE_BEAT_TRACKER
    assert {length for _, length in tempo_map.measures} == {4}
    assert tempo_map.beats[:47] == pytest.approx(beats[:47], abs=0.02)
