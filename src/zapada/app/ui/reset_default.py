"""Clic derecho sobre un control con valor: lo devuelve a su valor por omisión por el mismo camino que un cambio
del usuario (señales, guardado y actualización de la reproducción o de la vista)."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QWidget

from zapada.app.ui.live_text import Text, on_language_change


def reset_hint(default_text: str = "") -> str:
    """Línea que se agrega al tooltip; con el valor por omisión si se conoce."""
    if default_text:
        return QCoreApplication.translate("Reset", "Right click: reset to {value}").format(value=default_text)
    return QCoreApplication.translate("Reset", "Right click: reset")


class ResetOnRightClick(QObject):
    """Filtro de eventos que cambia el menú contextual del control y de todos sus hijos por el reinicio.

    También mantiene la pista del tooltip: al cambiar el idioma quita la anterior y agrega la nueva, siempre
    después de que cada control rearmó su propio tooltip."""

    def __init__(self, target: QWidget, reset: Callable[[], None], default_text: Text = "") -> None:
        super().__init__(target)
        self._reset = reset
        self._default_text = default_text
        self._hint = ""
        self._widgets = (target, *target.findChildren(QWidget))
        for widget in self._widgets:
            widget.installEventFilter(self)
        self.refresh_hint()
        on_language_change(self, self.refresh_hint)

    def refresh_hint(self) -> None:
        """Vuelve a poner la pista al final del tooltip; sirve también cuando el control cambió su tooltip por su
        cuenta."""
        default_text = self._default_text() if callable(self._default_text) else self._default_text
        hint = reset_hint(default_text)
        for index, widget in enumerate(self._widgets):
            tooltip = widget.toolTip()
            if self._hint and tooltip.endswith(self._hint):
                tooltip = tooltip[:-len(self._hint)].rstrip("\n")
            if index == 0 or tooltip:
                widget.setToolTip(f"{tooltip}\n{hint}" if tooltip else hint)
        self._hint = hint

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ContextMenu and event.reason() == QContextMenuEvent.Reason.Mouse:
            self._reset()
            return True
        return super().eventFilter(watched, event)


def set_tooltip_keeping_reset_hint(widget: QWidget, text: str) -> None:
    """Rewrites the tooltip of a control with right-click reset: `text` replaces the first line and the reset line
    that `enable_reset_on_right_click` added below it stays."""
    hint_lines = widget.toolTip().split("\n")[1:]
    widget.setToolTip("\n".join([text, *hint_lines]))


def enable_reset_on_right_click(target: QWidget, reset: Callable[[], None],
                                default_text: Text = "") -> ResetOnRightClick:
    """Activa el reinicio con clic derecho y agrega la pista al tooltip del control y de los hijos que ya tienen uno.

    Hay que llamarla cuando el control ya tiene sus hijos y sus tooltips."""
    return ResetOnRightClick(target, reset, default_text)
