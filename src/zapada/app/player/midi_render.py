"""Renderiza el .mid de una fuente a WAV con el piano abierto (sfizz) o, sin él, FluidSynth y un soundfont General MIDI."""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, QProcess, Signal

from zapada.app.tasks.error_messages import error_message
from zapada.audio.soundfont import build_render_command, failure_code, normalize_peak
from zapada.errors import CodedError
from zapada.works.pipeline import SCORE_NOTE_SOURCES
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)


class RenderError(RuntimeError):
    """No se pudo renderizar el MIDI; el mensaje se muestra al usuario."""


def cached_wav_path(paths: WorkPaths, source: str) -> Path:
    """Dónde queda el WAV renderizado de una fuente. Las notas de una partitura importada ya se renderizan a audio.wav
    al importarla (y al cambiar el tempo), así que usan ese archivo en vez de un duplicado en midi/."""
    if source in SCORE_NOTE_SOURCES and (paths.score_dir / f"{source}.musicxml").is_file():
        return paths.audio_file
    return paths.midi_dir / f"{source}.wav"


def is_cache_current(paths: WorkPaths, source: str) -> bool:
    """El WAV sirve si existe y es más nuevo que el .mid y que el .notes.json."""
    wav = cached_wav_path(paths, source)
    if not wav.is_file():
        return False
    sources = [paths.midi_file(source), paths.notes_file(source)]
    newest = max((path.stat().st_mtime for path in sources if path.is_file()), default=0.0)
    return wav.stat().st_mtime >= newest


class MidiRenderer(QObject):
    """Corre el renderizador (sfizz o fluidsynth) como subproceso y avisa cuando el WAV quedó en la caché."""

    rendered = Signal(str, str)
    failed = Signal(str)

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
        """Si la caché está al día emite rendered enseguida; si no, renderiza en segundo plano."""
        if self._process is not None:
            return
        final = cached_wav_path(paths, source)
        if is_cache_current(paths, source):
            self.rendered.emit(source, str(final))
            return
        midi = paths.midi_file(source)
        temporary = final.with_name(final.stem + ".partial.wav")
        try:
            if not midi.is_file():
                raise RenderError(QCoreApplication.translate(
                    "MidiRenderer", "{path} does not exist: this source has no .mid file").format(path=midi))
            command = build_render_command(midi, temporary)
        except RenderError as error:
            logger.error("%s", error)
            self.failed.emit(str(error))
            return
        except CodedError as error:
            message = error_message(error.info)
            logger.error("%s", message)
            self.failed.emit(message)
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
        logger.info("Renderizando %s con %s", midi, command[0])
        process.start(command[0], command[1:])

    def _on_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._fail(QCoreApplication.translate("MidiRenderer", "Could not start the audio renderer"))

    def _on_finished(self, exit_code: int, _status: QProcess.ExitStatus) -> None:
        if self._process is None or self._temporary is None or self._final is None:
            return
        output = bytes(self._process.readAll().data()).decode("utf-8", errors="replace")
        if exit_code != 0 or not self._temporary.is_file():
            self._fail(error_message(CodedError(failure_code(self._command), exit_code=exit_code).info)
                       + f": {output[-400:]}")
            return
        try:
            normalize_peak(self._temporary)
        except (OSError, RuntimeError) as error:
            self._fail(QCoreApplication.translate("MidiRenderer", "Could not normalize the rendered audio: {error}").format(
                error=error))
            return
        self._temporary.replace(self._final)
        source, final = self._source, self._final
        self._release()
        self.rendered.emit(source, str(final))

    def _fail(self, message: str) -> None:
        logger.error("%s", message)
        if self._temporary is not None:
            self._temporary.unlink(missing_ok=True)
        self._release()
        self.failed.emit(message)

    def _release(self) -> None:
        process, self._process = self._process, None
        if process is not None:
            process.deleteLater()
