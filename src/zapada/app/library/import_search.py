"""Buscador y lista de canciones del cuadro de obra nueva (COMP-22 y COMP-23).

Un solo campo: lo que se escribe es una URL (se usa tal cual o se lista, si es de una lista de reproducción o un álbum)
o un texto (se busca en YouTube con yt-dlp, `ytsearch`, sin cuenta ni clave). Los resultados se muestran con miniatura,
título, canal y duración y se marcan los que se quieren importar, con un clic en cualquier parte de la fila. Solo viaja
el texto buscado o la URL de la lista (OTR-11); el usuario responde por los derechos de lo que baja (decisión 25), y el
aviso se ve junto al buscador."""
from __future__ import annotations

import logging
import re
from collections.abc import Callable

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QMouseEvent, QPixmap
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
# Ancho de la zona del casillero a la izquierda de cada fila: ahí el clic lo resuelve el propio casillero.
CHECK_ZONE_WIDTH = 28
URL_PATTERN = re.compile(r"^(?:[a-z][a-z0-9+.-]*://|www\.)", re.IGNORECASE)


def looks_like_url(text: str) -> bool:
    """Si lo escrito es una dirección y no un texto para buscar."""
    return bool(URL_PATTERN.match(text.strip()))


class ResultList(QListWidget):
    """La lista de resultados: un clic en cualquier parte de una fila habilitada la marca o la desmarca."""

    def mousePressEvent(self, event: QMouseEvent) -> None:
        item = self.itemAt(event.position().toPoint())
        if item is not None and item.flags() & Qt.ItemFlag.ItemIsEnabled and event.button() == Qt.MouseButton.LeftButton:
            is_on_checkbox = event.position().x() < self.visualItemRect(item).left() + CHECK_ZONE_WIDTH
            if not is_on_checkbox:
                is_checked = item.checkState() == Qt.CheckState.Checked
                item.setCheckState(Qt.CheckState.Unchecked if is_checked else Qt.CheckState.Checked)
        super().mousePressEvent(event)


class ImportSearchPanel(QWidget):
    """`selection_changed` se emite al marcar o desmarcar un resultado, o al cambiar los resultados. Las funciones que
    tocan la red se buscan en `media_listing` en cada uso, así las pruebas ponen las suyas sin red."""

    selection_changed = Signal()

    def __init__(self, source_text: Callable[[], str], search_edit: QLineEdit | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.source_text = source_text
        self.search_edit = search_edit if search_edit is not None else QLineEdit()
        self.search_edit.setPlaceholderText(self.tr("Search YouTube or paste a URL"))
        self.search_edit.setClearButtonEnabled(True)
        self.search_button = QPushButton(self.tr("Search"))
        self.search_button.setObjectName("SearchYoutube")
        self.list_button = QPushButton(self.tr("Show list"))
        self.list_button.setObjectName("ShowList")
        self.rights_label = QLabel(self.tr(
            "You are responsible for having the rights to what you download. Searches send only the text you "
            "write; no audio leaves your computer."))
        self.rights_label.setWordWrap(True)
        self.rights_label.setObjectName("Caption")
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("Caption")
        self.status_label.hide()
        self.results = ResultList()
        self.results.setObjectName("ImportResults")
        self.results.setIconSize(THUMBNAIL_SIZE)
        self.results.setMinimumHeight(180)
        self.results.hide()
        self._is_busy = False
        self.select_all_button = QPushButton(self.tr("Select all"))
        self.select_none_button = QPushButton(self.tr("Select none"))
        self.selected_label = QLabel()
        self.selected_label.setObjectName("Caption")
        self.selection_row = QWidget()
        self._update_buttons()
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
        self.search_edit.returnPressed.connect(self._search_on_enter)
        self.search_edit.textChanged.connect(self._update_buttons)
        self.list_button.clicked.connect(self.start_listing)
        self.select_all_button.clicked.connect(lambda: self._set_all_checked(True))
        self.select_none_button.clicked.connect(lambda: self._set_all_checked(False))
        self.results.itemChanged.connect(self._on_item_changed)

    def _search_on_enter(self) -> None:
        """Enter busca si se escribió un texto; con una URL no hace nada acá (el cuadro la usa tal cual)."""
        if not looks_like_url(self.search_edit.text()):
            self.start_search()

    def _update_buttons(self) -> None:
        """Buscar es para un texto y Mostrar la lista, para una URL; el que no aplica dice por qué."""
        text = self.search_edit.text().strip()
        is_url = looks_like_url(text)
        self.search_button.setEnabled(bool(text) and not is_url and not self._is_busy)
        self.list_button.setEnabled(is_url and not self._is_busy)
        self.search_button.setToolTip(self.tr("Searches YouTube for the text you wrote.") if not is_url
                                      else self.tr("What you wrote is a URL: it is used as it is, or press "
                                                   "\"Show list\" to choose songs from a playlist."))
        self.list_button.setToolTip(self.tr("Lists the songs of the playlist or album in the URL, to choose which "
                                            "to import.") if is_url
                                    else self.tr("Paste the URL of a playlist or album to list its songs."))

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
        self._is_busy = True
        self._update_buttons()
        self._show_status(message)

    def _end(self) -> None:
        self._is_busy = False
        self._update_buttons()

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
