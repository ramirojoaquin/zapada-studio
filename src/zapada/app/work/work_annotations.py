"""Anotaciones en la vista de obra (COMP-30): el documento de la obra abierta, la regla del multipista y el panel."""
from __future__ import annotations

import logging

from zapada.app.tasks.error_messages import error_text
from zapada.app.work.annotations_store import AnnotationsDocument
from zapada.errors import CodedError, ErrorInfo
from zapada.works.parts import available_parts

logger = logging.getLogger(__name__)


class WorkAnnotationsMixin:
    """Las anotaciones de WorkView: texto anclado a un instante o a un tramo, con autor y parte."""

    def _open_annotations(self) -> None:
        if self.annotations is not None:
            self.annotations.deleteLater()
        self.annotations = AnnotationsDocument(self.paths.annotations_file, self)
        self.annotations.changed.connect(self._on_annotations_changed)
        self.annotations.error_occurred.connect(self._on_annotations_error)
        self.annotations_panel.set_document(self.annotations)
        self.annotations_panel.set_parts(self._annotation_parts())
        self._on_annotations_changed()

    def _annotation_parts(self) -> list[tuple[str, str]]:
        try:
            return [(part.track, part.name or part.track) for part in available_parts(self.paths.root)]
        except CodedError as error:
            logger.error("Partes para las anotaciones: %s", error)
            return []

    def add_annotation_here(self) -> None:
        """Una anotación en la posición actual, o sobre el loop si hay uno."""
        if self.annotations is None:
            return
        start = self.controller.current_time()
        loop = self._loop_range
        self.annotations_panel.create(*(loop if loop is not None else (start, start)))

    def add_annotation_at(self, seconds: float) -> None:
        """Una anotación en el instante `seconds` (el clic derecho sobre la regla de la multipista)."""
        if self.annotations is not None:
            self.annotations_panel.create(seconds, seconds)

    def _on_annotation_clicked(self, annotation_id: str) -> None:
        annotation = None if self.annotations is None else self.annotations.get(annotation_id)
        if annotation is None:
            return
        self.controller.seek(annotation.start)
        self.annotations_panel.select(annotation_id)
        self.annotations_panel.edit(annotation_id)

    def _on_annotations_changed(self) -> None:
        if self.annotations is not None:
            self.multitrack.set_annotations(self.annotations.annotations)

    def _on_annotations_error(self, error: ErrorInfo) -> None:
        self.message_posted.emit(error_text(error))
