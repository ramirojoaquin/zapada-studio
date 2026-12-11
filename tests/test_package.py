"""`.zapada` work package (COMP-30): round trip with and without audio, and the dangerous entries."""
import json
import shutil
import zipfile
from pathlib import Path

import pytest
from sample_work import SOURCE_URL, make_sample_work

from zapada.files import is_lock_file
from zapada.works import package as package_module
from zapada.works.library import TRANSCRIPTION_DIR_NAME
from zapada.works.package import PackageError, export_package, import_package
from zapada.works.work import WorkPaths


def tree(root: Path) -> dict[str, bytes]:
    """The work's files, without the locks its writers leave behind (they are never packaged)."""
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*"))
            if path.is_file() and not is_lock_file(path.name)}


def normalized(files: dict[str, bytes]) -> dict[str, object]:
    """The JSON files are compared by their content (the package rewrites work.json without this machine's proxy)."""
    work_file = f"{TRANSCRIPTION_DIR_NAME}/work.json"
    parsed = {name: json.loads(content) if name.endswith(".json") else content for name, content in files.items()}
    parsed[work_file] = {**parsed[work_file], "proxy": ""}
    return parsed


def test_a_package_with_audio_imports_a_work_equal_to_the_original(tmp_path):
    original = make_sample_work(tmp_path / "source" / "Obra de prueba")
    (original.analysis_dir / "peaks").mkdir(parents=True)
    (original.analysis_dir / "peaks" / "bass.npz").write_bytes(b"cache")
    package = tmp_path / "obra.zapada"
    manifest = export_package(original.root, package)
    assert manifest.includes_audio and manifest.source_url == SOURCE_URL
    imported = import_package(package, tmp_path / "library")
    assert imported.root == tmp_path / "library" / "Obra de prueba" and not imported.needs_audio_download
    expected = {name: content for name, content in tree(original.root).items() if "/analysis/" not in name}
    assert normalized(tree(imported.root)) == normalized(expected)


def test_a_package_without_audio_leaves_the_audio_out_and_asks_to_download_it(tmp_path):
    original = make_sample_work(tmp_path / "source" / "Obra de prueba")
    package = tmp_path / "ligero.zapada"
    manifest = export_package(original.root, package, include_audio=False)
    assert not manifest.includes_audio
    imported = import_package(package, tmp_path / "library")
    files = tree(imported.root)
    assert not [name for name in files if name.startswith("Video/") or name.endswith((".wav", ".flac"))]
    assert imported.needs_audio_download
    kept = {name for name in tree(original.root) if not name.startswith("Video/")
            and not name.endswith((".wav", ".flac"))}
    assert set(files) == kept
    export_package(original.root, tmp_path / "completo.zapada")
    assert package.stat().st_size < (tmp_path / "completo.zapada").stat().st_size


def test_importing_twice_never_overwrites_an_existing_work(tmp_path):
    original = make_sample_work(tmp_path / "source" / "Obra de prueba")
    package = tmp_path / "obra.zapada"
    export_package(original.root, package)
    first = import_package(package, tmp_path / "library")
    second = import_package(package, tmp_path / "library")
    assert second.root.name == "Obra de prueba 2" and first.root != second.root


def test_an_entry_that_escapes_the_work_folder_is_rejected(tmp_path):
    package = tmp_path / "malo.zapada"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("package.json", json.dumps({"version": 1, "title": "Malo"}))
        archive.writestr("Transcription/work.json", "{}")
        archive.writestr("../escapa.txt", "x")
    with pytest.raises(PackageError) as error:
        import_package(package, tmp_path / "library")
    assert error.value.info.code == "package-unsafe-entry"
    assert not (tmp_path / "escapa.txt").exists() and not (tmp_path / "library").exists()


def test_a_file_that_is_not_a_package_is_a_coded_error(tmp_path):
    broken = tmp_path / "roto.zapada"
    broken.write_bytes(b"no soy un zip")
    with pytest.raises(PackageError) as error:
        import_package(broken, tmp_path / "library")
    assert error.value.info.code == "package-unreadable"


def test_export_work_job_writes_each_format(tmp_path):
    from zapada.works import export_job
    paths = make_sample_work(tmp_path / "work")
    for export_format, name in (("midi", "a.mid"), ("daw", "a.dawproject"), ("package", "a.zapada")):
        assert export_job.main([str(paths.root), "--format", export_format, "--output", str(tmp_path / name)]) == 0
        assert (tmp_path / name).is_file()
    assert export_job.main([str(tmp_path / "nada"), "--format", "midi", "--output", str(tmp_path / "b.mid")]) == 1


def test_a_package_never_carries_temporaries_or_locks(tmp_path):
    original = make_sample_work(tmp_path / "source" / "Obra de prueba")
    (original.transcription_dir / ".work.json.0a1b2c3d.part.json").write_text("{half")
    (original.transcription_dir / ".work.json.lock").write_text("")
    (original.root / "Video" / ".audio.wav.0a1b2c3d.part.wav").write_bytes(b"half")
    package = tmp_path / "obra.zapada"
    export_package(original.root, package)
    with zipfile.ZipFile(package) as archive:
        names = archive.namelist()
    assert not [name for name in names if ".part" in name or name.endswith(".lock")]


