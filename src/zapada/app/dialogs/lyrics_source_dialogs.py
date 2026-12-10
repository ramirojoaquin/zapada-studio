"""Diálogos para elegir la letra (COMP-16): búsqueda en LRCLIB con el título y el artista que el usuario ve y puede
cambiar, y texto pegado. La búsqueda corre en segundo plano y solo sale cuando el usuario aprieta Buscar."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from zapada.app.tasks.error_messages import exception_text
from zapada.app.ui import theme
from zapada.app.ui.live_text import translate
from zapada.app.ui.workers import LatestTask
from zapada.errors import CodedError
from zapada.lyrics.lrclib import LrclibClient, LrclibResult

RESULT_ROLE = Qt.ItemDataRole.UserRole


def duration_text(seconds: float) -> str:
    total = round(seconds)
    return f"{total // 60}:{total % 60:02d}"


def result_text(result: LrclibResult) -> str:
    """Una línea de la lista de resultados: título, artista, álbum, duración y si la letra trae tiempos."""
    parts = [result.title, result.artist]
    if result.album:
        parts.append(result.album)
    if result.duration:
        parts.append(duration_text(result.duration))
    if result.is_instrumental:
        parts.append(translate("LyricsSourceDialog", "instrumental"))
    elif result.synced_lyrics:
        parts.append(translate("LyricsSourceDialog", "with times"))
    elif result.plain_lyrics:
        parts.append(translate("LyricsSourceDialog", "text only"))
    return "  |  ".join(parts)


class LrclibSearchDialog(QDialog):
    """Título y artista editables, botón Buscar y la lista de resultados; `chosen_result()` es el que se eligió."""

    def __init__(self, title: str, artist: str, duration: float | None, client: LrclibClient | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("LrclibSearchDialog")
        self.setWindowTitle(translate("LyricsSourceDialog", "Search lyrics on LRCLIB"))
        self.heading = QLabel(translate("LyricsSourceDialog", "Search the lyrics on LRCLIB"))
        self.heading.setObjectName("Title")
        self.setMinimumWidth(560)
        self._duration = duration
        self._client = client or LrclibClient()
        self.search_task = LatestTask("buscar la letra en LRCLIB", self)
        self.search_task.finished.connect(self._show_results)
        self.search_task.failed.connect(self._show_failure)
        self.title_edit = QLineEdit(title)
        self.title_edit.setObjectName("LrclibTitle")
        self.artist_edit = QLineEdit(artist)
        self.artist_edit.setObjectName("LrclibArtist")
        self.search_button = QPushButton(translate("LyricsSourceDialog", "Search"))
        self.search_button.setObjectName("LrclibSearch")
        self.results = QListWidget()
        self.results.setObjectName("LrclibResults")
        self.results_hint = QLabel(translate(
            "LyricsSourceDialog", "Check the title and the artist, then press Search. The lyrics that match show up "
                                  "here, the closest in length to this work first."))
        self.results_hint.setObjectName("Caption")
        self.results_hint.setWordWrap(True)
        self.results_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.results.setMinimumHeight(140)
        self.status = QLabel(translate("LyricsSourceDialog", "Only the title and the artist above are sent to "
                                                              "LRCLIB, and only when you press Search."))
        self.status.setObjectName("Caption")
        self.status.setWordWrap(True)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.use_button = self.buttons.addButton(translate("LyricsSourceDialog", "Use these lyrics"),
                                                 QDialogButtonBox.ButtonRole.AcceptRole)
        self.use_button.setObjectName("LrclibUse")
        self.use_button.setAutoDefault(False)
        self.search_button.setAutoDefault(False)
        self.use_button.setEnabled(False)
        form = QFormLayout()
        form.addRow(translate("LyricsSourceDialog", "Title"), self.title_edit)
        form.addRow(translate("LyricsSourceDialog", "Artist"), self.artist_edit)
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.heading)
        layout.addLayout(form)
        layout.addWidget(self.search_button)
        layout.addWidget(self.results_hint, 1)
        layout.addWidget(self.results, 1)
        self.results.hide()
        layout.addWidget(self.status)
        layout.addWidget(self.buttons)
        self.search_button.clicked.connect(self.search)
        self.title_edit.returnPressed.connect(self.search)
        self.artist_edit.returnPressed.connect(self.search)
        self.results.currentItemChanged.connect(self._on_current_changed)
        self.results.itemDoubleClicked.connect(lambda _item: self._accept_if_usable())
        self.buttons.accepted.connect(self._accept_if_usable)
        self.buttons.rejected.connect(self.reject)

    def search(self) -> None:
        """Pide a LRCLIB lo que dicen hoy los campos."""
        title, artist = self.title_edit.text(), self.artist_edit.text()
        if not title.strip():
            self.status.setText(translate("LyricsSourceDialog", "Type the title of the song first."))
            return
        self.results.clear()
        self.results_hint.hide()
        self.results.show()
        self.use_button.setEnabled(False)
        self.search_button.setEnabled(False)
        self.status.setText(translate("LyricsSourceDialog", "Searching..."))
        self.search_task.start(self._search_lyrics, self._client, title, artist, self._duration)

    @staticmethod
    def _search_lyrics(client: LrclibClient, title: str, artist: str,
                       duration: float | None) -> list[LrclibResult] | CodedError:
        """Runs in the background thread; the error comes back as a value so the UI thread can translate it."""
        try:
            return client.search(title, artist, duration)
        except CodedError as error:
            return error

    def _show_results(self, results: list[LrclibResult] | CodedError) -> None:
        self.search_button.setEnabled(True)
        if isinstance(results, CodedError):
            self.status.setText(exception_text(results))
            return
        for result in results:
            item = QListWidgetItem(result_text(result))
            item.setData(RESULT_ROLE, result)
            if not result.has_lyrics:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self.results.addItem(item)
        if not results:
            self.status.setText(translate("LyricsSourceDialog", "LRCLIB has no lyrics for that title and artist."))
            return
        self.status.setText(translate("LyricsSourceDialog", "{count} results. The ones closest in length to this "
                                                              "work come first.").format(count=len(results)))
        usable = next((row for row in range(self.results.count())
                       if self.results.item(row).flags() & Qt.ItemFlag.ItemIsEnabled), -1)
        if usable >= 0:
            self.results.setCurrentRow(usable)

    def _show_failure(self, message: str) -> None:
        self.search_button.setEnabled(True)
        self.status.setText(message)

    def _on_current_changed(self) -> None:
        self.use_button.setEnabled(self.chosen_result() is not None)

    def chosen_result(self) -> LrclibResult | None:
        item = self.results.currentItem()
        result = item.data(RESULT_ROLE) if item is not None else None
        return result if isinstance(result, LrclibResult) and result.has_lyrics else None

    def _accept_if_usable(self) -> None:
        if self.chosen_result() is not None:
            self.accept()

    def done(self, code: int) -> None:
        self.search_task.cancel()
        super().done(code)


class PasteLyricsDialog(QDialog):
    """Un cuadro de texto para pegar la letra, un verso por línea; también acepta marcas de tiempo `[mm:ss.xx]`."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PasteLyricsDialog")
        self.setWindowTitle(translate("LyricsSourceDialog", "Paste lyrics"))
        self.setMinimumSize(480, 360)
        self.editor = QPlainTextEdit()
        self.editor.setObjectName("PasteLyricsText")
        self.editor.setPlaceholderText(translate("LyricsSourceDialog", "One verse per line. Lines with [mm:ss.xx] "
                                                                       "marks keep those times."))
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.use_button = self.buttons.addButton(translate("LyricsSourceDialog", "Use this text"),
                                                 QDialogButtonBox.ButtonRole.AcceptRole)
        self.use_button.setObjectName("PasteLyricsUse")
        self.use_button.setEnabled(False)
        layout = QVBoxLayout(self)
        layout.addWidget(self.editor)
        layout.addWidget(self.buttons)
        self.editor.textChanged.connect(lambda: self.use_button.setEnabled(bool(self.editor.toPlainText().strip())))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

    def text(self) -> str:
        return self.editor.toPlainText()
