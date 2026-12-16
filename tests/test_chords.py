"""Chords: the NNLS chromagram, the hybrid evidence (audio and notes of the parts), the decoding in 2 levels, the
chords.json document and its passage to the app grid."""
from __future__ import annotations

import io
import json

import numpy as np
import pytest

from zapada.chords import nnls_chroma
from zapada.chords.analyze import Beats, analyze_chords, read_two_levels
from zapada.chords.decoding import drop_short_spans, limit_colors
from zapada.chords.document import (
    LEVEL_EXPANDED,
    ChordsDocument,
    ChordSegment,
    ExpandedSegment,
    chord_spans_on_moments,
    chord_symbols_by_duration,
    find_chord_at,
    merge_equal_chords,
    read_chords_file,
    restyle_chords,
    write_chords_file,
)
from zapada.chords.evidence import (
    A_PITCH_CLASS,
    FusionWeights,
    PartNotes,
    PartRole,
    SourceEvidence,
    agreement,
    build_beat_grid,
    gather_evidence,
)
from zapada.errors import CodedError
from zapada.progress import ProgressReporter, parse_line
from zapada.score.harmony import find_key
from zapada.works.multitrack import ChordSpan

SAMPLE_RATE = 22050
BEAT = 0.5
FOUR_BARS = Beats([index * BEAT for index in range(16)], [index * BEAT for index in range(0, 16, 4)])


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


def held(pitches: tuple[int, ...], start: float = 0.0, end: float = 8.0) -> list[tuple[int, float, float]]:
    return [(pitch, start, end) for pitch in pitches]


def on_every_beat(pitch: int, beats: int = 16) -> list[tuple[int, float, float]]:
    return [(pitch, index * BEAT, (index + 1) * BEAT) for index in range(beats)]


def part(track: str, role: PartRole, notes: list[tuple[int, float, float]], prior: float = 1.0) -> PartNotes:
    return PartNotes(track, role, np.array([note[0] for note in notes]), np.array([note[1] for note in notes], float),
                     np.array([note[2] for note in notes], float), np.full(len(notes), 90.0), prior)


def levels(parts: list[PartNotes], chroma=None, duration: float = 8.0):
    general, expanded, _key, _reliabilities = read_two_levels(chroma, parts, FOUR_BARS, duration)
    return ([(segment.symbol, segment.start, segment.end) for segment in general],
            [(segment.symbol, segment.start, segment.end) for segment in expanded])


def test_the_chroma_of_a_c_chord_has_its_notes_in_the_treble_and_its_root_in_the_bass():
    samples = chord_audio([C_MAJOR], 3.0)
    chroma = nnls_chroma.compute_nnls_chroma(samples, SAMPLE_RATE)
    treble = np.roll(chroma.treble.mean(axis=0), A_PITCH_CLASS)
    bass = np.roll(chroma.bass.mean(axis=0), A_PITCH_CLASS)
    assert {int(index) for index in np.argsort(treble)[-3:]} >= {0, 4, 7}
    assert int(np.argmax(bass)) == 0
    assert chroma.tuning_hz == pytest.approx(440.0, abs=3.0)


def test_the_beat_grid_follows_the_beats_and_marks_the_downbeats():
    grid = build_beat_grid(FOUR_BARS.beats, FOUR_BARS.downbeats, 8.0)
    assert len(grid) == 16
    assert grid.starts[0] == 0.0 and grid.ends[-1] == pytest.approx(8.0)
    assert grid.is_downbeat.tolist() == [index % 4 == 0 for index in range(16)]
    halves, _ = grid.halves()
    assert len(halves) == 32 and halves.ends[0] == pytest.approx(BEAT / 2)


def test_without_beats_the_grid_is_a_fixed_one_over_the_whole_song():
    grid = build_beat_grid([], [], 3.0)
    assert grid.starts[0] == 0.0 and grid.ends[-1] == pytest.approx(3.0)
    assert not grid.is_downbeat.any()


