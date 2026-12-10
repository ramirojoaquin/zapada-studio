"""Tests that need the engine environment (music21): skipped if it is not installed."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))
music21 = pytest.importorskip("music21")

from omr_tools.build_score import chords_for_hand, detect_key, spell_pitch
from omr_tools.full_score import PartInput, build_full_score
from omr_tools.grid import QuantizedNote, fit_beats_to_notes, measure_lengths, measure_starts, quantize_notes

from zapada.instruments.catalog import load_catalog
from zapada.score.score_parts import build_score_part
from zapada.transcription.hands import split_hands

FIXTURE = Path(__file__).parent / "fixtures" / "score_work"


def load_fixture_score():
    beats_doc = json.loads((FIXTURE / "Transcripcion" / "score" / "audio.beats.json").read_text())
    notes = json.loads((FIXTURE / "Transcripcion" / "midi" / "audio.notes.json").read_text())["notes"]
    for note, hand in zip(notes, split_hands(notes), strict=True):
        note["hand"] = hand
    beats = fit_beats_to_notes(notes, beats_doc["beats"])
    quantized = quantize_notes(notes, beats)
    measures = measure_lengths(measure_starts(beats, beats_doc["downbeats"]), 32)
    piano = load_catalog().get("piano")
    part = PartInput(build_score_part("piano", "track-piano", piano.name, piano), quantized)
    score, _ = build_full_score([part], measures, beats, "Fixture", detect_key(quantized))
    return score, quantized


def test_key_of_the_fixture_is_g_minor():
    _, quantized = load_fixture_score()
    assert detect_key(quantized).tonic.name == "G"
    assert detect_key(quantized).mode == "minor"


def test_spelling_uses_flats_in_g_minor():
    tonality = music21.key.Key("g", "minor")
    assert spell_pitch(70, tonality).name == "B-"
    assert spell_pitch(66, tonality).name == "F#"  # sensible en sol menor


def test_chords_are_cut_at_the_next_onset():
    from fractions import Fraction
    notes = [QuantizedNote(60, Fraction(0), Fraction(4), 70, "R"), QuantizedNote(62, Fraction(1), Fraction(2), 70, "R")]
    assert chords_for_hand(notes) == [(Fraction(0), Fraction(1), [60]), (Fraction(1), Fraction(1), [62])]


def test_score_has_two_staves_and_full_measures():
    score, _ = load_fixture_score()
    assert len(score.parts) == 2
    for part in score.parts:
        for measure in part.getElementsByClass("Measure")[:-1]:
            assert measure.duration.quarterLength == measure.barDuration.quarterLength


def test_musicxml_roundtrips(tmp_path):
    score, _ = load_fixture_score()
    target = tmp_path / "fixture.musicxml"
    score.write("musicxml", fp=str(target))
    reloaded = music21.converter.parse(str(target))
    assert len(reloaded.parts) == 2
    assert len(reloaded.flatten().notes) > 50


def test_note_count_is_preserved_for_single_note_hands():
    score, quantized = load_fixture_score()
    expected = len({(n.hand, n.start) for n in quantized})
    produced = sum(len(part.flatten().notes) for part in score.parts)
    assert produced >= expected


def test_triplet_pieces_are_cut_at_beats():
    from fractions import Fraction

    from omr_tools.build_score import _writable_segments
    assert _writable_segments(Fraction(5, 3), Fraction(7, 3)) == [(Fraction(5, 3), Fraction(2)),
                                                                  (Fraction(2), Fraction(7, 3))]
    assert _writable_segments(Fraction(0), Fraction(2, 3)) == [(Fraction(0), Fraction(2, 3))]