@pytest.mark.parametrize("manifest", [[1, 2], {"version": 1, "files": "many"}])
def test_an_odd_package_manifest_is_package_unreadable(tmp_path, manifest):
    package = tmp_path / "odd.zapada"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("package.json", json.dumps(manifest))
    with pytest.raises(PackageError) as caught:
        import_package(package, tmp_path / "library")
    assert caught.value.info.code == "package-unreadable"


def test_the_chords_and_the_edited_sections_travel_and_the_analysis_caches_do_not(tmp_path):
    original = make_sample_work(tmp_path / "source" / "Sample work")
    original.analysis_dir.mkdir(parents=True)
    original.structure_file.write_text(json.dumps({"version": 1, "is_edited": True, "sections": []}))
    original.chords_file.write_text(json.dumps({"version": 1, "chords": []}))
    (original.analysis_dir / "thumb.jpg").write_bytes(b"jpeg")
    (original.analysis_dir / "peaks").mkdir()
    (original.analysis_dir / "peaks" / "chords.json").write_text("{}")
    package = tmp_path / "work.zapada"

    export_package(original.root, package, include_audio=False)
    imported = WorkPaths(import_package(package, tmp_path / "library").root)

    assert json.loads(imported.structure_file.read_text())["is_edited"] is True
    assert imported.chords_file.is_file()
    assert sorted(path.name for path in imported.analysis_dir.iterdir()) == ["chords.json", "structure.json"]


def make_takes(paths: WorkPaths) -> None:
    paths.takes_dir.mkdir(parents=True)
    (paths.takes_dir / "take-1.flac").write_bytes(b"microphone")
    (paths.takes_dir / "take-1.mp4").write_bytes(b"camera")
    paths.takes_file.write_text(json.dumps({"version": 1, "takes": []}))
    paths.practice_file.write_text(json.dumps({"version": 1, "sessions": []}))


@pytest.mark.parametrize("include_audio", [True, False])
def test_the_takes_and_the_practice_history_stay_out_unless_asked_for(tmp_path, include_audio):
    original = make_sample_work(tmp_path / "source" / "Sample work")
    make_takes(original)
    personal = {"Transcription/takes/take-1.flac", "Transcription/takes/take-1.mp4", "Transcription/takes.json",
                "Transcription/practice.json"}

    export_package(original.root, tmp_path / "shared.zapada", include_audio)
    export_package(original.root, tmp_path / "mine.zapada", include_audio, include_takes=True)

    with zipfile.ZipFile(tmp_path / "shared.zapada") as archive:
        assert not personal & set(archive.namelist())
    with zipfile.ZipFile(tmp_path / "mine.zapada") as archive:
        assert personal <= set(archive.namelist())


def test_a_local_source_never_leaves_the_machine_and_is_not_downloaded_on_import(tmp_path):
    original = make_sample_work(tmp_path / "source" / "Sample work")
    local = "file:///home/someone/Music/song.flac"
    document = json.loads(original.work_file.read_text())
    original.work_file.write_text(json.dumps({**document, "source_url": local}))
    package = tmp_path / "work.zapada"

    manifest = export_package(original.root, package, include_audio=False)

    with zipfile.ZipFile(package) as archive:
        assert "file://" not in "".join(archive.read(name).decode("utf-8", "replace") for name in archive.namelist()
                                        if name.endswith(".json"))
    assert manifest.source_url == ""
    assert not import_package(package, tmp_path / "library").needs_audio_download


def test_an_old_package_with_a_local_source_does_not_ask_to_download_it(tmp_path):
    package = tmp_path / "old.zapada"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("package.json", json.dumps({"version": 1, "title": "Old", "source_url": "file:///x.flac"}))
        archive.writestr("Transcription/work.json", "{}")
    assert not import_package(package, tmp_path / "library").needs_audio_download


def test_a_package_that_does_not_fit_on_the_disk_is_refused_before_writing(tmp_path, monkeypatch):
    original = make_sample_work(tmp_path / "source" / "Sample work")
    package = tmp_path / "work.zapada"
    export_package(original.root, package)
    monkeypatch.setattr(package_module.shutil, "disk_usage",
                        lambda path: shutil._ntuple_diskusage(10**9, 10**9, package_module.FREE_SPACE_MARGIN_BYTES))

    with pytest.raises(PackageError) as error:
        import_package(package, tmp_path / "library")

    assert error.value.info.code == "package-no-space"
    assert not (tmp_path / "library").exists()


def test_a_package_with_too_many_entries_is_refused(tmp_path, monkeypatch):
    original = make_sample_work(tmp_path / "source" / "Sample work")
    package = tmp_path / "work.zapada"
    export_package(original.root, package)
    monkeypatch.setattr(package_module, "MAX_ENTRIES", 2)

    with pytest.raises(PackageError) as error:
        import_package(package, tmp_path / "library")

    assert error.value.info.code == "package-too-many-entries"
    assert not (tmp_path / "library").exists()