def test_the_evidence_of_the_notes_weighs_the_accompaniment_and_takes_the_root_from_the_bass():
    grid = build_beat_grid(FOUR_BARS.beats, FOUR_BARS.downbeats, 8.0)
    parts = [part("piano", PartRole.ACCOMPANIMENT, held((60, 64, 67))),
             part("bass", PartRole.BASS, on_every_beat(40))]
    evidence = gather_evidence(None, parts, grid, FusionWeights())
    treble = evidence.notes_treble.profiles[0]
    assert {int(index) for index in np.argsort(treble)[-3:]} == {0, 4, 7}
    assert int(np.argmax(evidence.notes_bass.profiles[0])) == 4
    assert evidence.audio_treble.confidence.max() == 0
    assert set(evidence.reliabilities) == {"piano", "bass"}


def test_a_part_that_contradicts_the_audio_is_trusted_less():
    samples = chord_audio([C_MAJOR] * 4)
    chroma = nnls_chroma.compute_nnls_chroma(samples, SAMPLE_RATE)
    grid = build_beat_grid(FOUR_BARS.beats, FOUR_BARS.downbeats, 8.0)
    agreeing = part("piano", PartRole.ACCOMPANIMENT, held((60, 64, 67)))
    wrong = part("guitar", PartRole.ACCOMPANIMENT, held((61, 66, 70)))
    reliabilities = gather_evidence(chroma, [agreeing, wrong], grid, FusionWeights()).reliabilities
    assert reliabilities["piano"] > reliabilities["guitar"]


def test_a_bass_on_the_root_agrees_with_the_mix_as_much_as_the_full_chord():
    mix = np.zeros((2, 12))
    mix[:, [0, 4, 7]] = (0.5, 0.3, 0.2)
    reference = SourceEvidence(mix, np.ones(2))
    root = np.zeros((2, 12))
    root[:, 0] = 1.0
    chord = np.zeros((2, 12))
    chord[:, [0, 4, 7]] = 1.0
    wrong = np.zeros((2, 12))
    wrong[:, [1, 6]] = 1.0
    assert agreement(root, reference) == pytest.approx(1.0)
    assert agreement(chord, reference) == pytest.approx((1.0 + 0.6 + 0.4) / 3)
    assert agreement(wrong, reference) == 0.0
    assert agreement(root, SourceEvidence.empty(2)) == 0.0


def test_a_held_seventh_chord_with_a_passing_ninth_stays_general_and_shows_the_ninth_expanded():
    parts = [part("piano", PartRole.ACCOMPANIMENT, [*held((57, 60, 64, 67)), (71, 3.0, 4.0)]),
             part("bass", PartRole.BASS, on_every_beat(45))]
    general, expanded = levels(parts)
    assert general == [("Am7", 0.0, 8.0)]
    assert ("Am9", 3.0, 4.0) in expanded
    assert [symbol for symbol, _, _ in expanded] == ["Am7", "Am9", "Am7"]


def test_a_triad_with_a_passing_added_ninth_shows_add9_only_in_the_expanded_level():
    parts = [part("piano", PartRole.ACCOMPANIMENT, [*held((57, 60, 64)), (71, 3.0, 4.0)]),
             part("bass", PartRole.BASS, on_every_beat(45))]
    general, expanded = levels(parts)
    assert general == [("Am", 0.0, 8.0)]
    assert ("Amadd9", 3.0, 4.0) in expanded


def test_a_ninth_shorter_than_a_beat_is_a_passing_note_and_not_a_color():
    parts = [part("piano", PartRole.ACCOMPANIMENT, [*held((57, 60, 64, 67)), (71, 3.0, 3.25)]),
             part("bass", PartRole.BASS, on_every_beat(45))]
    _general, expanded = levels(parts)
    assert expanded == [("Am7", 0.0, 8.0)]


