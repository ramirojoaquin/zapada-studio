"""Annotations of a work, saved to disk: the document the multitrack ruler, the list and the dialog use."""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from zapada.works.annotations import (
    Annotation,
    AnnotationsError,
    add_annotation,
    delete_annotation,
    edit_annotation,
    read_annotations_file,
    write_annotations_file,
)

logger = logging.getLogger(__name__)


class AnnotationsDocument(QObject):
    """The annotations of the open work, written to disk on every change. `changed` tells the views to redraw;
    `error_occurred` carries the `ErrorInfo` of a file that could not be read or written."""

    changed = Signal()
    error_occurred = Signal(object)

    def __init__(self, path: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.path = path
        self.annotations: list[Annotation] = []
        self.reload()

    def reload(self) -> None:
        try:
            self.annotations = read_annotations_file(self.path)
        except AnnotationsError as error:
            logger.error("%s", error)
            self.error_occurred.emit(error.info)
            self.annotations = []
        self.changed.emit()

    def _save(self) -> None:
        try:
            write_annotations_file(self.path, self.annotations)
        except AnnotationsError as error:
            logger.error("%s", error)
            self.error_occurred.emit(error.info)
        self.changed.emit()

    def get(self, annotation_id: str) -> Annotation | None:
        return next((annotation for annotation in self.annotations if annotation.id == annotation_id), None)

    def add(self, start: float, end: float, text: str, author: str = "", part: str = "") -> Annotation:
        self.annotations, annotation = add_annotation(self.annotations, start, end, text, author, part)
        self._save()
        return annotation

    def edit(self, annotation_id: str, **changes: object) -> None:
        self.annotations = edit_annotation(self.annotations, annotation_id, **changes)
        self._save()

    def delete(self, annotation_id: str) -> None:
        self.annotations = delete_annotation(self.annotations, annotation_id)
        self._save()
