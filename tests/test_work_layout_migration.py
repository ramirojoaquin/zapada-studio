"""Works written with the legacy Spanish names (`Transcripcion/`, `obra.json`) open with the current ones: the
library, `load_work` and the package import migrate them once (docs/formats.md, "Migration of the legacy names")."""
from __future__ import annotations

import json
import logging
import zipfile
from pathlib import Path

import pytest

from zapada.audio.mix_proxy import mix_source_paths
from zapada.errors import CodedError
from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
from zapada.transcription.note_choices import NoteCandidates, read_track_candidates, write_candidates
from zapada.transcription.section_split import line_files
from zapada.transcription.track_notes import read_tracks_manifest
from zapada.works.library import find_works_in
from zapada.works.package import MANIFEST_NAME, import_package
from zapada.works.work import WorkPaths, has_legacy_layout, load_work, migrate_legacy_layout, resolve_work_path

LEGACY_DOCUMENT = {"version": 1, "id": "legacy", "title": "Legacy work", "kind": "audio",
                   "original": "Video/original.flac", "audio": "Transcripcion/audio.wav", "proxy": ""}


def make_legacy_work(root: Path) -> Path:
    legacy = root / "Transcripcion"
    (legacy / "midi").mkdir(parents=True)
    (legacy / "obra.json").write_text(json.dumps(LEGACY_DOCUMENT), encoding="utf-8")
    (legacy / ".obra.json.lock").write_text("", encoding="utf-8")
    (legacy / "audio.wav").write_bytes(b"RIFF")
    (legacy / "midi" / "audio.notes.json").write_text("{}", encoding="utf-8")
    return root


def test_load_work_renames_the_legacy_folder_and_file_and_rewrites_the_paths(tmp_path):
    root = make_legacy_work(tmp_path / "Work")

    paths, document = load_work(root)

    assert not (root / "Transcripcion").exists()
    names = sorted(path.name for path in paths.transcription_dir.iterdir() if not path.name.startswith("."))
    assert names == ["audio.wav", "midi", "work.json"]
    assert paths.work_file == root / "Transcription" / "work.json"
    assert document["audio"] == "Transcription/audio.wav"
    assert document["original"] == "Video/original.flac"
    assert document["title"] == "Legacy work"
    assert (paths.midi_dir / "audio.notes.json").is_file()


def test_a_current_work_is_not_touched(tmp_path):
    root = tmp_path / "Work"
    (root / "Transcription").mkdir(parents=True)
    (root / "Transcription" / "work.json").write_text(json.dumps({"title": "Current"}), encoding="utf-8")

    assert migrate_legacy_layout(root) is False
    assert load_work(root)[1] == {"title": "Current"}


def test_an_interrupted_migration_finishes_and_keeps_the_written_work_file(tmp_path):
    root = tmp_path / "Work"
    folder = root / "Transcription"
    folder.mkdir(parents=True)
    (folder / "obra.json").write_text(json.dumps({"title": "Old copy"}), encoding="utf-8")
    (folder / "work.json").write_text(json.dumps({"title": "Migrated"}), encoding="utf-8")

    assert migrate_legacy_layout(root) is True
    assert not (folder / "obra.json").exists()
    assert load_work(root)[1] == {"title": "Migrated"}


def test_a_work_with_both_folders_is_left_as_is_and_fails_with_its_code(tmp_path):
    root = make_legacy_work(tmp_path / "Work")
    (root / "Transcription").mkdir()

    with pytest.raises(CodedError) as caught:
        load_work(root)

    assert caught.value.info.code == "work-layout-conflict"
    assert (root / "Transcripcion" / "obra.json").is_file()


def test_the_library_lists_a_legacy_work_after_migrating_it(tmp_path):
    make_legacy_work(tmp_path / "Old")
    current = tmp_path / "New" / "Transcription"
    current.mkdir(parents=True)
    (current / "work.json").write_text(json.dumps({"title": "New work"}), encoding="utf-8")

    entries = find_works_in(tmp_path, is_quick=False)

    assert sorted(entry.title for entry in entries) == ["Legacy work", "New work"]
    assert (tmp_path / "Old" / "Transcription" / "work.json").is_file()


def test_the_library_logs_and_skips_a_work_it_cannot_migrate(tmp_path, caplog):
    root = make_legacy_work(tmp_path / "Conflict")
    (root / "Transcription").mkdir()

    with caplog.at_level(logging.ERROR, logger="zapada.works.library"):
        assert find_works_in(tmp_path, is_quick=False) == []

    assert "Could not migrate the work" in caplog.text


def test_a_package_with_the_legacy_names_imports_with_the_current_ones(tmp_path):
    package = tmp_path / "legacy.zapada"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr(MANIFEST_NAME, json.dumps({"version": 1, "title": "Legacy work", "files": 2}))
        archive.writestr("Transcripcion/obra.json", json.dumps(LEGACY_DOCUMENT))
        archive.writestr("Transcripcion/midi/audio.notes.json", "{}")
    projects = tmp_path / "Projects"
    projects.mkdir()

    imported = import_package(package, projects)

    work_file = imported.root / "Transcription" / "work.json"
    assert json.loads(work_file.read_text(encoding="utf-8"))["audio"] == "Transcription/audio.wav"
    assert (imported.root / "Transcription" / "midi" / "audio.notes.json").is_file()
    assert not (imported.root / "Transcripcion").exists()


CANDIDATES = NoteCandidates("track-bass", "swift-f0", "0.3.0", "bass-4-string", "monophonic", 0, 1.0,
                            "2026-12-05T10:00:00", [], [])
