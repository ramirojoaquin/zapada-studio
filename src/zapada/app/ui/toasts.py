"""Avisos no bloqueantes (toasts) apilados abajo a la derecha de un área sin controles (la que da la ventana: el
escenario con una obra abierta, así no tapan el transporte, la barra lateral ni el panel de trabajos); se van solos con
un fundido."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEasingCurve, QEvent, QPropertyAnimation, QSize, Qt, QTimer
from PySide6.QtWidgets import QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from zapada.app.ui import theme
from zapada.app.ui.controls import IconButton
from zapada.app.ui.icons import solid_icon
from zapada.app.ui.live_text import Text, bind_text

TOAST_KINDS = {
    "info": ("ph.info", theme.TEXT_MUTED),
    "success": ("ph.check-circle", theme.SUCCESS),
    "error": ("ph.warning-circle", theme.DANGER),
}
TOAST_WIDTH = 360
TOAST_SECONDS = {"info": 4.0, "success": 5.0, "error": 8.0}
MAX_TOASTS = 4


class Toast(QFrame):
    """Un aviso (un texto fijo, o una función que lo arma en el idioma vigente y lo rehace al cambiarlo); con
    `action_text` suma un botón (por ejemplo, ver el detalle de un trabajo que falló)."""

    def __init__(self, text: Text, kind: str, parent: QWidget, action_text: str = "",
                 on_action: Callable[[], None] | None = None) -> None:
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
        if action_text and on_action is not None:
            action = QPushButton(action_text)
            action.setProperty("size", "small")
            action.setProperty("variant", "ghost")
            action.setCursor(Qt.CursorShape.PointingHandCursor)
            action.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            action.clicked.connect(on_action)
            action.clicked.connect(self.dismiss)
            body.addWidget(action, 0, Qt.AlignmentFlag.AlignLeft)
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
        self._is_kept_open = False

    def appear(self) -> None:
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()
        self._timer.start()

    def keep_open(self) -> None:
        """El aviso no se cierra solo (un proceso en curso): lo cierra quien lo creó con `dismiss`."""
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


class ToastHost(QWidget):
    """Capa transparente sobre la ventana que solo ocupa el lugar de los avisos, apilados abajo a la derecha del área
    que da `window.toast_area()` (en coordenadas de la ventana) o, si la ventana no la tiene, de toda la ventana. La
    capa no guarda referencias a la ventana ni a lo que sigue (así la ventana se libera apenas se cierra)."""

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
        """Reacomoda los avisos cuando `widget` cambia de tamaño, se mueve, aparece o se oculta (lo que mueve el
        área)."""
        widget.installEventFilter(self)
        self.reposition()

    def show_message(self, text: Text, kind: str = "info", action_text: str = "",
                     on_action: Callable[[], None] | None = None) -> Toast:
        toasts = self.toasts()
        if len(toasts) >= MAX_TOASTS:
            toasts[0].dismiss()
        toast = Toast(text, kind, self, action_text, on_action)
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
        height = max(1, sum(toast.sizeHint().height() + theme.SPACE_2 for toast in self.findChildren(Toast)))
        margin = theme.SPACE_4
        self.setGeometry(area.x() + area.width() - TOAST_WIDTH - margin, area.y() + area.height() - height - margin,
                         TOAST_WIDTH, height)
        self.raise_()

    def eventFilter(self, watched, event) -> bool:
        """Solo llegan eventos de los widgets que se siguen (`follow` instala el filtro)."""
        if event.type() in self.REPOSITION_EVENTS:
            self.reposition()
        return False
