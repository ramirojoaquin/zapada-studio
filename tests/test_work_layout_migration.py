"""Works written with the legacy Spanish names (`Transcripcion/`, `obra.json`) open with the current ones: the
library, `load_work` and the package import migrate them once (docs/formats.md, "Migration of the legacy names")."""
from __future__ import annotations

import json
import logging
import zipfile
from pathlib import Path

import pytest

from zapada.errors import CodedError
from zapada.works.library import find_works_in
from zapada.works.package import MANIFEST_NAME, import_package
from zapada.works.work import load_work, migrate_legacy_layout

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
    assert sorted(path.name for path in paths.transcription_dir.iterdir()) == ["audio.wav", "midi", "work.json"]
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
