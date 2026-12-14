"""The staff offscreen (input of the video export): the Notes view (the annotated chord over the fixed staff) drawn
frame by frame, given a time and without a window.

It is a `NotesView` of its own, never shown on screen (`WA_DontShowOnScreen`), with the same notes, pedal, key and
transposition as the viewer; each frame takes it to the asked time and paints it with `QWidget.render` on the frame's
`QPainter`. It does not touch the window viewer or its clock. Pages and Strip (the whole Verovio score) have no
offscreen version yet.
"""
from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRectF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget

from zapada.app.ui import theme
from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.score.notes_view import NotesView
from zapada.score.harmony import Key


class OffscreenStaff:
    """`ViewerFrame` of the fixed staff."""

    def __init__(self) -> None:
        self.view = NotesView()
        self.view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.view.show()

    def set_source(self, index: HandNoteIndex | None, is_transcribed: bool,
                   pedal: Sequence[dict] | None = None) -> None:
        self.view.set_source(index, is_transcribed, pedal)

    def set_key(self, key: Key | None) -> None:
        self.view.set_key(key)

    def set_transpose(self, semitones: int) -> None:
        self.view.set_transpose(semitones)

    def paint_frame(self, painter: QPainter, rect: QRectF, seconds: float) -> None:
        width, height = max(1, round(rect.width())), max(1, round(rect.height()))
        if self.view.size().width() != width or self.view.size().height() != height:
            self.view.resize(width, height)
        self.view.update_time(seconds)
        # A chord that appears or leaves shows or hides labels, and their layouts are redone with events the window
        # would handle before painting: they are handled here at once, so the frame does not depend on the previous one.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        painter.save()
        painter.setClipRect(rect)
        painter.fillRect(rect, theme.BACKGROUND)
        self.view.render(painter, QPoint(round(rect.left()), round(rect.top())),
                         renderFlags=QWidget.RenderFlag.DrawChildren)
        painter.restore()
