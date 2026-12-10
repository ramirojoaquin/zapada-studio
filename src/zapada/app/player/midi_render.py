"""Renders a source's .mid to WAV with the open piano (sfizz) or, without it, FluidSynth and a General MIDI soundfont.
"""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, Signal

from zapada.audio.soundfont import build_render_command, failure_code, normalize_peak
from zapada.errors import CodedError, ErrorInfo
from zapada.files import partial_path
from zapada.works.work import SCORE_NOTE_SOURCES, WorkPaths

logger = logging.getLogger(__name__)


def cached_wav_path(paths: WorkPaths, source: str) -> Path:
    """Where a source's rendered WAV goes. The notes of an imported score are already rendered to audio.wav when it is
    imported (and when the tempo changes), so they use that file instead of a copy in midi/."""
    if source in SCORE_NOTE_SOURCES and paths.score_file(source, "musicxml").is_file():
        return paths.audio_file
    return paths.midi_dir / f"{source}.wav"


def is_cache_current(paths: WorkPaths, source: str) -> bool:
    """The WAV is usable if it exists and is newer than the .mid and the .notes.json."""
    wav = cached_wav_path(paths, source)
    if not wav.is_file():
        return False
    sources = [paths.midi_file(source), paths.notes_file(source)]
    newest = max((path.stat().st_mtime for path in sources if path.is_file()), default=0.0)
    return wav.stat().st_mtime >= newest


class MidiRenderer(QObject):
    """Runs the renderer (sfizz or fluidsynth) as a subprocess and reports when the WAV is in the cache. `failed`
    carries the ErrorInfo of the failure, with a code of error_messages."""

    rendered = Signal(str, str)
    failed = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._process: QProcess | None = None
        self._source = ""
        self._temporary: Path | None = None
        self._command: list[str] = []
        self._final: Path | None = None

    def is_busy(self) -> bool:
        return self._process is not None

    def render(self, paths: WorkPaths, source: str) -> None:
        """If the cache is up to date it emits rendered at once; otherwise it renders in the background."""
        if self._process is not None:
            return
        final = cached_wav_path(paths, source)
        if is_cache_current(paths, source):
            self.rendered.emit(source, str(final))
            return
        midi = paths.midi_file(source)
        temporary = partial_path(final)
        if not midi.is_file():
            self._fail(ErrorInfo("midi-render-source-missing", {"path": str(midi)}))
            return
        try:
            command = build_render_command(midi, temporary)
        except CodedError as error:
            self._fail(error.info)
            return
        final.parent.mkdir(parents=True, exist_ok=True)
        self._temporary = temporary
        self._command = command
        self._final = final
        self._source = source
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        process.finished.connect(self._on_finished)
        process.errorOccurred.connect(self._on_error)
        self._process = process
        logger.info("Rendering %s with %s", midi, command[0])
        process.start(command[0], command[1:])

    def _on_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._fail(ErrorInfo("command-not-run", {"tool": Path(self._command[0]).name},
                                 self._process.errorString() if self._process is not None else ""))

    def _on_finished(self, exit_code: int, _status: QProcess.ExitStatus) -> None:
        if self._process is None or self._temporary is None or self._final is None:
            return
        output = bytes(self._process.readAll().data()).decode("utf-8", errors="replace")
        if exit_code != 0 or not self._temporary.is_file():
            self._fail(ErrorInfo(failure_code(self._command), {"exit_code": exit_code}, output[-400:].strip()))
            return
        try:
            normalize_peak(self._temporary)
        except (OSError, RuntimeError) as error:
            self._fail(ErrorInfo("midi-render-normalize-failed", detail=str(error)))
            return
        try:
            self._temporary.replace(self._final)
        except OSError as error:
            self._fail(ErrorInfo("midi-render-write-failed", {"path": str(self._final)}, str(error)))
            return
        source, final = self._source, self._final
        self._release()
        self.rendered.emit(source, str(final))

    def _fail(self, error: ErrorInfo) -> None:
        logger.error("Could not render the MIDI: %s", error)
        if self._temporary is not None:
            self._temporary.unlink(missing_ok=True)
        self._release()
        self.failed.emit(error)

    def _release(self) -> None:
        process, self._process = self._process, None
        if process is not None:
            process.deleteLater()
