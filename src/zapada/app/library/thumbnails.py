"""Thumbnails of the library cards: made in the background (ffmpeg for videos, the first page for scores), cached
with the work and decoded off the UI thread."""
from __future__ import annotations

import logging
import shutil
import weakref
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QProcess
from PySide6.QtGui import QImage, QPixmap

from zapada.app.library.score_thumbnail import make_score_thumbnail
from zapada.app.ui.workers import KeyedTasks
from zapada.files import partial_path
from zapada.works import library
from zapada.works.media import MediaKind
from zapada.works.work import WorkPaths

if TYPE_CHECKING:
    from zapada.app.library.library_view import LibraryModel

logger = logging.getLogger(__name__)


def read_thumbnail(path: Path) -> QImage:
    """Decodes a thumbnail in a worker thread; the QPixmap is built later in the UI thread."""
    image = QImage(str(path))
    if image.isNull():
        raise ValueError(f"Could not read the thumbnail {path}")
    return image



class ThumbnailMaker:
    """Makes thumbnails in the background and caches them in analysis/thumb.jpg: with ffmpeg one at a time for videos,
    and in worker threads the first page of scores. The existing ones are decoded in worker threads."""

    def __init__(self, model: LibraryModel, parent) -> None:
        self.model = model
        # The library keeps this object: it looks at the library through a weak reference so it does not close a cycle.
        self._parent = weakref.ref(parent)
        self.ffmpeg = shutil.which("ffmpeg")
        self.pending: list[library.WorkEntry] = []
        self.process: QProcess | None = None
        self.current: library.WorkEntry | None = None
        self._partial: Path | None = None
        self.readers = KeyedTasks("leer una miniatura", parent)
        self.readers.finished.connect(self._on_thumbnail_read)
        self.readers.failed.connect(self._on_thumbnail_failed)
        self.score_makers = KeyedTasks("dibujar la miniatura de una partitura", parent)
        self.score_makers.finished.connect(self._on_score_thumbnail_made)
        self.score_makers.failed.connect(self._on_thumbnail_failed)

    def request(self, entries: list[library.WorkEntry]) -> None:
        self.pending = []
        for entry in entries:
            target = library.thumbnail_file(entry.paths)
            if target.is_file():
                self.readers.submit(entry.root, read_thumbnail, target)
            elif entry.kind == MediaKind.SCORE:
                self.score_makers.submit(entry.root, make_score_thumbnail, entry.paths, entry.original, target)
            elif entry.video is not None and self.ffmpeg:
                self.pending.append(entry)
        self._start_next()

    def _on_score_thumbnail_made(self, root: Path, _result: object) -> None:
        self.readers.submit(root, read_thumbnail, library.thumbnail_file(WorkPaths(root)))

    def _on_thumbnail_read(self, root: Path, image: QImage) -> None:
        self.model.set_thumbnail(root, QPixmap.fromImage(image))

    def _on_thumbnail_failed(self, root: Path, message: str) -> None:
        logger.error("No thumbnail for %s: %s", root, message)

    def stop(self) -> None:
        """Stops the running ffmpeg without touching the cache (the partial file is dropped on the next run)."""
        self.pending = []
        self.readers.cancel_all()
        self.score_makers.cancel_all()
        if self.process is not None:
            self.process.finished.disconnect(self._on_finished)
            self.process.errorOccurred.disconnect(self._on_error)
            self.process.kill()
            self.process.waitForFinished(1000)
            self.process = None

    def _on_error(self, error: QProcess.ProcessError) -> None:
        logger.error("Thumbnail ffmpeg failed: %s", error)
        # A process that never started emits no `finished`: without this the queue would stay stuck on it.
        if error == QProcess.ProcessError.FailedToStart and self.process is not None:
            self._finish_current(is_ok=False)

    def _start_next(self) -> None:
        if self.process is not None or not self.pending:
            return
        self.current = self.pending.pop(0)
        target = library.thumbnail_file(self.current.paths)
        target.parent.mkdir(parents=True, exist_ok=True)
        self._partial = partial_path(target)
        command = library.build_thumbnail_command(self.ffmpeg, self.current.video, self._partial,
                                                  library.thumbnail_seconds(self.current.duration))
        self.process = QProcess(self._parent())
        self.process.finished.connect(self._on_finished)
        self.process.errorOccurred.connect(self._on_error)
        self.process.start(command[0], command[1:])

    def _on_finished(self, exit_code: int, _status) -> None:
        self._finish_current(is_ok=exit_code == 0)

    def _finish_current(self, is_ok: bool) -> None:
        """Keeps the thumbnail ffmpeg wrote (or drops its partial file) and starts the next one."""
        entry, process, partial = self.current, self.process, self._partial
        self.process, self.current, self._partial = None, None, None
        target = library.thumbnail_file(entry.paths)
        if is_ok and partial.is_file():
            try:
                partial.replace(target)
            except OSError as error:
                logger.error("Could not keep the thumbnail of %s: %s", entry.root, error)
            else:
                self.readers.submit(entry.root, read_thumbnail, target)
        else:
            message = bytes(process.readAllStandardError()).decode(errors="replace").strip() or process.errorString()
            logger.error("Could not make the thumbnail of %s: %s", entry.root, message)
            partial.unlink(missing_ok=True)
        process.deleteLater()
        self._start_next()
