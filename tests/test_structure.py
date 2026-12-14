"""Song structure: sections, labels, document and hand corrections."""
from __future__ import annotations

import json

import pytest
import soundfile
from synthetic_songs import SAMPLE_RATE, render_song, truth_boundaries

from zapada.errors import CodedError
from zapada.progress import ProgressReporter
from zapada.structure import analyze
from zapada.structure.document import (
    Section,
    StructureDocument,
    ensure_edited_structure_can_be_replaced,
    number_sections,
    read_structure_file,
    write_structure_file,
)
from zapada.structure.editing import move_boundary, rename_section
from zapada.structure.labeling import SectionBars, label_sections
from zapada.works.work import WorkPaths

BOUNDARY_TOLERANCE = 2.5


@pytest.fixture(scope="module")
def song_work(tmp_path_factory):
    work_dir = tmp_path_factory.mktemp("song-work")
    samples, truth = render_song()
    paths = WorkPaths(work_dir)
    paths.audio_file.parent.mkdir(parents=True, exist_ok=True)
    soundfile.write(str(paths.audio_file), samples, SAMPLE_RATE)
    return paths, truth


@pytest.fixture(scope="module")
def analyzed(song_work):
    paths, truth = song_work
    return analyze.analyze_structure(paths, ProgressReporter()), truth


def section_at(document: StructureDocument, seconds: float) -> int | None:
    for index, section in enumerate(document.sections):
        if section.start <= seconds < section.end:
            return index
    return None


def test_the_boundaries_of_a_synthetic_song_are_found(analyzed):
    document, truth = analyzed
    found = [section.end for section in document.sections[:-1]]
    for expected in truth_boundaries(truth):
        assert min(abs(expected - value) for value in found) <= BOUNDARY_TOLERANCE, (expected, found)
    assert len(found) <= 2 * len(truth)


def test_the_sections_cover_the_whole_song_without_gaps(analyzed):
    document, truth = analyzed
    assert document.sections[0].start == 0.0
    assert document.sections[-1].end == pytest.approx(truth[-1][2], abs=0.1)
    for before, after in zip(document.sections, document.sections[1:], strict=False):
        assert before.end == after.start


def test_the_repeated_music_shares_a_group_and_the_choruses_are_named(analyzed):
    document, truth = analyzed
    chorus_starts = [start for name, start, _ in truth if name == "chorus"]
    labels = {start: document.sections[section_at(document, start + 1.0)].label for start in chorus_starts}
    groups = {document.sections[section_at(document, start + 1.0)].group for start in chorus_starts}
    assert len(groups) == 1
    assert set(labels.values()) == {"chorus"}


def test_a_quiet_start_and_end_are_the_intro_and_the_outro(analyzed):
    document, _ = analyzed
    assert document.sections[0].label == "intro"
    assert document.sections[-1].label == "outro"


def test_a_work_without_chords_or_lyrics_still_gets_sections(analyzed):
    document, _ = analyzed
    assert len(document.sections) >= 4


def test_the_chorus_is_the_group_that_repeats_with_the_same_lyrics():
    sections = [SectionBars(0, 4), SectionBars(4, 8), SectionBars(8, 12), SectionBars(12, 16), SectionBars(16, 20)]
    groups = [0, 1, 2, 1, 2]
    verse_a, chorus, verse_b = "one two three four five", "let us all sing together", "six seven eight nine ten"
    words = [[], chorus.split(), verse_a.split(), chorus.split(), verse_b.split()]
    labels = [item.label for item in label_sections(sections, groups, words, [0.1, 0.5, 0.3, 0.5, 0.3])]
    assert labels[1] == labels[3] == "chorus"
    assert labels[0] == "intro"


def test_an_unrepeated_sung_section_between_choruses_is_the_bridge():
    sections = [SectionBars(index * 4, index * 4 + 4) for index in range(6)]
    groups = [0, 1, 1, 2, 1, 3]
    chorus, bridge = ["let", "us", "all", "sing", "together"], ["something", "different", "that", "never", "returns"]
    words = [["one", "two", "three", "four"], chorus, chorus, bridge, chorus, []]
    labels = [item.label for item in label_sections(sections, groups, words, [0.3, 0.5, 0.5, 0.3, 0.5, 0.1])]
    assert labels[3] == "bridge"
    assert labels[5] == "outro"


def test_the_numbers_count_each_name_and_leave_the_single_ones_at_zero():
    sections = [Section(0, 1, "verse", "A", 0), Section(1, 2, "chorus", "B", 0), Section(2, 3, "verse", "A", 0)]
    assert [section.number for section in number_sections(sections)] == [1, 0, 2]


def test_the_document_is_written_and_read_back(tmp_path):
    document = StructureDocument(True, [Section(0.0, 8.0, "intro", "A", 0), Section(8.0, 20.5, "verse", "B", 0)])
    write_structure_file(tmp_path / "structure.json", document)
    payload = json.loads((tmp_path / "structure.json").read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert payload["sections"][1] == {"start": 8.0, "end": 20.5, "label": "verse", "group": "B", "number": 0}
    assert read_structure_file(tmp_path / "structure.json") == document


def test_an_unreadable_document_has_a_stable_code(tmp_path):
    (tmp_path / "structure.json").write_text("{", encoding="utf-8")
    with pytest.raises(CodedError) as caught:
        read_structure_file(tmp_path / "structure.json")
    assert caught.value.info.code == "structure-unreadable"


def test_sections_corrected_by_hand_are_not_replaced_without_permission(tmp_path):
    path = tmp_path / "structure.json"
    write_structure_file(path, StructureDocument(True, [Section(0.0, 8.0, "intro", "A", 0)]))
    with pytest.raises(CodedError) as caught:
        ensure_edited_structure_can_be_replaced(path, False)
    assert caught.value.info.code == "structure-edited-protected"
    ensure_edited_structure_can_be_replaced(path, True)
    write_structure_file(path, StructureDocument(False, []))
    ensure_edited_structure_can_be_replaced(path, False)


def hand_document():
    return StructureDocument(False, [Section(0.0, 8.0, "intro", "A", 0), Section(8.0, 24.0, "verse", "B", 1),
                                     Section(24.0, 40.0, "verse", "B", 2)])


def test_renaming_marks_the_document_as_edited_and_renumbers():
    renamed = rename_section(hand_document(), 2, "chorus")
    assert renamed.is_edited
    assert [section.label for section in renamed.sections] == ["intro", "verse", "chorus"]
    assert [section.number for section in renamed.sections] == [0, 0, 0]


def test_an_empty_name_changes_nothing():
    document = hand_document()
    assert rename_section(document, 1, "  ") is document


def test_moving_a_boundary_changes_both_neighbours():
    moved = move_boundary(hand_document(), 0, 10.0)
    assert moved.is_edited
    assert (moved.sections[0].end, moved.sections[1].start) == (10.0, 10.0)


def test_a_boundary_cannot_leave_a_section_shorter_than_the_minimum():
    document = hand_document()
    assert move_boundary(document, 0, 0.5) is document
    assert move_boundary(document, 0, 23.0) is document
    assert move_boundary(document, 2, 30.0) is document

