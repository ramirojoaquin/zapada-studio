"""Pruebas de rutas de salida y conversión MIDI a notes.json de pdf2midi."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))

from omr_tools.paths import resolve_omr_outputs  # noqa: E402


def test_transcription_folder_uses_the_contract_layout(tmp_path):
    (tmp_path / "obra.json").write_text("{}")
    outputs = resolve_omr_outputs(tmp_path)
    assert outputs.musicxml == tmp_path / "score" / "omr.musicxml"
    assert outputs.midi == tmp_path / "midi" / "omr.mid"
    assert outputs.notes == tmp_path / "midi" / "omr.notes.json"


def test_plain_folder_gets_flat_files(tmp_path):
    outputs = resolve_omr_outputs(tmp_path)
    assert outputs.musicxml == tmp_path / "omr.musicxml"
    assert outputs.midi == tmp_path / "omr.mid"


def test_notes_from_midi_assigns_hands_by_track(tmp_path):
    mido = pytest.importorskip("mido")
    from omr_tools.pdf2midi import notes_from_midi

    midi_file = mido.MidiFile(ticks_per_beat=480)
    tempo_track = mido.MidiTrack([mido.MetaMessage("set_tempo", tempo=500000)])
    right = mido.MidiTrack([mido.Message("note_on", note=72, velocity=80, time=0),
                            mido.Message("note_off", note=72, velocity=0, time=480)])
    left = mido.MidiTrack([mido.Message("note_on", note=48, velocity=60, time=480),
                           mido.Message("note_off", note=48, velocity=0, time=480)])
    midi_file.tracks.extend([tempo_track, right, left])
    path = tmp_path / "x.mid"
    midi_file.save(str(path))
    notes = notes_from_midi(path)
    assert [(n["pitch"], n["hand"], n["start"], n["end"]) for n in notes] == [(72, "R", 0.0, 0.5), (48, "L", 0.5, 1.0)]
