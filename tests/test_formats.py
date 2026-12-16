"""Files of an older format: every reader refuses them with `outdated-format`, the steps that write them start from
scratch, and the pipeline marks the step that made them as outdated."""
import json
import os

import pytest

from zapada import formats
from zapada.chords.document import read_chords_file
from zapada.errors import CodedError
from zapada.separation import recuration, stems
from zapada.separation.curated_tracks import read_curated_tracks, record_curation_decision
from zapada.separation.stem_curation import read_stem_curation
from zapada.structure.document import read_structure_file
from zapada.transcription.note_choices import read_candidates
from zapada.transcription.notes_io import read_notes_file
from zapada.transcription.track_notes import read_current_tracks_manifest, read_tracks_manifest, record_track
from zapada.works.work import WorkPaths

OLD = 3


def write_json(path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def assert_outdated(read, path) -> None:
    with pytest.raises(CodedError) as caught:
        read(path)
    assert caught.value.info.code == formats.OUTDATED_FORMAT
    assert caught.value.info.params == {"path": str(path), "version": str(OLD)}


def test_only_a_declared_other_version_is_an_older_format(tmp_path):
    for payload in ({"version": 1}, {}, []):
        formats.check_format(payload, 1, tmp_path / "a.json")
    for found in (OLD, None, "1"):
        with pytest.raises(CodedError) as caught:
            formats.check_format({"version": found}, 1, tmp_path / "a.json")
        assert formats.is_outdated_format(caught.value)


def test_the_error_is_recognized_as_raised_and_as_it_travels_to_the_interface(tmp_path):
    outdated = formats.outdated_format_error(tmp_path / "a.json", OLD)
    assert formats.is_outdated_format(outdated) and formats.is_outdated_format(outdated.info)
    assert not formats.is_outdated_format(CodedError("curation-unreadable", path=str(tmp_path / "a.json")).info)


def test_a_file_is_outdated_only_when_it_declares_another_version(tmp_path):
    path = tmp_path / "a.json"
    assert not formats.is_format_outdated(path, 1)
    write_json(path, {"version": 1})
    assert not formats.is_format_outdated(path, 1)
    write_json(path, {"version": OLD, "padding": True})
    assert formats.is_format_outdated(path, 1)
    path.write_text("{broken", encoding="utf-8")
    assert not formats.is_format_outdated(path, 1)
    write_json(path, {})
    assert not formats.is_format_outdated(path, 1)


def test_a_rewritten_file_is_read_again(tmp_path):
    path = tmp_path / "a.json"
    write_json(path, {"version": OLD})
    assert formats.is_format_outdated(path, 1)
    write_json(path, {"version": 1})
    os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 1_000_000))
    assert not formats.is_format_outdated(path, 1)


@pytest.mark.parametrize("read", [stems.read_manifest, read_chords_file, read_structure_file, read_notes_file,
                                  read_candidates, recuration.read_curation_payload, read_curated_tracks,
                                  read_stem_curation])
def test_every_reader_refuses_an_older_format(tmp_path, read):
    path = tmp_path / "old.json"
    write_json(path, {"version": OLD})
    assert_outdated(read, path)


def test_an_older_stems_manifest_reads_as_no_manifest(tmp_path):
    write_json(tmp_path / "stems.json", {"version": OLD, "stems": []})
    assert stems.read_manifest_or_none(tmp_path / "stems.json") is None


def test_an_older_tracks_manifest_is_refused_and_written_again_from_scratch(tmp_path):
    paths = WorkPaths(tmp_path)
    write_json(paths.tracks_manifest_file, {"version": OLD, "tracks": {"bass": {"notes": 9}}})
    assert_outdated(lambda _path: read_tracks_manifest(paths), paths.tracks_manifest_file)
    assert read_current_tracks_manifest(paths)["tracks"] == {}
    record_track(paths, "guitar", {"notes": 2})
    assert read_tracks_manifest(paths) == {"version": formats.TRACKS_MANIFEST_VERSION,
                                           "tracks": {"guitar": {"notes": 2}}}


def test_an_older_curation_has_no_decisions_to_keep(tmp_path):
    path = tmp_path / "curation.json"
    write_json(path, {"version": OLD, "user_decisions": [{"key": "other/organ", "action": "remove"}]})
    assert recuration.read_previous_curation_payload(path, {"user_decisions": []}) == {"user_decisions": []}
    assert recuration.read_previous_curation_payload(tmp_path / "missing.json", {}) == {}
    write_json(path, {"version": formats.CURATION_VERSION, "user_decisions": [{"key": "a", "action": "remove"}]})
    assert recuration.read_previous_curation_payload(path, {})["user_decisions"] == [{"key": "a", "action": "remove"}]


def test_a_decision_on_an_older_curation_is_refused_and_leaves_it_as_it_was(tmp_path):
    path = tmp_path / "curation.json"
    write_json(path, {"version": OLD, "user_decisions": []})
    before = path.read_text(encoding="utf-8")
    assert_outdated(lambda target: record_curation_decision(target, "other/organ", "remove"), path)
    assert path.read_text(encoding="utf-8") == before


def test_an_older_spectrogram_shows_as_no_analysis(tmp_path):
    from zapada.app.viewers.piano.spectrogram import SpectrogramTiles, read_spectrogram_info

    write_json(tmp_path / "cqt.json", {"version": OLD})
    assert_outdated(read_spectrogram_info, tmp_path / "cqt.json")
    assert SpectrogramTiles.load(tmp_path) is None
