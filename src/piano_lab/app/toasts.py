"""Avisos no bloqueantes (toasts) apilados abajo a la derecha; se van solos con un fundido."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QPropertyAnimation, QSize, Qt, QTimer
from PySide6.QtWidgets import QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from piano_lab.app import theme
from piano_lab.app.controls import IconButton
from piano_lab.app.icons import solid_icon

TOAST_KINDS = {
    "info": ("ph.info", theme.TEXT_MUTED),
    "success": ("ph.check-circle", theme.SUCCESS),
    "error": ("ph.warning-circle", theme.DANGER),
}
TOAST_WIDTH = 360
TOAST_SECONDS = {"info": 4.0, "success": 5.0, "error": 8.0}
MAX_TOASTS = 4


class Toast(QFrame):
    def __init__(self, text: str, kind: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedWidth(TOAST_WIDTH)
        icon_name, color = TOAST_KINDS.get(kind, TOAST_KINDS["info"])
        badge = QLabel()
        badge.setPixmap(solid_icon(icon_name, color).pixmap(QSize(20, 20)))
        badge.setAlignment(Qt.AlignmentFlag.AlignTop)
        message = QLabel(text)
        message.setWordWrap(True)
        message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        close = IconButton("ph.x", size=24)
        close.clicked.connect(self.dismiss)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_3, theme.SPACE_2, theme.SPACE_3)
        layout.setSpacing(theme.SPACE_3)
        layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(message, 1)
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

    def appear(self) -> None:
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()
        self._timer.start()

    def enterEvent(self, event) -> None:
        self._timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if not self._is_closing:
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


class ToastHost(QWidget):
    """Capa transparente sobre la ventana que solo ocupa el lugar de los avisos."""

    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(theme.SPACE_2)
        self._column.addStretch(1)
        window.installEventFilter(self)
        self.bottom_offset = 0
        self._reposition()

    def show_message(self, text: str, kind: str = "info") -> Toast:
        toasts = self.toasts()
        if len(toasts) >= MAX_TOASTS:
            toasts[0].dismiss()
        toast = Toast(text, kind, self)
        toast.destroyed.connect(lambda _object=None: QTimer.singleShot(0, self._reposition))
        self._column.addWidget(toast)
        self._reposition()
        self.show()
        self.raise_()
        toast.appear()
        return toast

    def toasts(self) -> list[Toast]:
        return [widget for widget in self.findChildren(Toast) if not widget._is_closing]

    def set_bottom_offset(self, offset: int) -> None:
        self.bottom_offset = offset
        self._reposition()

    def _reposition(self) -> None:
        window = self.parentWidget()
        height = max(1, sum(toast.sizeHint().height() + theme.SPACE_2 for toast in self.findChildren(Toast)))
        margin = theme.SPACE_4
        self.setGeometry(window.width() - TOAST_WIDTH - margin, window.height() - height - margin - self.bottom_offset,
                         TOAST_WIDTH, height)
        self.raise_()

    def eventFilter(self, watched, event) -> bool:
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self._reposition()
        return False
