"""Library logic: work search, names and conversion of a quick work to a project."""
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
        paths.notes_file("piano-stem").write_text("{}")
    return paths.root


def test_find_works_joins_projects_and_quick_works(tmp_path):
    projects_dir, quick_dir = tmp_path / "projects", tmp_path / "quick"
    create_library_work(projects_dir, "A", "Work A", with_notes=True)
    create_library_work(quick_dir, "20260101-000000-abc", "Quick")
    (projects_dir / "no-work").mkdir()
    works = library.find_works(projects_dir, quick_dir)
    assert {work.title for work in works} == {"Work A", "Quick"}
    by_title = {work.title: work for work in works}
    assert by_title["Work A"].sources == ("piano-stem",)
    assert by_title["Work A"].is_quick is False
    assert by_title["Quick"].is_quick is True


def test_find_works_skips_a_work_with_broken_json(tmp_path):
    projects_dir = tmp_path / "projects"
    root = create_library_work(projects_dir, "Broken", "x")
    (root / "Transcription" / "work.json").write_text("{not json")
    assert library.find_works(projects_dir, tmp_path / "quick") == []


def test_sanitize_work_name_removes_separators():
    assert library.sanitize_work_name('  .Composer: "Ballad/1"  ') == "Composer Ballad 1"
    with pytest.raises(library.LibraryError):
        library.sanitize_work_name(" / ")


def test_project_dir_for_rejects_an_existing_name(tmp_path):
    create_library_work(tmp_path, "Exists", "x")
    with pytest.raises(library.LibraryError):
        library.project_dir_for("Exists", tmp_path)
    assert library.project_dir_for("New", tmp_path) == tmp_path / "New"


def test_convert_quick_to_project_moves_the_folder(tmp_path):
    projects_dir, quick_dir = tmp_path / "projects", tmp_path / "quick"
    quick_work = create_library_work(quick_dir, "q1", "Quick")
    destination = library.convert_quick_to_project(quick_work, "Mi work", projects_dir, quick_dir)
    assert destination == projects_dir / "Mi work"
    assert (destination / "Transcription" / "work.json").is_file()
    assert not quick_work.exists()


def test_convert_quick_to_project_never_overwrites(tmp_path):
    projects_dir, quick_dir = tmp_path / "projects", tmp_path / "quick"
    quick_work = create_library_work(quick_dir, "q1", "Quick")
    existing = create_library_work(projects_dir, "Mi work", "Other")
    with pytest.raises(library.LibraryError):
        library.convert_quick_to_project(quick_work, "Mi work", projects_dir, quick_dir)
    assert quick_work.exists()
    assert json.loads((existing / "Transcription" / "work.json").read_text())["title"] == "Other"


def test_convert_quick_to_project_rejects_a_folder_outside_quick_works(tmp_path):
    projects_dir, quick_dir = tmp_path / "projects", tmp_path / "quick"
    foreign = create_library_work(tmp_path / "other", "x", "x")
    with pytest.raises(library.LibraryError):
        library.convert_quick_to_project(foreign, "N", projects_dir, quick_dir)


def test_the_thumbnail_goes_to_analysis_through_a_partial_file(tmp_path):
    from zapada.works.work import WorkPaths
    destination = library.thumbnail_file(WorkPaths(tmp_path / "work"))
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
    (odd / "Transcription" / "work.json").write_text(content)
    titles = {work.title for work in library.find_works(projects, tmp_path / "quick")}
    assert "Good work" in titles
    assert titles <= {"Good work", "x"}


def test_a_non_numeric_duration_reads_as_zero(tmp_path):
    root = create_library_work(tmp_path / "projects", "Odd", "x")
    (root / "Transcription" / "work.json").write_text(json.dumps({"version": 1, "title": "x", "duration": "abc"}))
    [work] = library.find_works(tmp_path / "projects", tmp_path / "quick")
    assert work.duration == 0.0


def test_a_user_folder_named_partitura_is_never_owned_by_the_work(tmp_path):
    root = create_library_work(tmp_path / "projects", "Song", "Song")
    (root / "Scores").mkdir()
    (root / "Scores" / "mine.pdf").write_bytes(b"%PDF")
    assert library.owned_paths(root) == [root.resolve() / "Transcription"]


def make_entry(name: str, title: str, created: str = "", opened: str = "", artist: str = "", duration: float = 0.0):
    return library.WorkEntry(Path(name), title, False, duration, created, artist=artist, opened=opened)


def sorted_names(entries, sort_key):
    return [entry.root.name for entry in library.sort_works(entries, sort_key)]


def test_sort_by_added_is_newest_first_and_the_default():
    entries = [make_entry("a", "A", created="2026-01-01"), make_entry("b", "B", created="2026-03-01"),
               make_entry("c", "C", created="2026-02-01")]
    assert sorted_names(entries, library.SORT_ADDED) == ["b", "c", "a"]
    assert [entry.root.name for entry in library.sort_works(entries)] == ["b", "c", "a"]
    assert sorted_names(entries, "unknown") == ["b", "c", "a"]


def test_sort_by_opened_puts_never_opened_works_last_in_title_order():
    entries = [make_entry("a", "Zeta"), make_entry("b", "Beta", opened="2026-02-01"),
               make_entry("c", "Alpha"), make_entry("d", "Gamma", opened="2026-05-01")]
    assert sorted_names(entries, library.SORT_OPENED) == ["d", "b", "c", "a"]


def test_sort_by_title_ignores_case_and_breaks_ties_by_folder():
    entries = [make_entry("z", "banana"), make_entry("y", "Apple"), make_entry("x", "banana"),
               make_entry("w", "Cherry")]
    assert sorted_names(entries, library.SORT_TITLE) == ["y", "x", "z", "w"]


def test_sort_by_artist_puts_works_without_artist_last():
    entries = [make_entry("a", "T1"), make_entry("b", "T2", artist="beta"), make_entry("c", "T3", artist="Alpha"),
               make_entry("d", "T0", artist="Alpha")]
    assert sorted_names(entries, library.SORT_ARTIST) == ["d", "c", "b", "a"]


def test_sort_by_duration_is_longest_first_with_stable_ties():
    entries = [make_entry("a", "B", duration=60), make_entry("b", "A", duration=60), make_entry("c", "C", duration=300)]
    assert sorted_names(entries, library.SORT_DURATION) == ["c", "b", "a"]


def test_sorting_is_deterministic_and_does_not_change_the_input():
    entries = [make_entry("a", "Same", created="x"), make_entry("b", "Same", created="x")]
    for sort_key in library.SORT_KEYS:
        assert sorted_names(entries, sort_key) == sorted_names(list(reversed(entries)), sort_key)
    assert [entry.root.name for entry in entries] == ["a", "b"]


def test_record_work_opened_is_read_back_by_the_library(tmp_path):
    root = create_library_work(tmp_path / "projects", "A", "Work A")
    assert library.read_work_entry(root, False).opened == ""
    library.record_work_opened(root)
    assert library.read_work_entry(root, False).opened.startswith("20")
