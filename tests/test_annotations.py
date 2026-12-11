"""Annotations of a work (COMP-30): reading, writing and editing without an interface."""
import json

import pytest

from zapada.works.annotations import (
    AnnotationsError,
    add_annotation,
    delete_annotation,
    edit_annotation,
    read_annotations_file,
    write_annotations_file,
)


def test_a_missing_file_is_an_empty_list(tmp_path):
    assert read_annotations_file(tmp_path / "annotations.json") == []


def test_annotations_are_kept_sorted_and_survive_a_write_and_read(tmp_path):
    annotations, later = add_annotation([], 5.0, 5.0, "Después", "Ana")
    annotations, earlier = add_annotation(annotations, 9.0, 2.0, "Un tramo", "Luis", "bass")
    assert [annotation.id for annotation in annotations] == [earlier.id, later.id]
    assert (earlier.start, earlier.end, earlier.is_range, earlier.part) == (2.0, 9.0, True, "bass")
    assert not later.is_range
    path = tmp_path / "annotations.json"
    write_annotations_file(path, annotations)
    assert read_annotations_file(path) == annotations
    assert not path.with_name("annotations.json.tmp").exists()


def test_ids_stay_unique_when_created_in_the_same_millisecond():
    annotations: list = []
    for _ in range(5):
        annotations, _added = add_annotation(annotations, 0.0, 0.0, "x")
    assert len({annotation.id for annotation in annotations}) == 5


def test_edit_changes_the_text_and_the_range_and_delete_removes_it():
    annotations, annotation = add_annotation([], 1.0, 2.0, "Antes", "Ana")
    edited = edit_annotation(annotations, annotation.id, text="Después", start=3.0)
    [changed] = edited
    assert (changed.text, changed.start, changed.end, changed.author) == ("Después", 3.0, 3.0, "Ana")
    assert delete_annotation(edited, annotation.id) == []


def test_an_unreadable_or_future_file_raises_a_coded_error(tmp_path):
    path = tmp_path / "annotations.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(AnnotationsError) as broken:
        read_annotations_file(path)
    assert broken.value.info.code == "annotations-unreadable"
    path.write_text(json.dumps({"version": 9, "annotations": []}), encoding="utf-8")
    with pytest.raises(AnnotationsError) as future:
        read_annotations_file(path)
    assert future.value.info.code == "annotations-version-unsupported"
