"""The transcribed parts of a work as evidence for the chords: their role and the notes the chords read."""
import json

from test_parts import BAND, make_work

from zapada.chords.evidence import PartRole
from zapada.chords.harmony_parts import ENGINE_PRIORS, harmony_parts, notes_input_files, part_role, read_part_notes
from zapada.transcription.track_notes import record_track, write_track_notes


def test_each_part_gets_its_role_by_what_it_is():
    assert part_role("drums", "drum-kit", "drum-hits", 1) is None
    assert part_role("other/percussion", "percussion", "percussion-hits", 1) is None
    assert part_role("lead_vocals", "tenor", "monophonic", 1) == PartRole.MELODY
    assert part_role("bass", "bass-4-string", "monophonic", 1) == PartRole.BASS
    assert part_role("other/brass", "tuba", "monophonic", 1) == PartRole.BASS
    assert part_role("other/woodwind", "flute", "monophonic", 1) == PartRole.MELODY
    assert part_role("other/strings", "violin", "monophonic", 3) == PartRole.ACCOMPANIMENT
    assert part_role("backing_vocals", "choir", "monophonic", 3) == PartRole.ACCOMPANIMENT
    assert part_role("guitar", "guitar", "polyphonic", 1) == PartRole.ACCOMPANIMENT


def test_the_chords_read_the_notes_of_the_parts_with_a_role_and_leave_out_the_drums(tmp_path):
    paths = make_work(tmp_path, BAND)
    paths.midi_dir.mkdir(parents=True)
    notes = [{"pitch": 60, "start": 0.0, "end": 1.0, "velocity": 80}]
    for track, entry in (("guitar", {"instrument": "guitar", "mode": "polyphonic", "engine": "basic-pitch"}),
                         ("bass", {"instrument": "bass-4-string", "mode": "monophonic", "engine": "swift-f0"}),
                         ("drums", {"instrument": "drum-kit", "mode": "drum-hits"})):
        write_track_notes(paths.notes_file(f"track-{track}"), f"track-{track}", notes, None)
        record_track(paths, track, entry)
    roles = {part.track: part.role for part in harmony_parts(paths)}
    assert roles["guitar"] == PartRole.ACCOMPANIMENT and roles["bass"] == PartRole.BASS
    assert roles["lead_vocals"] == PartRole.MELODY and "drums" not in roles
    read = {part.track: part for part in read_part_notes(paths)}
    # Only the parts with notes are read; each with the trust of its engine.
    assert set(read) == {"guitar", "bass"}
    assert read["guitar"].prior == ENGINE_PRIORS["basic-pitch"] and read["guitar"].pitches.tolist() == [60]
    assert paths.notes_file("track-guitar") in notes_input_files(paths)
    assert paths.notes_file("track-drums") not in notes_input_files(paths)


def test_unreadable_notes_leave_the_part_out(tmp_path):
    paths = make_work(tmp_path, BAND)
    paths.midi_dir.mkdir(parents=True)
    paths.notes_file("track-guitar").write_text(json.dumps({"version": 99}), encoding="utf-8")
    record_track(paths, "guitar", {"instrument": "guitar", "mode": "polyphonic", "engine": "basic-pitch"})
    assert read_part_notes(paths) == []
