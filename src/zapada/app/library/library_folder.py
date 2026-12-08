"""Elegir la carpeta de la biblioteca (proyectos y obras rápidas): el selector de Settings y la acción de la paleta
comparten este diálogo. Contrato en docs/formats.md, "Ubicaciones y configuración"."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QFileDialog, QWidget

from zapada.runtime import locations


def ask_library_folder(parent: QWidget | None) -> Path | None:
    """Pide una carpeta existente; None si se cancela."""
    chosen = QFileDialog.getExistingDirectory(
        parent, QCoreApplication.translate("LibraryFolder", "Choose the library folder"), str(locations.library_dir()))
    return Path(chosen) if chosen else None
