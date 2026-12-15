import os
from pathlib import Path

import mido
from midi_reading import read_midi_file

from zapada.app.viewers.note_sources import read_note_source
from zapada.transcription.hand_overrides import HandOverride, HandOverrideSet
from zapada.transcription.notes_io import (
    convert_notes_file_to_midi,
    hands_file_for,
    read_hand_overrides,
    save_hand_overrides,
    write_midi_file,
    write_notes_file,
)


def note(pitch, start, hand="R"):
    return {"pitch": pitch, "start": start, "end": start + 0.5, "velocity": 80, "hand": hand}


def test_apply_changes_only_the_matching_note():
    overrides = HandOverrideSet([HandOverride(60, 1.0, "L")])
    notes = [note(60, 1.001), note(60, 2.0), note(62, 1.0)]
    assert [n["hand"] for n in overrides.apply(notes)] == ["L", "R", "R"]
    assert notes[0]["hand"] == "R"


def test_a_correction_applies_to_a_single_note():
    overrides = HandOverrideSet([HandOverride(60, 1.0, "L")])
    notes = [note(60, 1.0), note(60, 1.02)]
    assert [n["hand"] for n in overrides.apply(notes)].count("L") == 1


def test_set_hand_replaces_and_removes():
    overrides = HandOverrideSet()
    overrides.set_hand(60, 1.0, "L")
    overrides.set_hand(60, 1.01, "R")
    assert [entry.hand for entry in overrides.entries()] == ["R"]
    overrides.set_hand(60, 1.0, None)
    assert len(overrides) == 0


def test_vanished_notes_are_kept_and_do_not_break():
    overrides = HandOverrideSet([HandOverride(60, 1.0, "L"), HandOverride(70, 9.0, "L")])
    result = overrides.apply([note(60, 1.0)])
    assert result[0]["hand"] == "L"
    assert len(overrides) == 2


def test_save_and_read(tmp_path: Path):
    notes_path = tmp_path / "piano-stem.notes.json"
    write_notes_file(notes_path, "piano-stem", [note(60, 1.25)], [])
    overrides = HandOverrideSet([HandOverride(60, 1.25, "L")])
    save_hand_overrides(notes_path, overrides, overrides.apply([note(60, 1.25)]))
    assert hands_file_for(notes_path).name == "piano-stem.hands.json"
    assert read_hand_overrides(hands_file_for(notes_path)).entries() == [HandOverride(60, 1.25, "L")]
    save_hand_overrides(notes_path, HandOverrideSet(), [note(60, 1.25)])
    assert not hands_file_for(notes_path).exists()


def test_the_read_source_brings_the_corrected_hands(tmp_path: Path):
    notes_path = tmp_path / "piano-stem.notes.json"
    write_notes_file(notes_path, "piano-stem", [note(60, 1.0), note(72, 2.0)], [])
    save_hand_overrides(notes_path, HandOverrideSet([HandOverride(72, 2.0, "L")]), [])
    data = read_note_source("piano-stem", notes_path, tmp_path / "none.tempo.json")
    assert list(data.arrays.hands) == [1, 2]
    assert len(data.overrides) == 1


def test_export_to_midi_uses_the_corrected_hands(tmp_path: Path):
    notes_path = tmp_path / "piano-stem.notes.json"
    write_notes_file(notes_path, "piano-stem", [note(60, 1.0), note(72, 2.0)], [])
    save_hand_overrides(notes_path, HandOverrideSet([HandOverride(72, 2.0, "L")]), [])
    convert_notes_file_to_midi(notes_path, tmp_path / "out.mid")
    notes, _ = read_midi_file(tmp_path / "out.mid")
    assert {n["pitch"]: n["hand"] for n in notes} == {60: None, 72: "L"}


def test_save_rewrites_the_mid_without_changing_its_date(tmp_path: Path):
    notes_path = tmp_path / "piano-stem.notes.json"
    midi_path = tmp_path / "piano-stem.mid"
    notes = [note(60, 1.0), note(72, 2.0)]
    write_notes_file(notes_path, "piano-stem", notes, [])
    write_midi_file(midi_path, notes, [])
    os.utime(midi_path, ns=(10**18, 10**18))
    overrides = HandOverrideSet([HandOverride(72, 2.0, "L")])
    save_hand_overrides(notes_path, overrides, overrides.apply(notes))
    assert midi_path.stat().st_mtime_ns == 10**18
    assert len(mido.MidiFile(str(midi_path)).tracks) == 3
