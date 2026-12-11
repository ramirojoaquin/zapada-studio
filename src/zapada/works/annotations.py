"""Annotations of a work: text notes anchored to an instant or a stretch, with author and optional part.

Atomic reading and writing of `Transcripcion/annotations.json` (docs/formats.md), without Qt so the `.zapada` package
and the CLI can use it too.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from zapada.errors import CodedError
from zapada.files import write_json_atomically

FORMAT_VERSION = 1


class AnnotationsError(CodedError):
    """The annotations file could not be read or written."""


@dataclass(frozen=True)
class Annotation:
    """`end` equal to `start` is a note of one instant; an empty `part` is a note of the whole work."""

    id: str
    start: float
    end: float
    text: str
    author: str = ""
    part: str = ""
    created: str = ""
    updated: str = ""

    @property
    def is_range(self) -> bool:
        return self.end > self.start


def build_annotation_identifier(taken: set[str]) -> str:
    """Id of the form a-<milliseconds>; if it already exists, a millisecond is added."""
    stamp = int(time.time() * 1000)
    while f"a-{stamp}" in taken:
        stamp += 1
    return f"a-{stamp}"


def current_timestamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sorted(annotations: list[Annotation]) -> list[Annotation]:
    return sorted(annotations, key=lambda entry: (entry.start, entry.id))


def parse_annotations_document(document: dict) -> list[Annotation]:
    if document.get("version") != FORMAT_VERSION:
        raise AnnotationsError("annotations-version-unsupported", version=str(document.get("version")))
    annotations = []
    for entry in document.get("annotations", []):
        start = float(entry["start"])
        annotations.append(Annotation(
            id=str(entry["id"]), start=start, end=max(start, float(entry.get("end", start))),
            text=str(entry.get("text", "")), author=str(entry.get("author", "")), part=str(entry.get("part", "")),
            created=str(entry.get("created", "")), updated=str(entry.get("updated", ""))))
    return _sorted(annotations)


def build_annotations_document(annotations: list[Annotation]) -> dict:
    return {
        "version": FORMAT_VERSION,
        "updated": current_timestamp(),
        "annotations": [
            {"id": annotation.id, "start": round(annotation.start, 3), "end": round(annotation.end, 3),
             "text": annotation.text, "author": annotation.author, "part": annotation.part,
             "created": annotation.created, "updated": annotation.updated}
            for annotation in _sorted(annotations)
        ],
    }


def read_annotations_file(path: Path) -> list[Annotation]:
    """Reads annotations.json; a file that does not exist is an empty list."""
    if not path.is_file():
        return []
    try:
        return parse_annotations_document(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as error:
        raise AnnotationsError("annotations-unreadable", str(error), path=str(path)) from error


def write_annotations_file(path: Path, annotations: list[Annotation]) -> None:
    """Atomic write: temporary file in the same folder and rename."""
    try:
        write_json_atomically(path, build_annotations_document(annotations))
    except OSError as error:
        raise AnnotationsError("annotations-unsaveable", str(error), path=str(path)) from error


def add_annotation(annotations: list[Annotation], start: float, end: float, text: str, author: str = "",
                   part: str = "") -> tuple[list[Annotation], Annotation]:
    """Returns the list with the new annotation (sorted by time) and the annotation."""
    moment = current_timestamp()
    low = max(0.0, min(start, end))
    annotation = Annotation(id=build_annotation_identifier({entry.id for entry in annotations}), start=low,
                            end=max(low, start, end), text=text, author=author, part=part, created=moment,
                            updated=moment)
    return _sorted([*annotations, annotation]), annotation


def edit_annotation(annotations: list[Annotation], annotation_id: str, **changes: object) -> list[Annotation]:
    """Changes `text`, `author`, `part`, `start` or `end` of an annotation and updates its date."""
    edited = []
    for annotation in annotations:
        if annotation.id == annotation_id:
            annotation = replace(annotation, updated=current_timestamp(), **changes)
            annotation = replace(annotation, end=max(annotation.start, annotation.end))
        edited.append(annotation)
    return _sorted(edited)


def delete_annotation(annotations: list[Annotation], annotation_id: str) -> list[Annotation]:
    return [annotation for annotation in annotations if annotation.id != annotation_id]