# tracks.json as versions before the English layout wrote it: every path relative to the work, inside Transcripcion/.
LEGACY_TRACKS = {"version": 1, "tracks": {
    "bass": {"source": "track-bass", "file": "Transcripcion/midi/track-bass.notes.json", "mode": "monophonic",
             "origin": {"kind": "stem", "files": ["Transcripcion/stems/bass.flac"]}, "engine": "swift-f0",
             "candidates": {"swift-f0": {"file": "Transcripcion/midi/track-bass.swift-f0.candidates.json"}}},
    "bass~1": {"source": "track-bass-1", "file": "Transcripcion/midi/track-bass-1.notes.json",
               "origin": {"kind": "section-line", "files": ["Transcripcion/stems/lines/bass/line-1.flac"],
                          "section": "bass", "line": 1}}}}


def make_transcribed_work(folder: Path) -> None:
    """A work folder (Transcripcion/ or Transcription/) with a transcribed bass track, one line of it, its stems and
    a backup of each layout an older version left."""
    (folder / "midi").mkdir(parents=True, exist_ok=True)
    (folder / "stems" / "lines" / "bass").mkdir(parents=True)
    (folder / "stems" / "bass.flac").write_bytes(b"fLaC")
    (folder / "stems" / "lines" / "bass" / "line-1.flac").write_bytes(b"fLaC")
    write_manifest(folder / "stems" / "stems.json",
                   StemsManifest(sample_rate=44100, stems=[StemEntry("bass", "bass.flac", "test", -20.0)]))
    write_candidates(folder / "midi" / "track-bass.swift-f0.candidates.json", CANDIDATES)
    (folder / "midi" / "tracks.json").write_text(json.dumps(LEGACY_TRACKS), encoding="utf-8")
    nested = folder / "backups" / "20261205-171527-transcribe-track-bass" / "Transcripcion"
    (nested / "midi").mkdir(parents=True)
    (nested / "midi" / "tracks.json").write_text(json.dumps(LEGACY_TRACKS), encoding="utf-8")
    (nested / "obra.json").write_text(json.dumps(LEGACY_DOCUMENT), encoding="utf-8")
    flat = folder / "backups" / "20261204-181601-transcribe-tracks"
    flat.mkdir(parents=True)
    (flat / "tracks.json").write_text(json.dumps(LEGACY_TRACKS), encoding="utf-8")


def json_files_with_the_legacy_name(root: Path) -> list[str]:
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*.json")
                  if "Transcripcion" in path.read_text(encoding="utf-8"))


def assert_the_paths_of_the_work_resolve(paths: WorkPaths) -> None:
    assert read_track_candidates(paths, "bass", "swift-f0") == CANDIDATES
    manifest = StemsManifest(sample_rate=44100, stems=[StemEntry("bass", "bass.flac", "test", -20.0)])
    sources = mix_source_paths(paths, manifest, None, line_files(read_tracks_manifest(paths)))
    assert sources["bass~1"] == str(paths.stems_dir / "lines" / "bass" / "line-1.flac")
    origin = read_tracks_manifest(paths)["tracks"]["bass"]["origin"]["files"][0]
    assert resolve_work_path(paths.root, origin) == paths.stems_dir / "bass.flac"


def test_the_migration_rewrites_the_paths_of_every_json_of_the_work_and_its_backups(tmp_path):
    root = make_legacy_work(tmp_path / "Work")
    make_transcribed_work(root / "Transcripcion")
    assert json_files_with_the_legacy_name(root)

    paths, _ = load_work(root)

    assert json_files_with_the_legacy_name(root) == []
    tracks = read_tracks_manifest(paths)["tracks"]
    assert tracks["bass"]["candidates"]["swift-f0"]["file"] == "Transcription/midi/track-bass.swift-f0.candidates.json"
    assert tracks["bass~1"]["origin"]["files"] == ["Transcription/stems/lines/bass/line-1.flac"]
    backup = paths.backups_dir / "20261205-171527-transcribe-track-bass"
    assert sorted(path.name for path in backup.iterdir()) == ["Transcription"]
    assert (backup / "Transcription" / "work.json").is_file()
    assert_the_paths_of_the_work_resolve(paths)
    assert migrate_legacy_layout(root) is False


def test_a_work_that_only_had_its_folder_renamed_is_repaired_when_it_is_opened(tmp_path):
    root = tmp_path / "Work"
    make_transcribed_work(root / "Transcription")
    current = {**LEGACY_DOCUMENT, "audio": "Transcription/audio.wav"}
    (root / "Transcription" / "work.json").write_text(json.dumps(current), encoding="utf-8")
    assert has_legacy_layout(root)

    paths, _ = load_work(root)

    assert json_files_with_the_legacy_name(root) == []
    assert not has_legacy_layout(root)
    assert_the_paths_of_the_work_resolve(paths)


def test_the_library_repairs_a_half_migrated_work_before_listing_it(tmp_path):
    root = tmp_path / "Work"
    make_transcribed_work(root / "Transcription")
    (root / "Transcription" / "work.json").write_text(json.dumps({"title": "Half"}), encoding="utf-8")

    assert [entry.title for entry in find_works_in(tmp_path, is_quick=False)] == ["Half"]
    assert json_files_with_the_legacy_name(root) == []


def test_a_work_that_could_not_be_migrated_still_reads_its_legacy_paths(tmp_path):
    paths = WorkPaths(tmp_path / "Work")
    make_transcribed_work(paths.transcription_dir)

    assert_the_paths_of_the_work_resolve(paths)


@pytest.mark.parametrize("stored", ["Transcription\\midi\\a.json", "Transcripcion/midi/a.json",
                                    "Transcription/midi/a.json"])
def test_a_stored_path_resolves_whatever_system_or_version_wrote_it(tmp_path, stored):
    assert resolve_work_path(tmp_path, stored) == tmp_path / "Transcription" / "midi" / "a.json"
