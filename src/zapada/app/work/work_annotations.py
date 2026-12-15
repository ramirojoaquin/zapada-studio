"""Annotations in the work view: the document of the open work, the multitrack ruler and the panel."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from zapada.app.tasks.error_messages import error_text
from zapada.app.viewers.viewer_menus import part_name
from zapada.app.work.annotations_store import AnnotationsDocument
from zapada.errors import CodedError, ErrorInfo
from zapada.works.parts import available_parts

if TYPE_CHECKING:
    from zapada.app.work.work_view_host import WorkViewHost
else:
    WorkViewHost = object

logger = logging.getLogger(__name__)


class WorkAnnotationsMixin(WorkViewHost):
    """The annotations of WorkView: text anchored to an instant or to a span, with author and part."""

    def _init_annotations_state(self) -> None:
        self.annotations: AnnotationsDocument | None = None

    def _connect_annotations_signals(self) -> None:
        self.annotations_panel.jump_requested.connect(self.controller.seek)
        self.annotations_panel.add_requested.connect(self.add_annotation_here)
        self.multitrack.annotation_requested.connect(self._on_annotation_clicked)
        self.multitrack.view.annotation_add_requested.connect(self.add_annotation_at)

    def _open_annotations(self) -> None:
        self.annotations = AnnotationsDocument(self.paths.annotations_file, self)
        self.annotations.changed.connect(self._on_annotations_changed)
        self.annotations.error_occurred.connect(self._on_annotations_error)
        self.annotations_panel.set_document(self.annotations)
        self.annotations_panel.set_parts(self._annotation_parts())
        self._on_annotations_changed()

    def _close_annotations(self) -> None:
        """The annotations of the closed work leave the panel, so nothing edits a work that is gone."""
        self.annotations_panel.set_document(None)
        if self.annotations is not None:
            self.annotations.deleteLater()
            self.annotations = None

    def _annotation_parts(self) -> list[tuple[str, str]]:
        try:
            return [(part.track, part_name(part)) for part in available_parts(self.paths.root)]
        except CodedError as error:
            logger.error("Parts for the annotations of %s: %s", self.paths.root, error)
            return []

    def add_annotation_here(self) -> None:
        """An annotation at the current position, or over the loop if there is one."""
        if self.annotations is None:
            return
        start = self.controller.current_time()
        loop = self._loop_range
        self.annotations_panel.create(*(loop if loop is not None else (start, start)))

    def add_annotation_at(self, seconds: float) -> None:
        """An annotation at the instant `seconds` (the right click on the multitrack ruler)."""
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
