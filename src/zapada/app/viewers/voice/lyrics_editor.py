"""Editor de la letra (COMP-17): la lista de versos, el texto del verso elegido, una tira de tiempo donde se arrastra el
verso entero, sus bordes o cada palabra, unir y partir versos, alinear de nuevo un verso con la voz y deshacer.

Cada cambio se guarda al instante en `lyrics.json` (`is_edited`), así que cerrar el editor no pierde nada. La lógica
vive en `zapada.lyrics.editing`; acá solo hay interfaz. Alinear un verso con la voz lo hace el motor: el editor pide
`realign_requested(índice)` y, cuando el trabajo termina, la vista de obra llama a `reload_from_disk`."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QMouseEvent, QPainter, QPaintEvent, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from zapada.app.tasks.error_messages import exception_text
from zapada.app.ui import theme
from zapada.app.ui.live_text import translate
from zapada.errors import CodedError
from zapada.lyrics.document import read_lyrics_document, write_lyrics_document
from zapada.lyrics.editing import LyricsEditSession, has_pending_realign, verse_text

logger = logging.getLogger(__name__)

EDGE_GRAB_PIXELS = 7
MIN_VISIBLE_SECONDS = 4.0
VERSE_ROW = QRectF(0, 10, 0, 28)
WORD_ROW = QRectF(0, 50, 0, 28)
TIMELINE_HEIGHT = 92


@dataclass(frozen=True)
class TimelineWord:
    text: str
    start: float
    end: float


@dataclass
class Drag:
    """Un arrastre en curso: qué se agarró, desde qué x y los tiempos originales."""

    kind: str  # "verse", "start", "end" o "word"
    word_index: int
    origin_x: float
    start: float
    end: float
    delta: float = 0.0


def format_time(seconds: float) -> str:
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


class VerseTimeline(QWidget):
    """Tira de tiempo del verso elegido, con aire alrededor: arriba el verso, abajo sus palabras. Emite el resultado
    del arrastre al soltar (un solo cambio por arrastre, así deshacer lo vuelve de un paso)."""

    verse_moved = Signal(float)
    verse_resized = Signal(float, float)
    word_moved = Signal(int, float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("LyricsTimeline")
        self.setMinimumHeight(TIMELINE_HEIGHT)
        self.setFixedHeight(TIMELINE_HEIGHT)
        self.verse_start = 0.0
        self.verse_end = 0.0
        self.words: list[TimelineWord] = []
        self.view_start = 0.0
        self.view_end = MIN_VISIBLE_SECONDS
        self._drag: Drag | None = None
        self.setMouseTracking(True)

    def set_verse(self, start: float, end: float, words: list[TimelineWord]) -> None:
        """Muestra el verso con el aire que necesita para arrastrarlo (medio verso a cada lado, al menos 4 s)."""
        self.verse_start, self.verse_end, self.words = start, end, words
        length = max(end - start, 0.1)
        visible = max(length * 2, MIN_VISIBLE_SECONDS)
        margin = (visible - length) / 2
        self.view_start = max(start - margin, 0.0)
        self.view_end = self.view_start + visible
        self._drag = None
        self.update()

    def time_to_x(self, seconds: float) -> float:
        return (seconds - self.view_start) / (self.view_end - self.view_start) * self.width()

    def x_to_seconds_delta(self, pixels: float) -> float:
        return pixels / max(self.width(), 1) * (self.view_end - self.view_start)

    def _shown_span(self) -> tuple[float, float]:
        drag = self._drag
        if drag is None:
            return self.verse_start, self.verse_end
        if drag.kind == "verse":
            return drag.start + drag.delta, drag.end + drag.delta
        if drag.kind == "start":
            return min(drag.start + drag.delta, drag.end - 0.2), drag.end
        if drag.kind == "end":
            return drag.start, max(drag.end + drag.delta, drag.start + 0.2)
        return self.verse_start, self.verse_end

    def verse_rect(self) -> QRectF:
        start, end = self._shown_span()
        left, right = self.time_to_x(start), self.time_to_x(end)
        return QRectF(left, VERSE_ROW.top(), max(right - left, 2.0), VERSE_ROW.height())

    def word_rect(self, index: int) -> QRectF:
        word = self.words[index]
        start, end = word.start, word.end
        drag = self._drag
        if (drag is not None and drag.kind == "word" and drag.word_index == index) or (drag is not None and drag.kind == "verse"):
            start, end = start + drag.delta, end + drag.delta
        left, right = self.time_to_x(start), self.time_to_x(end)
        return QRectF(left, WORD_ROW.top(), max(right - left, 2.0), WORD_ROW.height())

    def hit_test(self, position: QPointF) -> tuple[str, int] | None:
        for index in range(len(self.words)):
            if self.word_rect(index).contains(position):
                return "word", index
        rect = self.verse_rect()
        if not rect.adjusted(-EDGE_GRAB_PIXELS, 0, EDGE_GRAB_PIXELS, 0).contains(position):
            return None
        if abs(position.x() - rect.left()) <= EDGE_GRAB_PIXELS:
            return "start", -1
        if abs(position.x() - rect.right()) <= EDGE_GRAB_PIXELS:
            return "end", -1
        return "verse", -1

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        hit = self.hit_test(event.position())
        if hit is None:
            return
        kind, index = hit
        if kind == "word":
            word = self.words[index]
            self._drag = Drag(kind, index, event.position().x(), word.start, word.end)
        else:
            self._drag = Drag(kind, -1, event.position().x(), self.verse_start, self.verse_end)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        drag = self._drag
        if drag is None:
            hit = self.hit_test(event.position())
            self.setCursor(Qt.CursorShape.SizeHorCursor if hit and hit[0] in ("start", "end") else
                           Qt.CursorShape.OpenHandCursor if hit else Qt.CursorShape.ArrowCursor)
            return
        drag.delta = self.x_to_seconds_delta(event.position().x() - drag.origin_x)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        drag, self._drag = self._drag, None
        if drag is None or event.button() != Qt.MouseButton.LeftButton:
            return
        delta = self.x_to_seconds_delta(event.position().x() - drag.origin_x)
        if drag.kind == "verse":
            self.verse_moved.emit(max(drag.start + delta, 0.0))
        elif drag.kind == "start":
            self.verse_resized.emit(max(min(drag.start + delta, drag.end - 0.2), 0.0), drag.end)
        elif drag.kind == "end":
            self.verse_resized.emit(drag.start, max(drag.end + delta, drag.start + 0.2))
        else:
            self.word_moved.emit(drag.word_index, max(drag.start + delta, 0.0))
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(theme.SURFACE))
        painter.setPen(QColor(theme.TEXT_MUTED))
        first, last = int(self.view_start) + 1, int(self.view_end)
        for second in range(first, last + 1):
            x = self.time_to_x(second)
            painter.drawLine(QPointF(x, 0), QPointF(x, 5))
            painter.drawText(QPointF(x + 2, self.height() - 3), format_time(second))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.ACCENT))
        painter.drawRoundedRect(self.verse_rect(), 4, 4)
        painter.setBrush(QColor(theme.SURFACE_RAISED))
        painter.setPen(QColor(theme.TEXT))
        for index, word in enumerate(self.words):
            rect = self.word_rect(index)
            painter.drawRoundedRect(rect, 3, 3)
            painter.drawText(rect.adjusted(3, 0, -3, 0), Qt.AlignmentFlag.AlignVCenter, word.text)


class LyricsEditorDialog(QDialog):
    """El editor de la letra de una obra. `changed` avisa cada vez que se guardó una corrección."""

    changed = Signal()
    realign_requested = Signal(int)

    def __init__(self, lyrics_file: Path, work_title: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("LyricsEditor")
        self.setWindowTitle(translate("LyricsEditor", "Edit lyrics"))
        self.setMinimumSize(720, 520)
        self.lyrics_file = lyrics_file
        document = read_lyrics_document(lyrics_file)
        if document is None:
            raise CodedError("lyrics-unreadable", path=str(lyrics_file))
        self.session = LyricsEditSession(document)
        self._is_refreshing = False
        self.verse_list = QListWidget()
        self.verse_list.setObjectName("LyricsEditorVerses")
        self.text_edit = QLineEdit()
        self.text_edit.setObjectName("LyricsEditorText")
        self.timeline = VerseTimeline()
        self.status = QLabel()
        self.status.setObjectName("Caption")
        self.status.setWordWrap(True)
        self.undo_button = self._button("LyricsEditorUndo", translate("LyricsEditor", "Undo"))
        self.merge_button = self._button("LyricsEditorMerge", translate("LyricsEditor", "Merge with next"))
        self.split_button = self._button("LyricsEditorSplit", translate("LyricsEditor", "Split at cursor"))
        self.realign_button = self._button("LyricsEditorRealign", translate("LyricsEditor", "Realign verse"))
        self.close_button = self._button("LyricsEditorClose", translate("LyricsEditor", "Close"))
        self.heading = QLabel(translate("LyricsEditor", "Lyrics of {work}").format(work=work_title)
                              if work_title else translate("LyricsEditor", "Edit lyrics"))
        self.heading.setObjectName("Title")
        self.undo_button.setToolTip(translate("LyricsEditor", "Undoes the last correction ({shortcut})").format(
            shortcut=QKeySequence(QKeySequence.StandardKey.Undo).toString(QKeySequence.SequenceFormat.NativeText)))
        self.merge_button.setToolTip(translate("LyricsEditor", "Joins this verse and the next one into one"))
        self.split_button.setToolTip(translate("LyricsEditor", "Splits the verse before the word where the text "
                                                              "cursor is"))
        self.realign_button.setToolTip(translate("LyricsEditor", "Times this verse again against the voice, "
                                                                "around where it is now (uses the GPU)"))
        row = QHBoxLayout()
        for button in (self.undo_button, self.merge_button, self.split_button, self.realign_button):
            row.addWidget(button)
        row.addStretch(1)
        row.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.heading)
        layout.addWidget(self.verse_list, 1)
        layout.addWidget(self.text_edit)
        layout.addWidget(self.timeline)
        layout.addWidget(self.status)
        layout.addLayout(row)
        self.verse_list.currentRowChanged.connect(self._on_row_changed)
        self.text_edit.editingFinished.connect(self._commit_text)
        self.timeline.verse_moved.connect(lambda start: self._apply(self.session.move_verse, self._row(), start))
        self.timeline.verse_resized.connect(
            lambda start, end: self._apply(self.session.resize_verse, self._row(), start, end))
        self.timeline.word_moved.connect(
            lambda index, start: self._apply(self.session.move_word, self._row(), index, start))
        self.undo_button.clicked.connect(self.undo)
        self.merge_button.clicked.connect(lambda: self._apply(self.session.merge_with_next, self._row()))
        self.split_button.clicked.connect(self._split)
        self.realign_button.clicked.connect(self._request_realign)
        self.close_button.clicked.connect(self.accept)
        QShortcut(QKeySequence.StandardKey.Undo, self, self.undo)
        self._fill_list(0)

    @staticmethod
    def _button(name: str, text: str) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(name)
        button.setAutoDefault(False)
        return button

    def _row(self) -> int:
        return self.verse_list.currentRow()

    def _fill_list(self, select: int) -> None:
        """Rearma la lista con el estado de la sesión y deja elegido el verso `select`."""
        self._is_refreshing = True
        self.verse_list.clear()
        for index, verse in enumerate(self.session.verses):
            start, _end = self.session.verse_span(index)
            mark = "  *" if verse.get("needs_realign") else ""
            self.verse_list.addItem(QListWidgetItem(f"{format_time(start)}   {verse_text(verse)}{mark}"))
        self._is_refreshing = False
        if self.session.verses:
            self.verse_list.setCurrentRow(max(0, min(select, len(self.session.verses) - 1)))
        self._show_verse()

    def _on_row_changed(self, _row: int) -> None:
        if not self._is_refreshing:
            self._show_verse()

    def _show_verse(self) -> None:
        row = self._row()
        has_verse = 0 <= row < len(self.session.verses)
        self.text_edit.setEnabled(has_verse)
        self.merge_button.setEnabled(has_verse and row + 1 < len(self.session.verses))
        self.split_button.setEnabled(has_verse)
        self.realign_button.setEnabled(has_verse)
        self.undo_button.setEnabled(self.session.can_undo)
        if not has_verse:
            self.text_edit.clear()
            self.timeline.set_verse(0.0, 0.0, [])
            self.status.setText(translate("LyricsEditor", "There are no verses left."))
            return
        verse = self.session.verses[row]
        self.text_edit.setText(verse_text(verse))
        start, end = self.session.verse_span(row)
        words = [TimelineWord(str(word["text"]), word["start"], word["end"]) for word in verse["words"]
                 if word.get("start") is not None and word.get("end") is not None]
        self.timeline.set_verse(start, end, words)
        pending = has_pending_realign(self.session.document)
        self.status.setText(translate("LyricsEditor", "Drag the verse or its edges, or a word, on the strip. The "
                                                      "marked verses (*) changed their text: realign them with "
                                                      "the voice.") if pending else
                            translate("LyricsEditor", "Drag the verse or its edges, or a word, on the strip."))

    def _apply(self, operation, *arguments) -> bool:
        """Una corrección de la sesión: si cambió algo, se guarda, la lista se rearma y se avisa."""
        row = self._row()
        if row < 0 or not operation(*arguments):
            return False
        self._save()
        self._fill_list(row)
        return True

    def _save(self) -> None:
        try:
            write_lyrics_document(self.lyrics_file, self.session.document)
        except OSError as error:
            logger.error("No se pudo guardar la letra %s: %s", self.lyrics_file, error)
            self.status.setText(translate("LyricsEditor", "Could not save the lyrics: {error}").format(
                error=exception_text(error)))
            return
        self.changed.emit()

    def _commit_text(self) -> None:
        row = self._row()
        if 0 <= row < len(self.session.verses) and self.text_edit.text() != verse_text(self.session.verses[row]):
            self._apply(self.session.set_verse_text, row, self.text_edit.text())

    def _split(self) -> None:
        before_cursor = self.text_edit.text()[:self.text_edit.cursorPosition()]
        self._apply(self.session.split_verse, self._row(), len(before_cursor.split()))

    def _request_realign(self) -> None:
        row = self._row()
        if row >= 0:
            self._commit_text()
            self.realign_requested.emit(row)

    def undo(self) -> None:
        row = self._row()
        if self.session.undo():
            self._save()
            self._fill_list(row)

    def reload_from_disk(self) -> None:
        """Toma la letra que dejó el motor al alinear de nuevo un verso, con lo anterior para deshacer."""
        document = read_lyrics_document(self.lyrics_file)
        if document is None:
            return
        row = self._row()
        self.session.replace_document(document)
        self._fill_list(row)
