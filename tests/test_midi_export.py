"""MIDI of all the parts of a work, read back with mido and with music21."""
import mido
import pytest
from sample_work import make_sample_work

from zapada.works.midi_export import ExportError, export_work_midi
from zapada.works.work import WorkPaths


def test_the_midi_has_one_track_per_part_with_notes_and_the_markers(tmp_path):
    paths = make_sample_work(tmp_path / "work")
    destination = tmp_path / "out" / "work.mid"
    assert export_work_midi(paths.root, destination) == 2
    midi = mido.MidiFile(str(destination))
    assert midi.type == 1 and len(midi.tracks) == 3
    names = [next(message.name for message in track if message.type == "track_name") for track in midi.tracks[1:]]
    assert names == ["drums", "bass"]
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
    assert names == ["drums", "Bajo"]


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
    assert names == ["bass"]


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
