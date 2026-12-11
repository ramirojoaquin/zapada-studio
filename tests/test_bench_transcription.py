"""Reading of the annotations and measures of scripts/bench-transcription.py (TRN-02, TRN-03)."""
import importlib.util
import sys
from pathlib import Path

import mido
import numpy as np
import pytest

pytest.importorskip("mir_eval")

BENCH_PATH = Path(__file__).resolve().parents[1] / "scripts" / "bench-transcription.py"


@pytest.fixture(scope="module")
def bench():
    spec = importlib.util.spec_from_file_location("bench_transcription_under_test", BENCH_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    yield module
    del sys.modules[spec.name]


def write_string_midi(path: Path, notes_by_string: dict[str, list[tuple[int, int, int]]]) -> None:
    """A MIDI like those of Guitar-TECHS: tempo in the first track and one track per string (start and end in ticks)."""
    midi = mido.MidiFile(type=1, ticks_per_beat=960)
    tempo_track = mido.MidiTrack([mido.MetaMessage("set_tempo", tempo=1_000_000, time=0)])
    midi.tracks.append(tempo_track)
    for name, notes in notes_by_string.items():
        track = mido.MidiTrack([mido.MetaMessage("track_name", name=name, time=0)])
        events = sorted([(start, "note_on", pitch) for pitch, start, _ in notes]
                        + [(end, "note_off", pitch) for pitch, _, end in notes])
        tick = 0
        for at, kind, pitch in events:
            track.append(mido.Message(kind, note=pitch, velocity=90 if kind == "note_on" else 0, time=at - tick))
            tick = at
        midi.tracks.append(track)
    midi.save(str(path))


def test_string_midi_gives_seconds_pitch_and_string(bench, tmp_path):
    path = tmp_path / "midi_take.mid"
    # At 1 quarter note per second: 960 ticks = 1 s. The high e is string 5 and the low E is string 0.
    write_string_midi(path, {"e": [(64, 960, 1920)], "E": [(40, 0, 480), (43, 480, 960)], "solo": [(70, 0, 10)]})
    reference = bench.read_string_midi(path)
    assert reference.intervals.tolist() == [[0.0, 0.5], [0.5, 1.0], [1.0, 2.0]]
    assert reference.pitches.tolist() == [40.0, 43.0, 64.0]
    assert reference.strings.tolist() == [0, 0, 5]


def test_onset_hz_duration_rows(bench, tmp_path):
    path = tmp_path / "notes.csv"
    path.write_text("1.0,440.0,0.5\n0.2,220.0,0.3\nbad line\n", encoding="utf-8")
    reference = bench.read_onset_hz_duration(path, ",")
    assert reference.intervals == pytest.approx(np.array([[0.2, 0.5], [1.0, 1.5]]))
    assert reference.pitches == pytest.approx([57.0, 69.0])


def test_idmt_bass_strings_start_at_zero(bench, tmp_path):
    path = tmp_path / "001_note_parameters.csv"
    path.write_text("0,0.7,43,3,5,MU,VI,4,25\n0.8,1.0,28,1,0,FS,NO,0,0\n", encoding="utf-8")
    reference = bench.read_idmt_bass_notes(path)
    assert reference.pitches.tolist() == [43.0, 28.0]
    assert reference.strings.tolist() == [2, 0]


def test_perfect_estimate_scores_one_and_octave_error_scores_zero(bench):
    reference = bench.reference_from_rows([(0.0, 0.5, 60.0), (0.5, 1.0, 62.0)])
    exact = [{"start": 0.0, "end": 0.5, "pitch": 60}, {"start": 0.5, "end": 1.0, "pitch": 62}]
    octave = [{**note, "pitch": note["pitch"] + 12} for note in exact]
    assert bench.score_notes(reference, exact)["note_offset_f1"] == pytest.approx(1.0)
    scores = bench.score_notes(reference, octave)
    assert scores["onset_f1"] == pytest.approx(1.0)
    assert scores["note_f1"] == 0.0
    assert bench.score_notes(reference, [])["note_f1"] == 0.0


def test_app_rules_keep_one_voice_in_range(bench):
    from zapada.instruments.catalog import load_catalog

    flute = load_catalog().get("flute")
    events = [{"pitch": 72, "start": 0.0, "end": 1.0, "amplitude": 0.8},
              {"pitch": 84, "start": 0.2, "end": 0.6, "amplitude": 0.2},  # inner harmonic and weaker
              {"pitch": 40, "start": 1.0, "end": 2.0, "amplitude": 0.9}]  # outside the range of the flute
    assert [note["pitch"] for note in bench.apply_app_rules(events, flute)] == [72]


def test_candidate_with_most_covered_notes_is_chosen(bench):
    from zapada.instruments.catalog import load_catalog

    track = bench.Track("t", "set", "voice", "Voz", bench.VOICE_CANDIDATES, Path("x.wav"), lambda: None)
    low_voice = bench.reference_from_rows([(index, index + 0.5, 43.0 + index % 5) for index in range(10)])
    assert bench.choose_instrument(track, low_voice, load_catalog()).id == "bass"


def test_tablature_counts_the_string_that_was_played(bench):
    from zapada.instruments.catalog import load_catalog

    guitar = load_catalog().get("guitar")
    # The open 4th (string 2, D) and the same D on fret 5 of the fifth (string 1): 2 notes, one on each string.
    reference = bench.reference_from_rows([(0.0, 0.5, 50.0), (1.0, 1.5, 50.0)], [2, 1])
    counts = bench.score_tablature(reference, guitar)
    assert counts["tab_notes"] == 2
    assert counts["tab_compared"] == 2
    assert counts["tab_right"] == counts["tab_lowest_fret_right"] == 1


def test_tablature_skips_notes_below_their_open_string(bench):
    from zapada.instruments.catalog import load_catalog

    guitar = load_catalog().get("guitar")
    reference = bench.reference_from_rows([(0.0, 0.5, 45.0), (1.0, 1.5, 50.0)], [2, 2])  # A on the D string
    assert bench.score_tablature(reference, guitar)["tab_notes"] == 1
