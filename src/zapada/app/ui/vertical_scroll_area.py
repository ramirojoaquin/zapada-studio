"""A scroll area that scrolls only vertically and asks for the width of its content."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QSize, Qt
from PySide6.QtWidgets import QFrame, QScrollArea, QWidget


class VerticalScrollArea(QScrollArea):
    """Resizable content, no horizontal bar. Its minimum width is that of the content plus the vertical bar, so a short
    panel scrolls instead of cutting the content on the right when the bar appears; its minimum height is small."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def minimumSizeHint(self) -> QSize:
        content = self.widget()
        base = super().minimumSizeHint()
        if content is None:
            return base
        width = content.minimumSizeHint().width() + self.verticalScrollBar().sizeHint().width() + 2 * self.frameWidth()
        return QSize(max(base.width(), width), base.height())

    def sizeHint(self) -> QSize:
        """The width the content asks for now: QScrollArea keeps the size hint the content had when it was first
        measured, before its rows existed, and a panel with a long row opened narrower than its content."""
        content = self.widget()
        base = super().sizeHint()
        if content is None:
            return base
        width = content.sizeHint().width() + self.verticalScrollBar().sizeHint().width() + 2 * self.frameWidth()
        return QSize(max(base.width(), width), base.height())

    def setWidget(self, widget: QWidget) -> None:
        super().setWidget(widget)
        widget.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """The content changes its minimum width when rows come and go: the parents ask again for ours."""
        if watched is self.widget() and event.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()
        return super().eventFilter(watched, event)
