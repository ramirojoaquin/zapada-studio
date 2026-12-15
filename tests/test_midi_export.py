"""MIDI of all the parts of a work, read back with mido and with music21."""
import mido
import pytest
from sample_work import make_sample_work

from zapada.works.midi_export import ExportError, export_work_midi
from zapada.works.work import WorkPaths


def test_the_midi_has_one_track_per_leaf_with_notes_named_as_the_tree_and_the_markers(tmp_path):
    paths = make_sample_work(tmp_path / "work")
    destination = tmp_path / "out" / "work.mid"
    assert export_work_midi(paths.root, destination) == 2
    midi = mido.MidiFile(str(destination))
    assert midi.type == 1 and len(midi.tracks) == 3
    names = [next(message.name for message in track if message.type == "track_name") for track in midi.tracks[1:]]
    assert names == ["Drums", "Bass"]
    markers = [message.text for message in midi.tracks[0] if message.type == "marker"]
    assert markers == ["Intro", "Chorus"]
    drums, bass = midi.tracks[1], midi.tracks[2]
    assert [message.note for message in bass if message.type == "note_on"] == [40, 43]
    assert {message.channel for message in drums if message.type == "note_on"} == {9}


def test_the_midi_tracks_take_the_names_the_app_passes(tmp_path):
    """The app names each part in the person's language (`export-work --part-name track=name`)."""
    from zapada.works import export_job

    paths = make_sample_work(tmp_path / "work")
    destination = tmp_path / "work.mid"
    arguments = [str(paths.root), "--format", "midi", "--output", str(destination), "--part-name", "bass=Bajo"]
    assert export_job.main(arguments) == 0
    midi = mido.MidiFile(str(destination))
    names = [next(message.name for message in track if message.type == "track_name") for track in midi.tracks[1:]]
    assert names == ["Drums", "Bajo"]


def test_the_midi_opens_in_music21_with_one_part_per_track(tmp_path):
    from music21 import converter
    paths = make_sample_work(tmp_path / "work")
    export_work_midi(paths.root, tmp_path / "work.mid")
    score = converter.parse(str(tmp_path / "work.mid"))
    assert len(score.parts) == 2


def test_a_work_without_notes_is_a_coded_error(tmp_path):
    paths = WorkPaths(tmp_path)
    paths.midi_dir.mkdir(parents=True)
    with pytest.raises(ExportError) as error:
        export_work_midi(tmp_path, tmp_path / "work.mid")
    assert error.value.info.code == "export-no-notes"


def test_a_failed_write_leaves_nothing_in_the_chosen_folder(tmp_path, monkeypatch):
    paths = make_sample_work(tmp_path / "work")
    destination = tmp_path / "out" / "work.mid"

    def fail_after_writing(self, filename):
        with open(filename, "wb") as file:
            file.write(b"MThd")
        raise OSError("disk full")

    monkeypatch.setattr(mido.MidiFile, "save", fail_after_writing)
    with pytest.raises(ExportError):
        export_work_midi(paths.root, destination)
    assert list(destination.parent.iterdir()) == []


def test_cancelling_an_export_removes_its_temporary(tmp_path, monkeypatch):
    import signal

    from zapada.works import export_job
    paths = make_sample_work(tmp_path / "work")
    destination = tmp_path / "out" / "work.mid"

    def cancel_while_writing(self, filename):
        with open(filename, "wb") as file:
            file.write(b"MThd")
        signal.raise_signal(signal.SIGTERM)

    monkeypatch.setattr(mido.MidiFile, "save", cancel_while_writing)
    previous = signal.getsignal(signal.SIGTERM)
    try:
        code = export_job.main([str(paths.root), "--format", "midi", "--output", str(destination)])
    finally:
        signal.signal(signal.SIGTERM, previous)
    assert code == 1 and list(destination.parent.iterdir()) == []


def test_only_the_chosen_tracks_go_in_the_midi(tmp_path):
    from zapada.works import export_job

    paths = make_sample_work(tmp_path / "work")
    destination = tmp_path / "bass.mid"
    arguments = [str(paths.root), "--format", "midi", "--output", str(destination), "--track", "bass"]
    assert export_job.main(arguments) == 0
    midi = mido.MidiFile(str(destination))
    names = [next(message.name for message in track if message.type == "track_name") for track in midi.tracks[1:]]
    assert names == ["Bass"]


def test_choosing_tracks_without_notes_is_a_coded_error(tmp_path):
    paths = make_sample_work(tmp_path / "work")
    with pytest.raises(ExportError) as error:
        export_work_midi(paths.root, tmp_path / "none.mid", tracks=["vocals"])
    assert error.value.info.code == "export-no-notes"


def test_the_midi_tree_marks_the_parts_with_notes(tmp_path):
    from zapada.works.midi_export import midi_tracks

    paths = make_sample_work(tmp_path / "work")
    tracks = midi_tracks(paths.root)
    assert [node.id for node in tracks.tree] == ["drums", "bass"]
    assert tracks.with_notes == {"drums", "bass"}


def test_the_midi_tempo_follows_the_detected_beats(tmp_path):
    """Every detected beat (analysis/beats.json) falls on a quarter note of the MIDI; a tempo change follows it."""
    from zapada.score.beat_map import write_beats_file
    from zapada.transcription.notes_io import seconds_to_ticks
    from zapada.works.midi_export import read_work_tempo_map, tempo_map_from_beats

    paths = make_sample_work(tmp_path / "work")
    assert read_work_tempo_map(paths.root, "bass").points == [(0.0, 120.0)]
    beats = [0.3 + 0.6 * index for index in range(40)]
    write_beats_file(paths.beats_file, beats, beats[::4])
    tempo_map = read_work_tempo_map(paths.root, "bass")
    assert [round(seconds_to_ticks(beat, tempo_map) / 480, 3) for beat in beats[:5]] == [0.5, 1.5, 2.5, 3.5, 4.5]
    assert {round(bpm, 3) for _quarter, bpm in tempo_map.points} == {100.0}

    destination = tmp_path / "work.mid"
    export_work_midi(paths.root, destination)
    tempos = [message.tempo for message in mido.MidiFile(str(destination)).tracks[0] if message.type == "set_tempo"]
    assert [round(mido.tempo2bpm(tempo), 2) for tempo in tempos] == [100.0]

    changing = tempo_map_from_beats([1.0, 1.5, 2.0, 2.4, 2.8])
    assert [round(changing.seconds_at(quarter), 6) for quarter in (2.0, 3.0, 4.0, 5.0, 6.0)] == [1.0, 1.5, 2.0, 2.4,
                                                                                               2.8]
    assert tempo_map_from_beats([1.0]) is None and tempo_map_from_beats([1.0, 1.0]) is None
