"""Search box and result list of the new work dialog.

A single field: what is typed is a URL (used as is) or a text (searched on YouTube with yt-dlp, `ytsearch`, without an
account or key). The results show with thumbnail, title, channel and length and the one to import is chosen with a
click on its row. Only the searched text travels; the user answers for the rights of what they download, and the
notice shows next to the search box.
"""
from __future__ import annotations

import logging
import re

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from zapada.app.ui import theme
from zapada.app.ui.display_format import format_clock
from zapada.app.ui.workers import KeyedTasks, LatestTask
from zapada.works import media_listing
from zapada.works.media_listing import ListedEntry

logger = logging.getLogger(__name__)

THUMBNAIL_SIZE = QSize(96, 54)
ENTRY_ROLE = Qt.ItemDataRole.UserRole
URL_PATTERN = re.compile(r"^(?:[a-z][a-z0-9+.-]*://|www\.)", re.IGNORECASE)


def looks_like_url(text: str) -> bool:
    """Whether what was typed is an address and not a text to search."""
    return bool(URL_PATTERN.match(text.strip()))


class ImportSearchPanel(QWidget):
    """`selection_changed` is emitted when a result is chosen, or when the results change. The functions that touch
    the network are looked up in `media_listing` on each use, so the tests put their own without network."""

    selection_changed = Signal()

    def __init__(self, search_edit: QLineEdit | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.search_edit = search_edit if search_edit is not None else QLineEdit()
        self.search_edit.setPlaceholderText(self.tr("Search YouTube or paste a URL"))
        self.search_edit.setClearButtonEnabled(True)
        self.search_button = QPushButton(self.tr("Search"))
        self.search_button.setObjectName("SearchYoutube")
        self.rights_label = QLabel(self.tr(
            "You are responsible for having the rights to what you download. Searches send only the text you "
            "write; no audio leaves your computer."))
        self.rights_label.setWordWrap(True)
        self.rights_label.setObjectName("Caption")
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("Caption")
        self.status_label.hide()
        self.results = QListWidget()
        self.results.setObjectName("ImportResults")
        self.results.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.results.setIconSize(THUMBNAIL_SIZE)
        self.results.setMinimumHeight(180)
        self.results.hide()
        self._is_busy = False
        self._update_buttons()
        search_row = QHBoxLayout()
        search_row.addWidget(self.search_edit, 1)
        search_row.addWidget(self.search_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addLayout(search_row)
        layout.addWidget(self.rights_label)
        layout.addWidget(self.status_label)
        layout.addWidget(self.results)
        self._search_task = LatestTask("youtube-search", self)
        self._search_task.finished.connect(self._show_entries)
        self._search_task.failed.connect(self._show_failure)
        self._thumbnails = KeyedTasks("import-thumbnails", self)
        self._thumbnails.finished.connect(self._set_thumbnail)
        self._thumbnails.failed.connect(self._log_thumbnail_failure)
        self.search_button.clicked.connect(self.start_search)
        self.search_edit.returnPressed.connect(self._search_on_enter)
        self.search_edit.textChanged.connect(self._update_buttons)
        self.results.itemSelectionChanged.connect(self.selection_changed)

    def _search_on_enter(self) -> None:
        """Enter searches if a text was typed; with a URL it does nothing here (the dialog uses it as is)."""
        if not looks_like_url(self.search_edit.text()):
            self.start_search()

    def _update_buttons(self) -> None:
        """Search is for a text; with a URL it says why it does not apply."""
        text = self.search_edit.text().strip()
        is_url = looks_like_url(text)
        self.search_button.setEnabled(bool(text) and not is_url and not self._is_busy)
        self.search_button.setToolTip(self.tr("Searches YouTube for the text you wrote.") if not is_url
                                      else self.tr("What you wrote is a URL: it is used as it is."))

    def start_search(self) -> None:
        query = self.search_edit.text().strip()
        if not query:
            return
        self._begin(self.tr("Searching..."))
        self._search_task.start(media_listing.search_videos, query)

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
        logger.warning("The search failed: %s", message)
        self._end()
        self._show_status(self.tr("Could not get the results: {error}").format(error=message))

    def _show_entries(self, result: object) -> None:
        self._end()
        entries: tuple[ListedEntry, ...] = tuple(result)
        self.results.blockSignals(True)
        self.results.clear()
        for index, entry in enumerate(entries):
            self.results.addItem(self._make_item(entry))
            if entry.thumbnail_url:
                self._thumbnails.submit(index, media_listing.download_thumbnail_bytes, entry.thumbnail_url)
        self.results.blockSignals(False)
        self.results.setVisible(bool(entries))
        self._show_status("" if entries else self.tr("No results."))
        self.selection_changed.emit()

    @staticmethod
    def _make_item(entry: ListedEntry) -> QListWidgetItem:
        details = " · ".join(part for part in (entry.channel, format_clock(entry.duration) if entry.duration else "")
                             if part)
        item = QListWidgetItem(f"{entry.title}\n{details}" if details else entry.title)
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
        logger.warning("No thumbnail for result %s: %s", index, message)

    def chosen_entry(self) -> ListedEntry | None:
        """The result the person chose to import, if any."""
        items = self.results.selectedItems()
        return items[0].data(ENTRY_ROLE) if items else None
