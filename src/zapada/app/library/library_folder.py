"""Choosing the library folder (projects and quick works): the Settings selector and the palette action share this
dialog. Contract in docs/formats.md, "Locations and configuration"."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QFileDialog, QWidget

from zapada.runtime import locations


def ask_library_folder(parent: QWidget | None) -> Path | None:
    """Asks for an existing folder; None if cancelled."""
    chosen = QFileDialog.getExistingDirectory(
        parent, QCoreApplication.translate("LibraryFolder", "Choose the library folder"), str(locations.library_dir()))
    return Path(chosen) if chosen else None
