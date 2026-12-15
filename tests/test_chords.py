"""Chords from the audio: the NNLS chromagram, Chordino, the chords.json document and its passage to the app grid."""
from __future__ import annotations

import io
import json

import numpy as np
import pytest

from zapada.chords import chordino, nnls_chroma
from zapada.chords.analyze import analyze_chords
from zapada.chords.document import (
    ChordsDocument,
    ChordSegment,
    chord_spans_on_moments,
    chord_symbols_by_duration,
    find_chord_at,
    merge_equal_chords,
    read_chords_file,
    restyle_chords,
    write_chords_file,
)
from zapada.errors import CodedError
from zapada.progress import ProgressReporter, parse_line
from zapada.score.harmony import find_key
from zapada.works.multitrack import ChordSpan

SAMPLE_RATE = 22050


def midi_frequency(pitch: int) -> float:
    return 440.0 * 2 ** ((pitch - 69) / 12)


def chord_audio(progression: list[tuple[int, ...]], seconds_each: float = 2.0) -> np.ndarray:
    """Chords of 4 harmonics per note, one after another, without silences."""
    pieces = []
    time = np.arange(int(seconds_each * SAMPLE_RATE)) / SAMPLE_RATE
    for pitches in progression:
        wave = np.zeros_like(time)
        for pitch in pitches:
            for harmonic in range(1, 5):
                wave += np.sin(2 * np.pi * midi_frequency(pitch) * harmonic * time) / harmonic
        pieces.append(wave / max(1, len(pitches)))
    return (0.5 * np.concatenate(pieces)).astype(np.float32)


C_MAJOR = (48, 52, 55, 60)
A_MINOR = (45, 57, 60, 64)
F_MAJOR = (41, 53, 57, 60)
G_SEVENTH = (43, 59, 62, 65)


def test_the_chord_dictionary_has_216_chords_and_the_empty_state():
    states = chordino.chord_states()
    assert len(states) == 217
    assert states[-1].root == -1
    assert chordino.chord_profiles().shape == (217, 24)


def test_each_chord_profile_is_normalized_by_its_rms_except_the_empty_one():
    profiles = chordino.chord_profiles()
    rms = np.sqrt((profiles[:-1] ** 2).sum(axis=1) / 24)
    assert np.allclose(rms, 1.0)
    assert np.sqrt((profiles[-1] ** 2).sum() / 24) == pytest.approx(1 + chordino.BOOST_NO_CHORD)


def test_the_viterbi_stays_in_a_state_that_wins_every_frame():
    observations = np.full((30, 5), 0.05)
    observations[:, 2] = 0.8
    observations /= observations.sum(axis=1, keepdims=True)
    path = chordino.viterbi_path(observations)
    assert set(path[1:].tolist()) == {2}


def test_the_chroma_of_a_c_chord_has_its_notes_in_the_treble_and_its_root_in_the_bass():
    samples = chord_audio([C_MAJOR], 3.0)
    chroma = nnls_chroma.compute_nnls_chroma(samples, SAMPLE_RATE)
    treble = np.roll(chroma.treble.mean(axis=0), chordino.A_PITCH_CLASS)
    bass = np.roll(chroma.bass.mean(axis=0), chordino.A_PITCH_CLASS)
    assert {int(index) for index in np.argsort(treble)[-3:]} >= {0, 4, 7}
    assert int(np.argmax(bass)) == 0
    assert chroma.tuning_hz == pytest.approx(440.0, abs=3.0)


def test_a_progression_comes_back_as_its_chords():
    samples = chord_audio([C_MAJOR, A_MINOR, F_MAJOR, G_SEVENTH, C_MAJOR])
    chroma = nnls_chroma.compute_nnls_chroma(samples, SAMPLE_RATE)
    spans = chordino.estimate_chords(chroma, len(samples) / SAMPLE_RATE)
    symbols = [(span.state.root, span.state.suffix) for span in spans]
    assert symbols == [(0, ""), (9, "m"), (5, ""), (7, "7"), (0, "")]
    assert spans[0].start == pytest.approx(0.0, abs=0.3)
    assert spans[1].start == pytest.approx(2.0, abs=0.4)


def test_the_analysis_of_a_wave_file_writes_a_document_the_app_can_read(tmp_path):
    import soundfile
    audio_file = tmp_path / "audio.wav"
    soundfile.write(audio_file, chord_audio([C_MAJOR, G_SEVENTH, C_MAJOR]), SAMPLE_RATE)
    stream = io.StringIO()
    document = analyze_chords(audio_file, ProgressReporter(stream))
    assert [segment.symbol for segment in document.chords] == ["C", "G7", "C"]
    events = [parse_line(line) for line in stream.getvalue().splitlines()]
    assert {"event": "device", "step": "chroma", "device": "cpu"} in events
    chords_file = tmp_path / "chords.json"
    write_chords_file(chords_file, document)
    read_back = read_chords_file(chords_file)
    assert [segment.symbol for segment in read_back.chords] == ["C", "G7", "C"]
    assert read_back.key == document.key
    assert json.loads(chords_file.read_text(encoding="utf-8"))["engine"] == "chordino"


