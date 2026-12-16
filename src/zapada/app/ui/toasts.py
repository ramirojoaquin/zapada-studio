"""Non-blocking notices (toasts) stacked at the bottom right of an area without controls (the one the window
provides: the stage when a work is open, so they do not cover the transport, the sidebar or the jobs panel); they
go away on their own with a fade, except those with a button, which wait for the person to act or close them.
They look like the rest of the app: the raised surface with its border and radius, the first button as the primary
button of the dialogs and the others as secondary ones, the close button as the icon buttons."""
from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import QEasingCurve, QEvent, QPropertyAnimation, QSize, Qt, QTimer
from PySide6.QtWidgets import QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from zapada.app.ui import theme
from zapada.app.ui.controls import IconButton
from zapada.app.ui.icons import solid_icon
from zapada.app.ui.live_text import Text, bind_text

TOAST_KINDS = {
    "info": ("ph.info", theme.ACCENT_TEXT),
    "success": ("ph.check-circle", theme.SUCCESS),
    "error": ("ph.warning-circle", theme.DANGER),
}
TOAST_WIDTH = 360
TOAST_SECONDS = {"info": 4.0, "success": 5.0, "error": 8.0}
MAX_TOASTS = 4


class Toast(QFrame):
    """A notice (a fixed text, or a function that builds it in the current language and rebuilds it when it changes);
    with `action_text` it adds a button (for example, to see the detail of a failed job) and `actions` adds one
    button per (text, function) pair. A notice with a button asks for something, so it stays until the person clicks
    it or closes it; one without buttons closes by itself after TOAST_SECONDS. A notice with the same kind and `actions`
    as one still shown takes its place (the Reprocess notice, offered again with a new count, is never doubled)."""

    def __init__(self, text: Text, kind: str, parent: QWidget, action_text: str = "",
                 on_action: Callable[[], None] | None = None,
                 actions: Sequence[tuple[str, Callable[[], None]]] = ()) -> None:
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedWidth(TOAST_WIDTH)
        icon_name, color = TOAST_KINDS.get(kind, TOAST_KINDS["info"])
        badge = QLabel()
        badge.setPixmap(solid_icon(icon_name, color).pixmap(QSize(20, 20)))
        badge.setAlignment(Qt.AlignmentFlag.AlignTop)
        message = QLabel()
        bind_text(message, text)
        message.setWordWrap(True)
        message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        close = IconButton("ph.x", size=24)
        close.clicked.connect(self.dismiss)
        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(theme.SPACE_2)
        body.addWidget(message)
        buttons = list(actions)
        if action_text and on_action is not None:
            buttons.insert(0, (action_text, on_action))
        self.action_buttons: list[QPushButton] = []
        # What makes two notices the same offer: their kind and the labels of their `actions` (a job's notice with its
        # single `action_text` button is about that job and never replaces another one).
        self.offer = (kind, tuple(label for label, _callback in actions)) if actions else None
        if buttons:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(theme.SPACE_2)
            for position, (label, callback) in enumerate(buttons):
                action = QPushButton(label)
                action.setProperty("size", "small")
                if position == 0:
                    action.setProperty("variant", "primary")
                action.setCursor(Qt.CursorShape.PointingHandCursor)
                action.clicked.connect(callback)
                action.clicked.connect(self.dismiss)
                row.addWidget(action)
                self.action_buttons.append(action)
            row.addStretch(1)
            body.addLayout(row)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_3, theme.SPACE_2, theme.SPACE_3)
        layout.setSpacing(theme.SPACE_3)
        layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(body, 1)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)
        self._fade = QPropertyAnimation(self._effect, b"opacity", self)
        self._fade.setDuration(theme.DURATION_BASE)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(int(TOAST_SECONDS.get(kind, 4.0) * 1000))
        self._timer.timeout.connect(self.dismiss)
        self._is_closing = False
        self._is_kept_open = bool(self.action_buttons)

    def appear(self) -> None:
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()
        if not self._is_kept_open:
            self._timer.start()

    def keep_open(self) -> None:
        """The notice does not close by itself (a process in progress): whoever created it closes it with `dismiss`."""
        self._timer.stop()
        self._is_kept_open = True

    def enterEvent(self, event) -> None:
        self._timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if not self._is_closing and not self._is_kept_open:
            self._timer.start()
        super().leaveEvent(event)

    def dismiss(self) -> None:
        if self._is_closing:
            return
        self._is_closing = True
        self._fade.stop()
        self._fade.setStartValue(self._effect.opacity())
        self._fade.setEndValue(0.0)
        self._fade.finished.connect(self.deleteLater)
        self._fade.start()


def toast_height(toast: Toast) -> int:
    """The height the notice needs at its fixed width: its word-wrapped text can take more lines than the size hint
    (computed without knowing the width) counts, and then the last line would be cut."""
    return max(toast.sizeHint().height(), toast.heightForWidth(TOAST_WIDTH))


class ToastHost(QWidget):
    """Transparent layer over the window that only takes the place of the notices, stacked at the bottom right of the
    area given by `window.toast_area()` (in window coordinates) or, if the window has none, of the whole window.
    The layer keeps no references to the window or to what follows (so the window is freed as soon as it closes)."""

    REPOSITION_EVENTS = (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.Show, QEvent.Type.Hide)

    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(theme.SPACE_2)
        self._column.addStretch(1)
        self.follow(window)

    def follow(self, widget: QWidget) -> None:
        """Relayouts the notices when `widget` resizes, moves, appears or hides (what moves the area)."""
        widget.installEventFilter(self)
        self.reposition()

    def show_message(self, text: Text, kind: str = "info", action_text: str = "",
                     on_action: Callable[[], None] | None = None,
                     actions: Sequence[tuple[str, Callable[[], None]]] = ()) -> Toast:
        toast = Toast(text, kind, self, action_text, on_action, actions)
        shown = [other for other in self.toasts() if other is not toast]
        for other in shown:
            if toast.offer is not None and other.offer == toast.offer:
                other.dismiss()
        shown = [other for other in shown if not other._is_closing]
        if len(shown) >= MAX_TOASTS:
            shown[0].dismiss()
        toast.destroyed.connect(self._reposition_later)
        self._column.addWidget(toast)
        self.reposition()
        self.show()
        self.raise_()
        toast.appear()
        return toast

    def toasts(self) -> list[Toast]:
        return [widget for widget in self.findChildren(Toast) if not widget._is_closing]

    def _reposition_later(self, _object=None) -> None:
        QTimer.singleShot(0, self, self.reposition)

    def reposition(self) -> None:
        window = self.parentWidget()
        area = window.toast_area() if hasattr(window, "toast_area") else window.rect()
        height = max(1, sum(toast_height(toast) + theme.SPACE_2 for toast in self.findChildren(Toast)))
        margin = theme.SPACE_4
        self.setGeometry(area.x() + area.width() - TOAST_WIDTH - margin, area.y() + area.height() - height - margin,
                         TOAST_WIDTH, height)
        self.raise_()

    def eventFilter(self, watched, event) -> bool:
        """Only events from the widgets being followed arrive (`follow` installs the filter)."""
        if event.type() in self.REPOSITION_EVENTS:
            self.reposition()
        return False
