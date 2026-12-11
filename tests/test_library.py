"""Lógica de la biblioteca: búsqueda de obras, nombres y conversión de obra rápida a proyecto."""
import json
from pathlib import Path

import pytest
from work_factory import create_work

from zapada.files import is_partial_file, partial_path
from zapada.works import library


def create_library_work(base: Path, name: str, title: str, with_notes: bool = False) -> Path:
    paths = create_work(base / name, title=title, duration=61.0)
    paths.midi_dir.mkdir(parents=True)
    if with_notes:
        paths.notes_file("audio").write_text("{}")
    return paths.root


def test_find_works_joins_projects_and_quick_works(tmp_path):
    projects_dir, quick_dir = tmp_path / "projects", tmp_path / "quick"
    create_library_work(projects_dir, "A", "Obra A", with_notes=True)
    create_library_work(quick_dir, "20260101-000000-abc", "Rapida")
    (projects_dir / "sin-obra").mkdir()
    works = library.find_works(projects_dir, quick_dir)
    assert {work.title for work in works} == {"Obra A", "Rapida"}
    by_title = {work.title: work for work in works}
    assert by_title["Obra A"].sources == ("audio",)
    assert by_title["Obra A"].is_quick is False
    assert by_title["Rapida"].is_quick is True


def test_find_works_skips_a_work_with_broken_json(tmp_path):
    projects_dir = tmp_path / "projects"
    root = create_library_work(projects_dir, "Rota", "x")
    (root / "Transcripcion" / "obra.json").write_text("{no es json")
    assert library.find_works(projects_dir, tmp_path / "quick") == []


def test_sanitize_work_name_removes_separators():
    assert library.sanitize_work_name('  .Chopin: "Balada/1"  ') == "Chopin Balada 1"
    with pytest.raises(library.LibraryError):
        library.sanitize_work_name(" / ")


def test_project_dir_for_rejects_an_existing_name(tmp_path):
    create_library_work(tmp_path, "Existe", "x")
    with pytest.raises(library.LibraryError):
        library.project_dir_for("Existe", tmp_path)
    assert library.project_dir_for("Nueva", tmp_path) == tmp_path / "Nueva"


def test_convert_quick_to_project_moves_the_folder(tmp_path):
    projects_dir, quick_dir = tmp_path / "projects", tmp_path / "quick"
    quick_work = create_library_work(quick_dir, "q1", "Rapida")
    destination = library.convert_quick_to_project(quick_work, "Mi obra", projects_dir, quick_dir)
    assert destination == projects_dir / "Mi obra"
    assert (destination / "Transcripcion" / "obra.json").is_file()
    assert not quick_work.exists()


def test_convert_quick_to_project_never_overwrites(tmp_path):
    projects_dir, quick_dir = tmp_path / "projects", tmp_path / "quick"
    quick_work = create_library_work(quick_dir, "q1", "Rapida")
    existing = create_library_work(projects_dir, "Mi obra", "Otra")
    with pytest.raises(library.LibraryError):
        library.convert_quick_to_project(quick_work, "Mi obra", projects_dir, quick_dir)
    assert quick_work.exists()
    assert json.loads((existing / "Transcripcion" / "obra.json").read_text())["title"] == "Otra"


def test_convert_quick_to_project_rejects_a_folder_outside_quick_works(tmp_path):
    projects_dir, quick_dir = tmp_path / "projects", tmp_path / "quick"
    foreign = create_library_work(tmp_path / "otra", "x", "x")
    with pytest.raises(library.LibraryError):
        library.convert_quick_to_project(foreign, "N", projects_dir, quick_dir)


def test_the_thumbnail_goes_to_analysis_through_a_partial_file(tmp_path):
    from zapada.works.work import WorkPaths
    destination = library.thumbnail_file(WorkPaths(tmp_path / "obra"))
    assert destination.name == "thumb.jpg" and destination.parent.name == "analysis"
    partial = partial_path(destination)
    command = library.build_thumbnail_command("ffmpeg", tmp_path / "v.mp4", partial, 12.345)
    assert command[0] == "ffmpeg"
    assert command[command.index("-ss") + 1] == "12.35"
    assert command[-1] == str(partial) and is_partial_file(partial.name)
    assert library.thumbnail_seconds(100.0) == pytest.approx(20.0)


@pytest.mark.parametrize("content", ["[]", "3", json.dumps({"version": 1, "title": "x", "duration": "abc"})])
def test_find_works_skips_or_tolerates_an_odd_work_and_lists_the_others(tmp_path, content):
    projects = tmp_path / "projects"
    create_library_work(projects, "Good", "Good work")
    odd = create_library_work(projects, "Odd", "Odd work")
    (odd / "Transcripcion" / "obra.json").write_text(content)
    titles = {work.title for work in library.find_works(projects, tmp_path / "quick")}
    assert "Good work" in titles
    assert titles <= {"Good work", "x"}


def test_a_non_numeric_duration_reads_as_zero(tmp_path):
    root = create_library_work(tmp_path / "projects", "Odd", "x")
    (root / "Transcripcion" / "obra.json").write_text(json.dumps({"version": 1, "title": "x", "duration": "abc"}))
    [work] = library.find_works(tmp_path / "projects", tmp_path / "quick")
    assert work.duration == 0.0


def test_a_user_folder_named_partitura_is_never_owned_by_the_work(tmp_path):
    root = create_library_work(tmp_path / "projects", "Song", "Song")
    (root / "Partitura").mkdir()
    (root / "Partitura" / "mine.pdf").write_bytes(b"%PDF")
    assert library.owned_paths(root) == [root.resolve() / "Transcripcion"]