def test_a_ninth_that_only_the_melody_holds_is_not_a_color():
    parts = [part("piano", PartRole.ACCOMPANIMENT, held((57, 60, 64, 67))),
             part("bass", PartRole.BASS, on_every_beat(45)),
             part("voice", PartRole.MELODY, [(71, 2.0, 4.0)])]
    _general, expanded = levels(parts)
    assert [symbol for symbol, _, _ in expanded] == ["Am7"]


def test_a_bar_holds_at_most_two_colors_of_its_chord():
    colors = [(71 if index % 2 == 0 else 74, 2.0 + index * BEAT, 2.5 + index * BEAT) for index in range(4)]
    parts = [part("piano", PartRole.ACCOMPANIMENT, [*held((57, 60, 64)), *colors]),
             part("bass", PartRole.BASS, on_every_beat(45))]
    general, expanded = levels(parts)
    assert general == [("Am", 0.0, 8.0)]
    assert sum(1 for symbol, start, end in expanded if symbol != "Am" and start < 4.0 and end > 2.0) <= 2


def test_short_colors_go_back_to_the_chord_and_a_crowded_bar_keeps_its_two_longest():
    assert drop_short_spans(np.array([0, 0, 1, 0, 2, 2, 0, 0])).tolist() == [0, 0, 0, 0, 2, 2, 0, 0]
    path = np.array([1, 1, 1, 0, 2, 2, 3, 3, 3, 3, 0, 0, 0, 0, 0, 0])
    bars = np.repeat([0, 1], 8)
    assert limit_colors(path, bars).tolist() == [1, 1, 1, 0, 0, 0, 3, 3, 3, 3, 0, 0, 0, 0, 0, 0]


def test_the_bass_on_the_third_gives_the_inversion():
    parts = [part("piano", PartRole.ACCOMPANIMENT, held((60, 64, 67))),
             part("bass", PartRole.BASS, on_every_beat(40))]
    general, _ = levels(parts)
    assert general == [("C/E", 0.0, 8.0)]


def test_melody_notes_outside_the_chord_do_not_change_it():
    melody = [(pitch, index * BEAT, (index + 1) * BEAT)
              for index, pitch in enumerate((74, 77, 78, 81, 83, 77, 74, 73, 71, 69, 66, 65, 74, 77, 78, 81))]
    parts = [part("piano", PartRole.ACCOMPANIMENT, held((60, 64, 67))),
             part("bass", PartRole.BASS, on_every_beat(36)),
             part("sax", PartRole.MELODY, melody)]
    general, expanded = levels(parts)
    assert general == [("C", 0.0, 8.0)]
    assert expanded == [("C", 0.0, 8.0)]


def test_the_chords_change_on_the_bar_and_each_expanded_span_points_to_its_general_chord():
    parts = [part("piano", PartRole.ACCOMPANIMENT, held((60, 64, 67), 0.0, 4.0) + held((55, 59, 62, 65), 4.0, 8.0)),
             part("bass", PartRole.BASS, on_every_beat(36, 8) + [(43, 4.0 + index * BEAT, 4.5 + index * BEAT)
                                                                for index in range(8)])]
    general, expanded, _key, _ = read_two_levels(None, parts, FOUR_BARS, 8.0)
    assert [(segment.symbol, segment.start) for segment in general] == [("C", 0.0), ("G7", 4.0)]
    assert [(segment.symbol, segment.general) for segment in expanded] == [("C", 0), ("G7", 1)]


def test_without_parts_the_chords_come_from_the_audio_alone():
    samples = chord_audio([C_MAJOR, C_MAJOR, G_SEVENTH, G_SEVENTH])
    chroma = nnls_chroma.compute_nnls_chroma(samples, SAMPLE_RATE)
    general, _ = levels([], chroma)
    assert [symbol for symbol, _, _ in general] == ["C", "G7"]
    assert general[1][1] == pytest.approx(4.0)


