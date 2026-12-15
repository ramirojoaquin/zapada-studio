"""Correcting a lyric line where it is drawn: a pencil button that shows when the pointer is over the karaoke and
a double click on a line open a small line editor over it (Enter keeps the text, Escape or leaving cancels).

The karaoke is a GPU canvas, which cannot hold an editor, so the editor is a child widget floating over the line. This
class only asks: `line_edited(line, text)` carries the line as it was drawn and the new text; whoever owns the lyrics
file saves it (`zapada.lyrics.editing`)."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QLineEdit, QToolButton, QWidget

from zapada.app.ui import icons
from zapada.app.ui.live_text import translate
from zapada.lyrics.timeline import LyricLine

PENCIL_SIZE = 34
PENCIL_ICON_SIZE = 20
PENCIL_GAP = 10
FOLLOW_INTERVAL_MILLISECONDS = 100
MIN_EDITABLE_OPACITY = 0.5
MIN_EDITOR_FRACTION = 0.6
EDITOR_MARGIN = 16


class LineEditOverlay(QObject):
    """The pencil and the floating line editor of a karaoke canvas."""

    line_edited = Signal(object, str)

    def __init__(self, canvas: QWidget) -> None:
        super().__init__(canvas)
        self.canvas = canvas
        self._line: LyricLine | None = None
        self.pencil = QToolButton(canvas)
        self.pencil.setObjectName("LyricLinePencil")
        self.pencil.setIcon(icons.icon("ph.pencil-simple"))
        self.pencil.setAutoRaise(True)
        self.pencil.setIconSize(QSize(PENCIL_ICON_SIZE, PENCIL_ICON_SIZE))
        self.pencil.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pencil.setFixedSize(PENCIL_SIZE, PENCIL_SIZE)
        self.pencil.setToolTip(translate("LineEditOverlay", "Correct this line (or double click it)"))
        self.pencil.hide()
        self.pencil.clicked.connect(self._edit_current_line)
        self.editor = QLineEdit(canvas)
        self.editor.setObjectName("LyricLineEditor")
        self.editor.hide()
        self.editor.returnPressed.connect(self._commit)
        self.editor.installEventFilter(self)
        self.follow_timer = QTimer(self)
        self.follow_timer.setInterval(FOLLOW_INTERVAL_MILLISECONDS)
        self.follow_timer.timeout.connect(self._place_pencil)
        canvas.setMouseTracking(True)
        canvas.installEventFilter(self)

    def is_editing(self) -> bool:
        return self.editor.isVisible()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.editor:
            return self._filter_editor_event(event)
        kind = event.type()
        if kind in (QEvent.Type.Enter, QEvent.Type.MouseMove):
            self._show_pencil()
        elif kind == QEvent.Type.Leave:
            QTimer.singleShot(0, self._hide_pencil_if_away)
        elif kind == QEvent.Type.MouseButtonDblClick and isinstance(event, QMouseEvent):
            line = self._line_at(event.position())
            if line is not None:
                self._open_editor(*line)
                return True
        return False

    def _filter_editor_event(self, event: QEvent) -> bool:
        if isinstance(event, QKeyEvent) and event.key() == Qt.Key.Key_Escape:
            if event.type() == QEvent.Type.KeyPress:
                self._close_editor()
            else:
                event.accept()
            return True
        if event.type() == QEvent.Type.FocusOut and self.editor.isVisible():
            QTimer.singleShot(0, self._close_editor)
        return False

    def _rects(self) -> list[tuple[LyricLine, QRectF, float]]:
        return self.canvas.visible_line_rects(self.canvas.devicePixelRatioF())

    def _line_at(self, position: QPointF) -> tuple[LyricLine, QRectF] | None:
        """The line drawn at `position` (full rows, so the whole band of the line is a target)."""
        for line, rect, opacity in self._rects():
            band = QRectF(0, rect.top(), self.canvas.width(), rect.height())
            if opacity >= MIN_EDITABLE_OPACITY and band.contains(position):
                return line, rect
        return None

    def _current_line(self) -> tuple[LyricLine, QRectF] | None:
        rects = self._rects()
        if not rects:
            return None
        middle = self.canvas.height() / 2
        line, rect, _opacity = min(rects, key=lambda entry: abs(entry[1].center().y() - middle))
        return line, rect

    def _show_pencil(self) -> None:
        if self.is_editing() or not self._rects():
            return
        self.pencil.show()
        self._place_pencil()
        self.follow_timer.start()

    def _place_pencil(self) -> None:
        current = self._current_line()
        if current is None:
            self.pencil.hide()
            return
        _line, rect = current
        x = min(rect.right() + PENCIL_GAP, self.canvas.width() - PENCIL_SIZE - 4)
        self.pencil.move(round(max(x, 4)), round(rect.center().y() - PENCIL_SIZE / 2))
        self.pencil.raise_()

    def _hide_pencil_if_away(self) -> None:
        if not self.canvas.underMouse() and not self.pencil.underMouse():
            self.pencil.hide()
            self.follow_timer.stop()

    def _edit_current_line(self) -> None:
        current = self._current_line()
        if current is not None:
            self._open_editor(*current)

    def _open_editor(self, line: LyricLine, rect: QRectF) -> None:
        self._line = line
        self.pencil.hide()
        self.follow_timer.stop()
        wanted = max(rect.width() + 2 * EDITOR_MARGIN, self.canvas.width() * MIN_EDITOR_FRACTION)
        width = min(wanted, self.canvas.width() - 8)
        left = min(max(rect.center().x() - width / 2, 4), self.canvas.width() - width - 4)
        height = max(self.editor.sizeHint().height(), round(rect.height()))
        self.editor.setGeometry(round(left), round(rect.center().y() - height / 2), round(width), height)
        self.editor.setText(line.text)
        self.editor.setStyleSheet(f"font-size: {max(14, round(rect.height() / 1.6))}px;")
        self.editor.show()
        self.editor.raise_()
        self.editor.setFocus()
        self.editor.selectAll()

    def _close_editor(self) -> None:
        self._line = None
        self.editor.hide()

    def _commit(self) -> None:
        line, text = self._line, self.editor.text()
        self._close_editor()
        if line is not None and text.split() and text != line.text:
            self.line_edited.emit(line, text)
