"""Exportaciones de la obra (COMP-20 y COMP-30): MIDI de todas las partes, MusicXML, DAWproject y paquete `.zapada`.
Cada una pregunta dónde guardar y corre como trabajo de la cola (`export-work`)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QFileDialog

from zapada.app.ui.live_text import translate
from zapada.app.work.score_actions import ScoreFormat
from zapada.works import library
from zapada.works.export_job import FORMAT_DAW, FORMAT_MIDI, FORMAT_PACKAGE
from zapada.works.package import PACKAGE_EXTENSION
from zapada.works.pipeline import EXPORT_WORK_STAGE

DAW_EXTENSION = ".dawproject"
MIDI_EXTENSION = ".mid"


class WorkExportMixin:
    """Los botones Exportar de la barra de la obra, sin repetir el diálogo de Exportar video."""

    def export_midi(self) -> None:
        self._export_work(FORMAT_MIDI, MIDI_EXTENSION, translate("WorkView", "Export MIDI of all the parts"),
                          translate("WorkView", "MIDI files (*.mid)"))

    def export_musicxml(self) -> None:
        self.export_score(ScoreFormat.MUSICXML.value)

    def export_dawproject(self) -> None:
        self._export_work(FORMAT_DAW, DAW_EXTENSION, translate("WorkView", "Export DAWproject"),
                          translate("WorkView", "DAWproject (*.dawproject)"))

    def export_package(self, include_audio: bool | None = None) -> None:
        if include_audio is None:
            include_audio = self.actions_panel.is_audio_included()
        self._export_work(FORMAT_PACKAGE, PACKAGE_EXTENSION, translate("WorkView", "Export work package"),
                          translate("WorkView", "Zapada work package (*.zapada)"), include_audio)

    def _export_work(self, export_format: str, extension: str, title: str, file_filter: str,
                     include_audio: bool = True) -> None:
        if self.paths is None:
            return
        suggested = str(Path.home() / f"{library.sanitize_work_name(self.work_title())}{extension}")
        target, _filter = QFileDialog.getSaveFileName(self, title, suggested, file_filter)
        if not target:
            return
        destination = Path(target)
        if destination.suffix.lower() != extension:
            destination = destination.with_name(destination.name + extension)
        arguments = ["export-work", str(self.paths.root), "--format", export_format, "--output", str(destination)]
        if not include_audio:
            arguments.append("--no-audio")
        self.queue.enqueue(title, arguments, self.paths.root, EXPORT_WORK_STAGE, work_title=self.work_title())
        self.message_posted.emit(translate("WorkView", "Exporting to {path}: follow it in the Jobs panel").format(
            path=destination))