def test_an_unreadable_audio_is_a_coded_error(tmp_path):
    (tmp_path / "audio.wav").write_bytes(b"not audio")
    with pytest.raises(CodedError) as caught:
        analyze_chords(tmp_path / "audio.wav", ProgressReporter())
    assert caught.value.info.code == "chords-failed"


def test_a_chords_file_with_another_version_is_outdated(tmp_path):
    chords_file = tmp_path / "chords.json"
    chords_file.write_text(json.dumps({"version": 2, "chords": []}), encoding="utf-8")
    with pytest.raises(CodedError) as caught:
        read_chords_file(chords_file)
    assert caught.value.info.code == "outdated-format" and caught.value.info.params["version"] == "2"


def test_a_broken_chords_file_is_unreadable(tmp_path):
    chords_file = tmp_path / "chords.json"
    chords_file.write_text("{", encoding="utf-8")
    with pytest.raises(CodedError) as caught:
        read_chords_file(chords_file)
    assert caught.value.info.code == "chords-unreadable"


def segment(start: float, end: float, symbol: str) -> ChordSegment:
    return ChordSegment(start, end, symbol, 0, None, "")


def test_equal_neighbours_merge_but_a_gap_keeps_them_apart():
    merged = merge_equal_chords([segment(0, 1, "C"), segment(1, 2, "C"), segment(3, 4, "C")])
    assert [(item.start, item.end) for item in merged] == [(0, 2), (3, 4)]


def test_the_chords_on_the_grid_take_the_one_that_covers_most_of_each_bar():
    segments = [segment(0, 1.5, "C"), segment(1.5, 4, "G")]
    spans = chord_spans_on_moments(segments, [0.0, 2.0, 4.0])
    assert [(span.start, span.end, span.symbol) for span in spans] == [(0.0, 2.0, "C"), (2.0, 4.0, "G")]


def test_a_bar_with_no_chord_is_left_empty_and_repeats_merge():
    segments = [segment(0, 2, "C"), segment(2, 4, "C"), segment(8, 10, "F")]
    spans = chord_spans_on_moments(segments, [0.0, 2.0, 4.0, 6.0, 8.0, 10.0])
    assert [(span.start, span.end, span.symbol) for span in spans] == [(0.0, 4.0, "C"), (8.0, 10.0, "F")]


def test_an_empty_document_gives_no_spans():
    assert chord_spans_on_moments([], [0.0, 1.0, 2.0]) == []
    assert ChordsDocument(None, 440.0).chords == []


def test_find_chord_at_gives_the_segment_that_sounds_and_none_in_a_gap():
    segments = [ChordSegment(0.0, 2.0, "C", 0, None, ""), ChordSegment(3.0, 5.0, "Am", 9, None, "m")]
    assert find_chord_at(segments, 1.0).symbol == "C"
    assert find_chord_at(segments, 2.5) is None
    assert find_chord_at(segments, 3.0).symbol == "Am"
    assert find_chord_at(segments, 9.0) is None
    assert find_chord_at([], 1.0) is None


def test_restyle_chords_writes_degrees_both_and_the_triad_without_touching_the_times():
    spans = [ChordSpan(0.0, 2.0, "C"), ChordSpan(2.0, 4.0, "Am7")]
    key = find_key("C major")
    assert restyle_chords(spans, key, "names", False) == spans
    assert [span.symbol for span in restyle_chords(spans, key, "degrees", False)] == ["I", "vi7"]
    assert restyle_chords(spans, key, "both", False)[1].symbol == "Am7 · vi7"
    assert restyle_chords(spans, key, "names", True)[1].symbol == "Am"
    assert [(span.start, span.end) for span in restyle_chords(spans, key, "degrees", True)] == [(0.0, 2.0), (2.0, 4.0)]


def test_chord_symbols_by_duration_repeats_each_symbol_by_the_seconds_it_sounds():
    document = ChordsDocument("C major", 440.0, [ChordSegment(0.0, 3.0, "C", 0, None, ""),
                                                 ChordSegment(3.0, 3.2, "G", 7, None, "")])
    assert chord_symbols_by_duration(document) == ["C", "C", "C", "G"]
    assert chord_symbols_by_duration(None) == []
