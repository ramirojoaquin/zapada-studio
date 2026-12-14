"""A stacked widget that asks for the size of the page it shows, not of the largest page it holds."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QSize
from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget

from zapada.app.ui.compact_bar import CompactBar

MAX_NESTING = 24


def settle_ancestors(page: QWidget) -> None:
    """Delivers now the layout requests of `page`: a compact bar that changed its minimum only posts one to its parent,
    and each level above (boxes, splitters) posts the next one, so the page would keep the minimum of the bars' full
    width, and the window would grow to it, until the event loop had run once per level."""
    previous = page.minimumSizeHint()
    unchanged_passes = 0
    for _level in range(MAX_NESTING):
        for widget in page.findChildren(QWidget):
            widget.updateGeometry()
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        current = page.minimumSizeHint()
        unchanged_passes = unchanged_passes + 1 if current == previous else 0
        if unchanged_passes == 2:
            return
        previous = current


class CurrentPageStack(QStackedWidget):
    """QStackedWidget takes the largest minimum of all its pages, so the library inherited the width of the work view
    (and its hidden viewers) and kept the window wider than a small screen. Here the minimum is the current page's, and
    it is asked again when the page changes."""

    def __init__(self) -> None:
        super().__init__()
        self.currentChanged.connect(lambda _index: self.updateGeometry())

    def minimumSizeHint(self) -> QSize:
        page = self.currentWidget()
        return page.minimumSizeHint() if page is not None else QSize(0, 0)

    def sizeHint(self) -> QSize:
        page = self.currentWidget()
        return page.sizeHint() if page is not None else QSize(0, 0)

    def setCurrentIndex(self, index: int) -> None:
        """Compacts the bars of the page that comes in before it shows: their minimum is that of their most compact
        level only once they have measured it, and the window would grow to the full width of the bars meanwhile and
        never shrink back."""
        incoming = self.widget(index)
        if incoming is not None and incoming is not self.currentWidget():
            for bar in incoming.findChildren(CompactBar):
                bar.refresh_compact_minimum()
            settle_ancestors(incoming)
        super().setCurrentIndex(index)

    def setCurrentWidget(self, widget: QWidget) -> None:
        self.setCurrentIndex(self.indexOf(widget))