def test_without_parts_or_beats_the_analysis_of_a_wave_file_writes_a_document_the_app_can_read(tmp_path):
    import soundfile
    audio_file = tmp_path / "audio.wav"
    # Without beats a change costs the same on every step, so each chord lasts two bars of 120 bpm.
    soundfile.write(audio_file, chord_audio([C_MAJOR, G_SEVENTH, C_MAJOR], seconds_each=4.0), SAMPLE_RATE)
    stream = io.StringIO()
    document = analyze_chords(audio_file, ProgressReporter(stream))
    assert [segment.symbol for segment in document.general] == ["C", "G7", "C"]
    assert document.parts == {}
    events = [parse_line(line) for line in stream.getvalue().splitlines()]
    assert {"event": "device", "step": "chroma", "device": "cpu"} in events
    chords_file = tmp_path / "chords.json"
    write_chords_file(chords_file, document)
    read_back = read_chords_file(chords_file)
    assert [segment.symbol for segment in read_back.general] == ["C", "G7", "C"]
    assert read_back.expanded == document.expanded
    assert read_back.key == document.key
    payload = json.loads(chords_file.read_text(encoding="utf-8"))
    assert payload["version"] == 2 and payload["engine"] == "zapada-hybrid"


def test_the_document_keeps_both_levels_the_parts_and_the_passing_chords(tmp_path):
    general = [ChordSegment(0.0, 4.0, "Am7", 9, None, "m7"), ChordSegment(4.0, 8.0, "C/E", 0, 4, "")]
    expanded = [ExpandedSegment(0.0, 3.0, "Am7", 9, None, "m7", 0, False),
                ExpandedSegment(3.0, 4.0, "E7", 4, None, "7", 0, True),
                ExpandedSegment(4.0, 8.0, "Cadd9/E", 0, 4, "add9", 1, False)]
    chords_file = tmp_path / "chords.json"
    write_chords_file(chords_file, ChordsDocument("A minor", 440.0, general, expanded, "harmonic",
                                                  {"piano": "accompaniment", "bass": "bass"}))
    read_back = read_chords_file(chords_file)
    assert read_back.general == general and read_back.expanded == expanded
    assert read_back.parts == {"piano": "accompaniment", "bass": "bass"} and read_back.audio == "harmonic"
    assert read_back.segments(LEVEL_EXPANDED)[1].is_passing


def test_an_expanded_chord_outside_the_general_ones_is_unreadable(tmp_path):
    chords_file = tmp_path / "chords.json"
    write_chords_file(chords_file, ChordsDocument(None, 440.0, [ChordSegment(0.0, 1.0, "C", 0, None, "")],
                                                  [ExpandedSegment(0.0, 1.0, "C", 0, None, "", 3, False)]))
    with pytest.raises(CodedError) as caught:
        read_chords_file(chords_file)
    assert caught.value.info.code == "chords-unreadable"


def test_an_unreadable_audio_is_a_coded_error(tmp_path):
    (tmp_path / "audio.wav").write_bytes(b"not audio")
    with pytest.raises(CodedError) as caught:
        analyze_chords(tmp_path / "audio.wav", ProgressReporter())
    assert caught.value.info.code == "chords-failed"


def test_a_chords_file_with_another_version_is_outdated(tmp_path):
    chords_file = tmp_path / "chords.json"
    chords_file.write_text(json.dumps({"version": 1, "chords": []}), encoding="utf-8")
    with pytest.raises(CodedError) as caught:
        read_chords_file(chords_file)
    assert caught.value.info.code == "outdated-format" and caught.value.info.params["version"] == "1"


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


def test_equal_expanded_neighbours_of_different_general_chords_stay_apart():
    first = ExpandedSegment(0, 1, "C", 0, None, "", 0, False)
    merged = merge_equal_chords([first, ExpandedSegment(1, 2, "C", 0, None, "", 1, False)])
    assert len(merged) == 2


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
    assert ChordsDocument(None, 440.0).general == []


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
