"""What the export dialogs (video, audio) and the chord sheet share: safe file names, the loop range and the
validate-then-accept behavior of a dialog with an error line and an Export button."""
from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel

UNSAFE_NAME = re.compile(r"[/\\\x00-\x1f]+")
FALLBACK_STEM = "zapada"


def safe_file_stem(title: str, fallback: str = FALLBACK_STEM) -> str:
    """A file name from a title: separators and control characters become spaces, edge dots and spaces go."""
    return UNSAFE_NAME.sub(" ", title).strip(" .") or fallback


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

    def accept(self) -> None:
        if not self.problem():
            super().accept()
