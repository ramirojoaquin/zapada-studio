"""Fingerprints of what a step reads from the steps before it: a step whose inputs were rewritten with the same content
is not outdated and is not redone, and one whose inputs changed is."""
import json

from test_pipeline_state import imported_work, write_file

from zapada import formats
from zapada.works import input_fingerprints, pipeline, step_versions
from zapada.works.input_fingerprints import has_changed_inputs, input_fingerprint, read_recorded_inputs
from zapada.works.media import MediaKind
from zapada.works.pipeline import StageStatus
from zapada.works.step_versions import STEP_VERSIONS

# A curation that kept the bass and discarded the vocals; `drums` is left out (a work without the drums verdict).
CURATION = {"version": formats.CURATION_VERSION, "sensitivity": "normal",
            "mix": {"input_db": -10.0,
                    "stems": [{"stem": "bass", "level_db": -20.0}, {"stem": "vocals", "level_db": -60.0}],
                    "discarded": [{"key": "mix/vocals", "reason": "silent"}]}}


def sections_work(root):
    """A work with chords, lyrics and sections, each with the record of the current version and, in the one of the
    sections, the fingerprint of what it read."""
    paths = imported_work(root)
    write_file(paths.chords_file, '{"version": 1}', 2000)
    write_file(paths.lyrics_file, json.dumps({"version": formats.LYRICS_FORMAT_VERSION}), 2000)
    write_file(paths.structure_file, json.dumps({"version": formats.STRUCTURE_VERSION}), 3000)
    write_record(paths, "structure", with_inputs=True)
    return paths


def write_record(paths, stage, with_inputs):
    record = {"version": STEP_VERSIONS[stage].version, "engine": ""}
    if with_inputs:
        record[input_fingerprints.RECORD_INPUTS_KEY] = input_fingerprint(paths, stage)
    write_file(paths.step_record_file(stage), json.dumps(record), 3000)


def status_of(paths, stage):
    return pipeline.derive_stage_states(paths, MediaKind.VIDEO)[stage].status


def test_the_fingerprint_is_the_same_for_the_same_content_and_changes_with_it(tmp_path):
    paths = sections_work(tmp_path)
    first = input_fingerprint(paths, "structure")
    write_file(paths.chords_file, '{"version": 1}', 9000)
    assert input_fingerprint(paths, "structure") == first
    write_file(paths.chords_file, '{"version": 1, "chords": []}', 9000)
    assert input_fingerprint(paths, "structure") != first


def test_a_step_without_a_fingerprint_reads_as_changed(tmp_path):
    paths = sections_work(tmp_path)
    assert input_fingerprint(paths, "beats") is None
    assert has_changed_inputs(paths, "beats")
    write_record(paths, "structure", with_inputs=False)
    assert read_recorded_inputs(paths, "structure") == ""
    assert has_changed_inputs(paths, "structure")


def test_inputs_rewritten_with_the_same_content_leave_the_step_done(tmp_path):
    paths = sections_work(tmp_path)
    assert status_of(paths, "structure") == StageStatus.DONE
    write_file(paths.lyrics_file, json.dumps({"version": formats.LYRICS_FORMAT_VERSION}), 9000)
    assert paths.lyrics_file.stat().st_mtime > paths.structure_file.stat().st_mtime
    assert status_of(paths, "structure") == StageStatus.DONE


def test_inputs_with_other_content_make_the_step_outdated(tmp_path):
    paths = sections_work(tmp_path)
    write_file(paths.lyrics_file, json.dumps({"version": formats.LYRICS_FORMAT_VERSION, "lines": [1]}), 9000)
    assert status_of(paths, "structure") == StageStatus.OUTDATED


def test_newer_inputs_without_a_recorded_fingerprint_keep_the_step_outdated(tmp_path):
    paths = sections_work(tmp_path)
    write_record(paths, "structure", with_inputs=False)
    write_file(paths.lyrics_file, json.dumps({"version": formats.LYRICS_FORMAT_VERSION}), 9000)
    assert status_of(paths, "structure") == StageStatus.OUTDATED


def test_a_baseline_stores_the_fingerprint_a_record_lacks_and_keeps_its_other_fields(tmp_path):
    paths = sections_work(tmp_path)
    write_record(paths, "structure", with_inputs=False)
    step_versions.record_input_baselines(paths, ["structure", "beats"])
    assert read_recorded_inputs(paths, "structure") == input_fingerprint(paths, "structure")
    assert json.loads(paths.step_record_file("structure").read_text())["version"] == STEP_VERSIONS["structure"].version
    assert not paths.step_record_file("beats").exists()
    assert not has_changed_inputs(paths, "structure")


def test_a_record_keeps_its_fingerprint_when_the_devices_are_added(tmp_path):
    paths = sections_work(tmp_path)
    document = json.loads(paths.step_record_file("structure").read_text())
    document["finished_at"] = "2099-01-01T00:00:00"
    paths.step_record_file("structure").write_text(json.dumps(document))
    assert step_versions.record_step_devices(paths.root, "structure", {"cpu"}, step_versions.datetime(2098, 1, 1))
    assert read_recorded_inputs(paths, "structure") == input_fingerprint(paths, "structure")


def test_a_split_reads_only_the_verdict_on_its_own_track(tmp_path):
    paths = imported_work(tmp_path)
    write_file(paths.curation_file, json.dumps(CURATION))
    vocals, drums = input_fingerprint(paths, "separate-vocals"), input_fingerprint(paths, "separate-drums")
    # A new level for the bass, and a drums verdict, leave the vocals' fingerprint as it was; the drums' one is not.
    changed = {**CURATION, "mix": {**CURATION["mix"], "stems": [{"stem": "bass", "level_db": -18.0},
                                                                   {"stem": "vocals", "level_db": -60.0}]}}
    write_file(paths.curation_file, json.dumps(changed))
    assert input_fingerprint(paths, "separate-vocals") == vocals
    assert input_fingerprint(paths, "separate-drums") == drums
    recovered = {**CURATION, "user_decisions": [{"key": "mix/vocals", "action": "recover"}]}
    write_file(paths.curation_file, json.dumps(recovered))
    assert input_fingerprint(paths, "separate-vocals") != vocals
    assert input_fingerprint(paths, "separate-drums") == drums


def test_the_chords_fingerprint_follows_the_beats_and_the_notes_of_the_parts(tmp_path):
    from test_parts import BAND, make_work

    from zapada.transcription.track_notes import record_track, write_track_notes

    paths = make_work(tmp_path, BAND)
    paths.midi_dir.mkdir(parents=True)
    notes = [{"pitch": 60, "start": 0.0, "end": 1.0, "velocity": 80}]
    write_track_notes(paths.notes_file("track-guitar"), "track-guitar", notes, None)
    record_track(paths, "guitar", {"instrument": "guitar", "mode": "polyphonic", "engine": "basic-pitch"})
    first = input_fingerprint(paths, "chords")
    write_track_notes(paths.notes_file("track-guitar"), "track-guitar", notes, None)
    assert input_fingerprint(paths, "chords") == first
    write_track_notes(paths.notes_file("track-guitar"), "track-guitar", [{**notes[0], "pitch": 62}], None)
    second = input_fingerprint(paths, "chords")
    assert second != first
    write_file(paths.beats_file, "{}")
    assert input_fingerprint(paths, "chords") != second
