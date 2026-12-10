"""The one way to run a modal dialog that is created for a single use."""
from __future__ import annotations

from PySide6.QtWidgets import QDialog


def run_dialog(dialog: QDialog) -> bool:
    """Run `dialog` modally and report whether it was accepted.

    Qt keeps a dialog created with a parent alive until the parent dies, and each live dialog keeps its translation
    and style bindings, so every language or theme change would rebuild all the dialogs ever opened. The dialog is
    scheduled for deletion on the way out; its fields stay readable until control returns to the event loop.
    """
    try:
        return dialog.exec() == QDialog.DialogCode.Accepted
    finally:
        dialog.deleteLater()
