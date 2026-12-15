"""The window an update shows before the app closes: the installer is checked (a busy bar) and then it says plainly what
happens next. An update is never silent: after this the installation shows its own progress."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QProgressBar, QTextBrowser, QVBoxLayout, QWidget

from zapada.app.ui.content_height import ContentHeight

DIALOG_MINIMUM_WIDTH = 460
NOTES_MINIMUM_SIZE = (520, 360)


class UpdateDialog(QDialog):
    """Three states, one after the other: checking the downloaded installer (can be cancelled), the announcement of
    what happens next (no buttons: the app closes by itself right after) and the failure (a Close button)."""

    def __init__(self, version: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("UpdateDialog")
        self.setWindowTitle(self.tr("Update Zapada Studio"))
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        self.setModal(True)
        self.setMinimumWidth(DIALOG_MINIMUM_WIDTH)
        self.version = version

        self.message_label = QLabel()
        self.message_label.setObjectName("UpdateMessage")
        self.message_label.setWordWrap(True)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("UpdateProgress")
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setTextVisible(False)
        self.buttons = QDialogButtonBox()
        self.cancel_button = self.buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        self.cancel_button.setObjectName("UpdateCancel")
        self.close_button = self.buttons.addButton(QDialogButtonBox.StandardButton.Close)
        self.close_button.setObjectName("UpdateClose")
        self.cancel_button.clicked.connect(self.reject)
        self.close_button.clicked.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self.message_label)
        layout.addWidget(self.progress_bar)
        layout.addWidget(self.buttons)
        self.content_height = ContentHeight(self)
        self.show_checking()

    def show_checking(self) -> None:
        self.message_label.setText(self.tr("Checking the downloaded update (version {version})...").format(
            version=self.version))
        self.progress_bar.setVisible(True)
        self.cancel_button.setVisible(True)
        self.close_button.setVisible(False)

    def show_handoff(self) -> None:
        """What happens next, said before the window closes."""
        self.message_label.setText(self.tr(
            "Zapada Studio will close now, install version {version} and open again. The installation shows its own "
            "progress; this can take a minute or two. Do not turn off the computer.").format(version=self.version))
        self.cancel_button.setVisible(False)
        self.close_button.setVisible(False)

    def show_failure(self) -> None:
        self.message_label.setText(self.tr(
            "The downloaded update did not pass the check, so it was not installed. Zapada Studio keeps working as "
            "before."))
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.close_button.setVisible(True)


class ReleaseNotesDialog(QDialog):
    """What changed in a release (its section of the changelog, Markdown), shown before installing it."""

    def __init__(self, version: str, notes: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ReleaseNotesDialog")
        self.setWindowTitle(self.tr("What's new in Zapada Studio {version}").format(version=version))
        self.setMinimumSize(*NOTES_MINIMUM_SIZE)
        self.notes_view = QTextBrowser()
        self.notes_view.setObjectName("ReleaseNotes")
        self.notes_view.setOpenExternalLinks(True)
        self.notes_view.setMarkdown(notes)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.notes_view)
        layout.addWidget(buttons)
