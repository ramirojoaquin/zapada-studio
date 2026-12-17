import mido
import pytest
from midi_reading import read_midi_file

from zapada.errors import CodedError
from zapada.transcription import notes_io

NOTES = [
    {"pitch": 64, "start": 1.0, "end": 1.5, "velocity": 90, "hand": None},
    {"pitch": 60, "start": 0.5, "end": 2.0, "velocity": None, "hand": "L"},
]
PEDAL = [{"start": 0.25, "end": 1.75}]


def test_notes_file_round_trip(tmp_path):
    path = tmp_path / "a.notes.json"
    notes_io.write_notes_file(path, "audio", NOTES, PEDAL)
    notes, pedal = notes_io.read_notes_file(path)
    assert [n["pitch"] for n in notes] == [60, 64]
    assert notes[0]["velocity"] is None and notes[0]["hand"] == "L"
    assert pedal == PEDAL


def test_unsupported_version_is_rejected(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('{"version": 2, "notes": []}', encoding="utf-8")
    with pytest.raises(CodedError) as caught:
        notes_io.read_notes_file(path)
    assert caught.value.info.code == "outdated-format" and caught.value.info.params["version"] == "2"


def test_midi_conventions(tmp_path):
    path = tmp_path / "a.mid"
    notes_io.write_midi_file(path, NOTES, PEDAL)
    midi = mido.MidiFile(path)
    assert midi.type == 1 and midi.ticks_per_beat == 480
    tempo = [m for m in midi.tracks[0] if m.type == "set_tempo"]
    assert tempo[0].tempo == 500_000
    assert any(m.type == "control_change" and m.control == 64 for m in midi.tracks[1])


def test_midi_round_trip_keeps_timing_and_default_velocity(tmp_path):
    path = tmp_path / "a.mid"
    notes_io.write_midi_file(path, NOTES, PEDAL)
    notes, pedal = read_midi_file(path)
    by_pitch = {n["pitch"]: n for n in notes}
    assert by_pitch[64]["start"] == pytest.approx(1.0, abs=0.002)
    assert by_pitch[60]["velocity"] == notes_io.DEFAULT_VELOCITY
    assert pedal[0]["end"] == pytest.approx(1.75, abs=0.002)


def test_tick_conversion_is_960_per_second():
    assert notes_io.seconds_to_ticks(1.0) == 960
    assert notes_io.seconds_to_ticks(0.5) == 480


@pytest.mark.parametrize("content", ["{broken", "[]", '{"version": 1}', '{"version": 1, "notes": {}}',
                                     '{"version": 1, "notes": [], "pedal": 3}'])
def test_a_notes_file_of_the_wrong_shape_is_notes_unreadable(tmp_path, content):
    path = tmp_path / "piano-stem.notes.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(CodedError) as caught:
        notes_io.read_notes_file(path)
    assert caught.value.info.code == "notes-unreadable"


def test_a_joined_note_keeps_its_pieces_through_the_notes_file(tmp_path):
    path = tmp_path / "track-violin.notes.json"
    notes_io.write_notes_file(path, "track-violin", [{**NOTES[0], "pieces": 3}, {**NOTES[1], "pieces": 1}], [])
    notes, _pedal = notes_io.read_notes_file(path)
    assert notes[1]["pieces"] == 3 and "pieces" not in notes[0]
    assert notes_io.pieces_of(notes[1]) == 3 and notes_io.pieces_of(notes[0]) == 1
