"""The inline editor of a track's name, the same in the row of the Tracks panel and in the label of a multitrack lane.

It opens over the name with the current text selected. As the person types, a list under it suggests every instrument
of the catalog whose name, in the interface language, holds the text anywhere, regardless of case and accents
(`zapada.works.track_names.suggest_instruments`), each with its icon in its family's color. Choosing one (a click, or
the arrows and Enter) renames the track to that instrument; typing a catalog name whole does the same. Any other text is
a name of the person's own, which changes only the text. Enter confirms, Escape cancels (with the list open too), an
empty name gives the track back its own and leaving the field confirms what was typed. The list is a window of its own,
so the panel never clips it; it is as wide as its longest name, so no name is elided.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QModelIndex, QObject, QRect, QSize, Qt, Signal
from PySide6.QtGui import QFocusEvent, QKeyEvent, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QAbstractItemView, QCompleter, QLineEdit, QStyle, QWidget

from zapada.app.ui import theme
from zapada.app.ui.data_names import instrument_name
from zapada.app.ui.instrument_icons import instrument_icon
from zapada.works.track_names import TrackName, exact_instrument, folded, renameable_instruments, suggest_instruments

SUGGESTION_ICON_SIZE = 18
MAX_VISIBLE_SUGGESTIONS = 8
INSTRUMENT_ROLE = Qt.ItemDataRole.UserRole + 1
CONFIRM_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter)


class TrackNameEditor(QLineEdit):
    """Edits a track's name in place. It ends once: `name_chosen` with the new `TrackName`, or None when the field was
    left empty (the track's own name again), or `cancelled` when nothing changed or Escape was pressed."""

    name_chosen = Signal(object)
    cancelled = Signal()

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("TrackNameEditor")
        self._start_text = text
        self._is_done = False
        self._english = {instrument_id: name for instrument_id, name, _family in renameable_instruments()}
        self._families = {instrument_id: family for instrument_id, _name, family in renameable_instruments()}
        self._shown_names = [(instrument_id, instrument_name(instrument_id, name))
                             for instrument_id, name in self._english.items()]
        self.model = QStandardItemModel(self)
        self.completer = QCompleter(self.model, self)
        self.completer.setWidget(self)
        self.completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self.completer.setMaxVisibleItems(MAX_VISIBLE_SUGGESTIONS)
        self.completer.activated[QModelIndex].connect(self._choose_suggestion)
        popup = self.completer.popup()
        popup.setObjectName("TrackNameSuggestions")
        popup.setIconSize(QSize(SUGGESTION_ICON_SIZE, SUGGESTION_ICON_SIZE))
        popup.setTextElideMode(Qt.TextElideMode.ElideNone)
        popup.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        popup.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        # Installed after the completer's own filter, so it sees the keys first: Enter and Escape end the edit at once.
        popup.installEventFilter(self)
        self.textEdited.connect(self._refresh_suggestions)

    def start(self) -> None:
        """Shows the editor with the whole name selected and the keyboard in it."""
        self.show()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.selectAll()

    def suggestions(self) -> list[str]:
        """The ids of the instruments the list offers now, in its order."""
        return [self.model.item(row).data(INSTRUMENT_ROLE) for row in range(self.model.rowCount())]

    def is_suggesting(self) -> bool:
        return self.completer.popup().isVisible()

    def _refresh_suggestions(self, text: str) -> None:
        self.model.clear()
        for instrument_id in suggest_instruments(text, self._shown_names):
            family = self._families[instrument_id]
            item = QStandardItem(instrument_icon(instrument_id, family, theme.FAMILY_COLORS.get(family, theme.TEXT)),
                                 instrument_name(instrument_id, self._english[instrument_id]))
            item.setData(instrument_id, INSTRUMENT_ROLE)
            item.setEditable(False)
            self.model.appendRow(item)
        popup = self.completer.popup()
        if not self.model.rowCount():
            popup.hide()
            return
        popup.setCurrentIndex(QModelIndex())
        self.completer.complete(self._popup_rect())

    def _popup_rect(self) -> QRect:
        """Where the list goes: under the field, at least as wide as it and wide enough for its longest name."""
        popup = self.completer.popup()
        popup.ensurePolished()
        rows = self.model.rowCount()
        scroll_bar = (popup.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, popup)
                      if rows > MAX_VISIBLE_SUGGESTIONS else 0)
        margins = popup.contentsMargins()
        needed = (popup.sizeHintForColumn(0) + margins.left() + margins.right() + 2 * popup.frameWidth()
                  + scroll_bar + theme.SPACE_2)
        rect = self.rect()
        rect.setWidth(max(rect.width(), needed))
        return rect

    def _choose_suggestion(self, index: QModelIndex) -> None:
        instrument_id = index.data(INSTRUMENT_ROLE)
        if instrument_id:
            self._finish(TrackName(self._english[instrument_id], instrument_id))

    def confirm(self) -> None:
        """Enter: the highlighted suggestion, the catalog instrument the text names whole, a name of the person's own,
        or an empty field (the track's own name). The same text it started with changes nothing."""
        popup = self.completer.popup()
        if popup.isVisible() and popup.currentIndex().isValid():
            self._choose_suggestion(popup.currentIndex())
            return
        text = " ".join(self.text().split())
        if not text:
            self._finish(None)
            return
        instrument_id = exact_instrument(text, self._shown_names)
        if instrument_id is not None:
            self._finish(TrackName(self._english[instrument_id], instrument_id))
        elif folded(text) == folded(self._start_text):
            self.cancel()
        else:
            self._finish(TrackName(text))

    def cancel(self) -> None:
        if self._is_done:
            return
        self._is_done = True
        self.completer.popup().hide()
        self.cancelled.emit()

    def _finish(self, name: TrackName | None) -> None:
        if self._is_done:
            return
        self._is_done = True
        self.completer.popup().hide()
        self.name_chosen.emit(name)

    def event(self, event: QEvent) -> bool:
        """Enter and Escape belong to the editor while it is open, before any shortcut of the window (Escape also
        leaves the full screen there)."""
        if event.type() == QEvent.Type.ShortcutOverride and (event.key() in CONFIRM_KEYS
                                                              or event.key() == Qt.Key.Key_Escape):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in CONFIRM_KEYS:
            self.confirm()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.cancel()
            return
        if event.key() == Qt.Key.Key_Down and not self.is_suggesting() and self.model.rowCount():
            self.completer.complete(self._popup_rect())
            return
        super().keyPressEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Enter and Escape in the open list end the edit (the list alone would only close)."""
        if watched is self.completer.popup() and event.type() == QEvent.Type.KeyPress:
            if event.key() in CONFIRM_KEYS:
                self.confirm()
                return True
            if event.key() == Qt.Key.Key_Escape:
                self.cancel()
                return True
        return super().eventFilter(watched, event)

    def focusOutEvent(self, event: QFocusEvent) -> None:
        """Leaving the field confirms what was typed; the list opening takes the focus for a moment and does not."""
        super().focusOutEvent(event)
        if event.reason() != Qt.FocusReason.PopupFocusReason and not self.is_suggesting():
            self.confirm()
