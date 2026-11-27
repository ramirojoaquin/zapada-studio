"""Clic derecho sobre un control con valor: lo devuelve a su valor por omisión por el mismo camino que un cambio
del usuario (señales, guardado y actualización de la reproducción o de la vista)."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QWidget


def reset_hint(default_text: str = "") -> str:
    """Línea que se agrega al tooltip; con el valor por omisión si se conoce."""
    if default_text:
        return QCoreApplication.translate("Reset", "Right click: reset to {value}").format(value=default_text)
    return QCoreApplication.translate("Reset", "Right click: reset")


class ResetOnRightClick(QObject):
    """Filtro de eventos que cambia el menú contextual del control y de todos sus hijos por el reinicio."""

    def __init__(self, target: QWidget, reset: Callable[[], None]) -> None:
        super().__init__(target)
        self._reset = reset
        for widget in (target, *target.findChildren(QWidget)):
            widget.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ContextMenu and event.reason() == QContextMenuEvent.Reason.Mouse:
            self._reset()
            return True
        return super().eventFilter(watched, event)


def enable_reset_on_right_click(target: QWidget, reset: Callable[[], None], default_text: str = "") -> ResetOnRightClick:
    """Activa el reinicio con clic derecho y agrega la pista al tooltip del control y de los hijos que ya tienen uno.

    Hay que llamarla cuando el control ya tiene sus hijos y sus tooltips."""
    hint = reset_hint(default_text)
    for widget in (target, *target.findChildren(QWidget)):
        tooltip = widget.toolTip()
        if widget is target or tooltip:
            widget.setToolTip(f"{tooltip}\n{hint}" if tooltip else hint)
    return ResetOnRightClick(target, reset)
