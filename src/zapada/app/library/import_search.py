"""Buscador y lista de canciones del cuadro de obra nueva (COMP-22 y COMP-23).

Busca en YouTube con yt-dlp (`ytsearch`, sin cuenta ni clave) o lee las canciones de una lista, las muestra con miniatura,
título, canal y duración y deja marcar cuáles importar. Solo viaja el texto buscado o la URL de la lista (OTR-11); el
usuario responde por los derechos de lo que baja (decisión 25), y el aviso se ve junto al buscador."""
from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from zapada.app.tasks.step_labels import format_clock
from zapada.app.ui import theme
from zapada.app.ui.workers import KeyedTasks, LatestTask
from zapada.works import media_listing
from zapada.works.media_listing import ListedEntry, Listing

logger = logging.getLogger(__name__)

THUMBNAIL_SIZE = QSize(96, 54)
ENTRY_ROLE = Qt.ItemDataRole.UserRole


class ImportSearchPanel(QWidget):
    """`selection_changed` se emite al marcar o desmarcar un resultado, o al cambiar los resultados. Las funciones que
    tocan la red se buscan en `media_listing` en cada uso, así las pruebas ponen las suyas sin red."""

    selection_changed = Signal()

    def __init__(self, source_text: Callable[[], str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.source_text = source_text
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(self.tr("Search YouTube..."))
        self.search_edit.setClearButtonEnabled(True)
        self.search_button = QPushButton(self.tr("Search"))
        self.search_button.setObjectName("SearchYoutube")
        self.list_button = QPushButton(self.tr("Show list"))
        self.list_button.setToolTip(self.tr("Lists the songs of the playlist or album in the URL, to choose which to import."))
        self.list_button.setObjectName("ShowList")
        self.rights_label = QLabel(self.tr(
            "You are responsible for having the rights to what you download. Searches send only the text you type; "
            "no audio leaves your computer."))
        self.rights_label.setWordWrap(True)
        self.rights_label.setObjectName("Caption")
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("Caption")
        self.status_label.hide()
        self.results = QListWidget()
        self.results.setObjectName("ImportResults")
        self.results.setIconSize(THUMBNAIL_SIZE)
        self.results.setMinimumHeight(180)
        self.results.hide()
        self.select_all_button = QPushButton(self.tr("Select all"))
        self.select_none_button = QPushButton(self.tr("Select none"))
        self.selected_label = QLabel()
        self.selected_label.setObjectName("Caption")
        self.selection_row = QWidget()
        search_row = QHBoxLayout()
        search_row.addWidget(self.search_edit, 1)
        search_row.addWidget(self.search_button)
        search_row.addWidget(self.list_button)
        selection_layout = QHBoxLayout(self.selection_row)
        selection_layout.setContentsMargins(0, 0, 0, 0)
        selection_layout.addWidget(self.select_all_button)
        selection_layout.addWidget(self.select_none_button)
        selection_layout.addWidget(self.selected_label, 1)
        self.selection_row.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addLayout(search_row)
        layout.addWidget(self.rights_label)
        layout.addWidget(self.status_label)
        layout.addWidget(self.results)
        layout.addWidget(self.selection_row)
        self._search_task = LatestTask("youtube-search", self)
        self._search_task.finished.connect(self._show_entries)
        self._search_task.failed.connect(self._show_failure)
        self._thumbnails = KeyedTasks("import-thumbnails", self)
        self._thumbnails.finished.connect(self._set_thumbnail)
        self._thumbnails.failed.connect(self._log_thumbnail_failure)
        self.search_button.clicked.connect(self.start_search)
        self.search_edit.returnPressed.connect(self.start_search)
        self.list_button.clicked.connect(self.start_listing)
        self.select_all_button.clicked.connect(lambda: self._set_all_checked(True))
        self.select_none_button.clicked.connect(lambda: self._set_all_checked(False))
        self.results.itemChanged.connect(self._on_item_changed)

    def start_search(self) -> None:
        query = self.search_edit.text().strip()
        if not query:
            return
        self._begin(self.tr("Searching..."))
        self._search_task.start(media_listing.search_videos, query)

    def start_listing(self) -> None:
        url = self.source_text().strip()
        if not url:
            self._show_status(self.tr("Paste the URL of a playlist or album first."))
            return
        self._begin(self.tr("Reading the list..."))
        self._search_task.start(media_listing.read_listing, url)

    def _begin(self, message: str) -> None:
        self._thumbnails.cancel_all()
        self.search_button.setEnabled(False)
        self.list_button.setEnabled(False)
        self._show_status(message)

    def _end(self) -> None:
        self.search_button.setEnabled(True)
        self.list_button.setEnabled(True)

    def _show_status(self, message: str) -> None:
        self.status_label.setText(message)
        self.status_label.setVisible(bool(message))

    def _show_failure(self, message: str) -> None:
        logger.warning("La búsqueda o la lista falló: %s", message)
        self._end()
        self._show_status(self.tr("Could not get the results: {error}").format(error=message))

    def _show_entries(self, result: object) -> None:
        self._end()
        entries: tuple[ListedEntry, ...] = (tuple(result.entries) if isinstance(result, Listing)
                                            else tuple(result))
        self.results.blockSignals(True)
        self.results.clear()
        for index, entry in enumerate(entries):
            self.results.addItem(self._make_item(entry))
            if entry.thumbnail_url:
                self._thumbnails.submit(index, media_listing.download_thumbnail_bytes, entry.thumbnail_url)
        self.results.blockSignals(False)
        self.results.setVisible(bool(entries))
        self.selection_row.setVisible(bool(entries))
        self._show_status("" if entries else self.tr("No results."))
        self._update_selected_label()
        self.selection_changed.emit()

    @staticmethod
    def _make_item(entry: ListedEntry) -> QListWidgetItem:
        details = " · ".join(part for part in (entry.channel, format_clock(entry.duration) if entry.duration else "")
                             if part)
        item = QListWidgetItem(f"{entry.title}\n{details}" if details else entry.title)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Unchecked)
        item.setData(ENTRY_ROLE, entry)
        item.setSizeHint(QSize(0, THUMBNAIL_SIZE.height() + theme.SPACE_2))
        return item

    def _set_thumbnail(self, index: object, content: object) -> None:
        item = self.results.item(int(index))
        pixmap = QPixmap()
        if item is None or not pixmap.loadFromData(content):
            return
        item.setIcon(pixmap.scaled(THUMBNAIL_SIZE, Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation))

    @staticmethod
    def _log_thumbnail_failure(index: object, message: str) -> None:
        logger.warning("Sin miniatura para el resultado %s: %s", index, message)

    def _set_all_checked(self, is_checked: bool) -> None:
        state = Qt.CheckState.Checked if is_checked else Qt.CheckState.Unchecked
        self.results.blockSignals(True)
        for row in range(self.results.count()):
            self.results.item(row).setCheckState(state)
        self.results.blockSignals(False)
        self._on_item_changed()

    def _on_item_changed(self, _item: QListWidgetItem | None = None) -> None:
        self._update_selected_label()
        self.selection_changed.emit()

    def _update_selected_label(self) -> None:
        self.selected_label.setText(self.tr("{count} of {total} selected").format(
            count=len(self.checked_entries()), total=self.results.count()))

    def checked_entries(self) -> list[ListedEntry]:
        """Los resultados marcados, en el orden de la lista."""
        return [self.results.item(row).data(ENTRY_ROLE) for row in range(self.results.count())
                if self.results.item(row).checkState() == Qt.CheckState.Checked]
