import mido
import pytest
from midi_reading import read_midi_file, ticks_to_seconds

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


GLIDE = {"start": 0.5, "end": 0.564, "from": 60, "to": 65, "step": 0.016, "cents": [0, 100, 250, 400, 480]}


def glide_notes() -> list[dict]:
    return [{"pitch": 60, "start": 0.0, "end": 0.55, "velocity": 90, "hand": None, "glide": GLIDE},
            {"pitch": 65, "start": 0.55, "end": 1.0, "velocity": 90, "hand": None}]


def test_a_glide_keeps_through_the_notes_file_and_an_invalid_one_is_left_out(tmp_path):
    path = tmp_path / "track-violin.notes.json"
    notes = [*glide_notes(), {"pitch": 67, "start": 1.0, "end": 1.5, "velocity": 90, "hand": None, "glide": "x"}]
    notes_io.write_notes_file(path, "track-violin", notes, [])
    read, _ = notes_io.read_notes_file(path)
    assert read[0]["glide"] == GLIDE and "glide" not in read[1] and "glide" not in read[2]


def test_the_midi_carries_the_glides_as_pitch_bend_with_its_range_set_by_rpn(tmp_path):
    path = tmp_path / "track-violin.mid"
    notes_io.write_midi_file(path, glide_notes(), [])
    track = mido.MidiFile(str(path)).tracks[1]
    rpn = [(message.control, message.value) for message in track if message.type == "control_change"]
    assert rpn == [(101, 0), (100, 0), (6, notes_io.BEND_RANGE_SEMITONES), (38, 0), (101, 127), (100, 127)]
    tick, bends = 0, []
    for message in track:
        tick += message.time
        if message.type == "pitchwheel":
            bends.append((ticks_to_seconds(tick), message.pitch * notes_io.BEND_RANGE_SEMITONES / 8192))
    # Over the note it leaves the bend follows the curve; from the note it arrives at, the curve over that note, and
    # after the glide it comes back to 0.
    expected = [(0.5, 0.0), (0.516, 1.0), (0.532, 2.5), (0.548, 4.0), (0.564, -0.2), (0.564, 0.0)]
    assert [(round(seconds, 3), round(semitones, 2)) for seconds, semitones in bends] == expected
    read, _ = read_midi_file(path)
    assert [(note["pitch"], note["start"], note["end"]) for note in read] == [(60, 0.0, 0.55), (65, 0.55, 1.0)]


def test_a_midi_without_glides_has_no_bend_nor_rpn(tmp_path):
    path = tmp_path / "track-bass.mid"
    notes_io.write_midi_file(path, [{"pitch": 40, "start": 0.0, "end": 0.5, "velocity": 90}], [])
    assert {message.type for message in mido.MidiFile(str(path)).tracks[1]} == {"note_on", "note_off", "end_of_track"}
