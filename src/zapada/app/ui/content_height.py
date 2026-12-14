"""A window as tall as its content at its current width.

Qt sizes a window from the minimum sizes of its layout, which ignore that a label with word wrap needs more lines when
it is narrower: a text that grows after the window opens (a download detail, an error, a translation longer than the
English one, a larger scale on Windows) gets fewer lines than it needs and is cut at the bottom. `ContentHeight` asks
the layout how tall it is at the window's width (`totalHeightForWidth`) each time the content or the size changes and
gives the window that height, so it grows with the text and shrinks back when the text is shorter. It is meant for
windows sized by their content (labels, buttons, fields), not for those with a list or a text area that takes the
extra room.

The minimum height stays the one the layout sets: a minimum set by hand would stop the layout from growing the window
at once when a child is shown, before the next event loop pass."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QWidget


class ContentHeight(QObject):
    """Installed on `window`, its parent, which keeps it alive.

    It holds no Python state: the window is its Qt parent, so an event that arrives while the window is being torn
    down never reads an attribute that Python already released. Fitting needs no guard against itself: the resize it
    makes sends one more event, which finds the height already right."""

    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        window.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.Resize) and watched is self.parent()
                and isinstance(watched, QWidget)):
            fit_content_height(watched)
        return False


def content_height(window: QWidget) -> int:
    """The height that shows every line of the content of `window` at its current width."""
    layout = window.layout()
    minimum = layout.totalMinimumSize().height()
    if not layout.hasHeightForWidth():
        return minimum
    return max(minimum, layout.totalHeightForWidth(window.width()))


def fit_content_height(window: QWidget) -> None:
    layout = window.layout()
    if layout is None:
        return
    layout.activate()
    height = content_height(window)
    if window.height() != height:
        window.resize(window.width(), height)
