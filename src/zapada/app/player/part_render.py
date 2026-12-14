"""The MIDI audio of each part (zapada.audio.part_audio) in the background: it runs `zapada-studio render-parts <work>`
as a subprocess and reports the up-to-date renders; if all of them were already in the cache, it reports at once
without launching anything."""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, Signal

from zapada.app.tasks.jobs import RUN_COMMAND
from zapada.audio import part_audio
from zapada.errors import CodedError, ErrorInfo
from zapada.progress import ProtocolError, parse_line

logger = logging.getLogger(__name__)

RENDER_PARTS_COMMAND = "render-parts"


class PartRenderer(QObject):
    """One render of all the parts at once. `rendered` carries track to render (dict[str, Path]); `progress`, parts done
    and total; `failed`, the structured error. A request that arrives while it runs is repeated when it ends (the
    notes changed meanwhile)."""

    rendered = Signal(object)
    progress = Signal(int, int)
    failed = Signal(object)
    packs_missing = Signal(list)  # ids of the sound packs the parts would sound with and are not downloaded

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._process: QProcess | None = None
        self._root: Path | None = None
        self._is_repeat_wanted = False
        self._error = ErrorInfo()

    def is_busy(self) -> bool:
        return self._process is not None

    def render(self, root: Path) -> None:
        """Emits rendered at once if every part with notes already has its render up to date; otherwise renders the
        missing ones in the background."""
        if self._process is not None:
            self._is_repeat_wanted = self._is_repeat_wanted or self._root == root
            return
        try:
            parts = part_audio.list_note_parts(root)
            renders = part_audio.current_renders(root)
        except CodedError as error:
            logger.error("Could not read the parts of %s: %s", root, error)
            self.failed.emit(error.info)
            return
        missing_packs = part_audio.missing_sound_packs(parts)
        if missing_packs:
            self.packs_missing.emit(missing_packs)
        if len(renders) == len(parts):
            self.rendered.emit(renders)
            return
        self._root, self._is_repeat_wanted, self._error = root, False, ErrorInfo()
        process = QProcess(self)
        process.readyReadStandardOutput.connect(self._read_progress)
        process.finished.connect(self._on_finished)
        process.errorOccurred.connect(self._on_error)
        self._process = process
        logger.info("Rendering the MIDI of %d parts of %s", len(parts) - len(renders), root)
        process.start(RUN_COMMAND[0], [*RUN_COMMAND[1:], RENDER_PARTS_COMMAND, str(root)])

    def cancel(self) -> None:
        """The work was closed: the subprocess ends and nothing is reported (half-made renders are temporary)."""
        process, self._process = self._process, None
        self._root, self._is_repeat_wanted = None, False
        if process is not None:
            process.finished.disconnect(self._on_finished)
            process.errorOccurred.disconnect(self._on_error)
            process.kill()
            process.waitForFinished(3000)
            process.deleteLater()

    def _read_progress(self) -> None:
        if self._process is None:
            return
        while self._process.canReadLine():
            line = bytes(self._process.readLine().data()).decode("utf-8", errors="replace").rstrip("\n")
            try:
                event = parse_line(line)
            except ProtocolError as error:
                logger.warning("render-parts: %s", error)
                continue
            if event is None or event.get("step") != part_audio.STEP_ID:
                continue
            if event["event"] == "progress" and event.get("total"):
                self.progress.emit(int(event["done"]), int(event["total"]))
            elif event["event"] == "fail":
                self._error = ErrorInfo.from_payload(event.get("error"))

    def _on_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._error = ErrorInfo("start-failed", {"script": RUN_COMMAND[0]})
            self._finish(is_ok=False)

    def _on_finished(self, exit_code: int, _status: QProcess.ExitStatus) -> None:
        self._read_progress()
        if exit_code != 0 and not self._error.code:
            output = bytes(self._process.readAllStandardError().data()).decode("utf-8", errors="replace")
            self._error = ErrorInfo("render-parts-failed", {"exit_code": exit_code}, output[-400:])
        self._finish(is_ok=exit_code == 0)

    def _finish(self, is_ok: bool) -> None:
        root, process, self._process = self._root, self._process, None
        if process is not None:
            process.deleteLater()
        if root is None:
            return
        if self._is_repeat_wanted:
            self.render(root)
            return
        try:
            renders = part_audio.current_renders(root)
        except CodedError as error:
            self.failed.emit(error.info)
            return
        if renders:
            self.rendered.emit(renders)
        if not is_ok:
            logger.error("render-parts failed in %s: %s", root, self._error)
            self.failed.emit(self._error)
