"""What the export dialogs (video, audio) and the chord sheet share: safe file names, the loop range and the
validate-then-accept behavior of a dialog with an error line and an Export button."""
from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import QStandardPaths
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel

UNSAFE_NAME = re.compile(r"[/\\\x00-\x1f]+")
FALLBACK_STEM = "zapada"


def safe_file_stem(title: str, fallback: str = FALLBACK_STEM) -> str:
    """A file name from a title: separators and control characters become spaces, edge dots and spaces go."""
    return UNSAFE_NAME.sub(" ", title).strip(" .") or fallback


def standard_folder(location: QStandardPaths.StandardLocation) -> Path:
    """The operating system's folder for a kind of file (the user's Movies, Music or Documents folder, wherever the
    system or the user put it); the home folder only when the system reports none."""
    folders = QStandardPaths.standardLocations(location)
    return Path(folders[0]) if folders else Path.home()


def videos_folder() -> Path:
    return standard_folder(QStandardPaths.StandardLocation.MoviesLocation)


def music_folder() -> Path:
    return standard_folder(QStandardPaths.StandardLocation.MusicLocation)


def documents_folder() -> Path:
    return standard_folder(QStandardPaths.StandardLocation.DocumentsLocation)


def suggested_file(folder: Path, name: str) -> str:
    """The path a save dialog starts at: the file name inside the folder."""
    return str(folder / name)


def is_home_folder(folder: Path) -> bool:
    """The home folder itself is never a destination (a subfolder of it is)."""
    return folder == Path.home()


def selected_loop(loop: tuple[float, float] | None, is_loop_chosen: bool) -> tuple[float | None, float | None]:
    """The start and end seconds to export: the loop when it is chosen and marked, else the whole work."""
    if is_loop_chosen and loop is not None:
        return loop
    return None, None


class ValidatedDialog(QDialog):
    """A dialog whose Export button stays disabled while `problem()` returns text, shown in `error_label`."""

    error_label: QLabel
    buttons: QDialogButtonBox

    def problem(self) -> str:
        """Why it cannot be exported yet (empty when it can)."""
        raise NotImplementedError

    def validate(self) -> None:
        problem = self.problem()
        self.error_label.setText(problem)
        self.error_label.setVisible(bool(problem))
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(not problem)

    def showEvent(self, event: QShowEvent) -> None:
        """Grows to the height its wrapped texts need at the width it opens with."""
        super().showEvent(event)
        layout = self.layout()
        if layout is not None and layout.hasHeightForWidth():
            self.resize(self.width(), max(self.height(), layout.totalHeightForWidth(self.width())))

    def accept(self) -> None:
        if not self.problem():
            super().accept()
