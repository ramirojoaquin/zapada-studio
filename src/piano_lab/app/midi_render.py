"""Renderiza el .mid de una fuente a WAV con FluidSynth y un soundfont General MIDI de piano."""
from __future__ import annotations

import logging
import shutil
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, QProcess, Signal

from piano_lab.work import WorkPaths

logger = logging.getLogger(__name__)

SOUNDFONT_CANDIDATES = (
    Path("/usr/share/sounds/sf2/FluidR3_GM.sf2"),
    Path("/usr/share/sounds/sf2/default-GM.sf2"),
    Path("/usr/share/sounds/sf2/TimGM6mb.sf2"),
)
SAMPLE_RATE = 44100
OUTPUT_GAIN = 0.7


class RenderError(RuntimeError):
    """No se pudo renderizar el MIDI; el mensaje se muestra al usuario."""


def find_soundfont() -> Path:
    for candidate in SOUNDFONT_CANDIDATES:
        if candidate.is_file():
            return candidate
    raise RenderError(QCoreApplication.translate(
        "MidiRenderer", "No General MIDI soundfont found: install fluid-soundfont-gm (sudo apt-get install fluid-soundfont-gm)"
    ))


def cached_wav_path(paths: WorkPaths, source: str) -> Path:
    return paths.midi_dir / f"{source}.wav"


def is_cache_current(paths: WorkPaths, source: str) -> bool:
    """El WAV sirve si existe y es más nuevo que el .mid y que el .notes.json."""
    wav = cached_wav_path(paths, source)
    if not wav.is_file():
        return False
    sources = [paths.midi_file(source), paths.notes_file(source)]
    newest = max((path.stat().st_mtime for path in sources if path.is_file()), default=0.0)
    return wav.stat().st_mtime >= newest


def build_fluidsynth_command(fluidsynth: str, soundfont: Path, midi: Path, output: Path) -> list[str]:
    return [
        fluidsynth, "-ni", "-g", str(OUTPUT_GAIN), "-r", str(SAMPLE_RATE), "-T", "wav",
        "-F", str(output), str(soundfont), str(midi),
    ]


class MidiRenderer(QObject):
    """Corre fluidsynth como subproceso y avisa cuando el WAV quedó en la caché."""

    rendered = Signal(str, str)
    failed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._process: QProcess | None = None
        self._source = ""
        self._temporary: Path | None = None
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
        fluidsynth = shutil.which("fluidsynth")
        try:
            if fluidsynth is None:
                raise RenderError(QCoreApplication.translate(
                    "MidiRenderer", "fluidsynth is not installed (sudo apt-get install fluidsynth)"))
            if not midi.is_file():
                raise RenderError(QCoreApplication.translate(
                    "MidiRenderer", "{path} does not exist: this source has no .mid file").format(path=midi))
            soundfont = find_soundfont()
        except RenderError as error:
            logger.error("%s", error)
            self.failed.emit(str(error))
            return
        final.parent.mkdir(parents=True, exist_ok=True)
        self._temporary = final.with_name(final.stem + ".partial.wav")
        self._final = final
        self._source = source
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        process.finished.connect(self._on_finished)
        process.errorOccurred.connect(self._on_error)
        self._process = process
        command = build_fluidsynth_command(fluidsynth, soundfont, midi, self._temporary)
        logger.info("Renderizando %s con %s", midi, command[0])
        process.start(command[0], command[1:])

    def _on_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._fail(QCoreApplication.translate("MidiRenderer", "Could not start fluidsynth"))

    def _on_finished(self, exit_code: int, _status: QProcess.ExitStatus) -> None:
        if self._process is None or self._temporary is None or self._final is None:
            return
        output = bytes(self._process.readAll().data()).decode("utf-8", errors="replace")
        if exit_code != 0 or not self._temporary.is_file():
            self._fail(QCoreApplication.translate("MidiRenderer", "fluidsynth failed (code {code}): {output}").format(
                code=exit_code, output=output[-400:]))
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
