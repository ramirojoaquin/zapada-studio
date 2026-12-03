"""Deshacer de la vista de obra: Ctrl+Z deshace el último cambio de la sesión, sea de la historia que sea (las manos
de las notas o el mezclador), y Ctrl+Shift+Z lo rehace. Cada historia guarda sus propios pasos; acá solo se recuerda
en qué orden llegaron. Sin Qt."""
from __future__ import annotations

from collections import deque
from typing import Protocol

# Pasos que se recuerdan en orden: alcanza para las 2 historias llenas (200 de manos y 100 del mezclador).
ORDER_LIMIT = 300


class UndoHistory(Protocol):
    def can_undo(self) -> bool: ...
    def can_redo(self) -> bool: ...
    def undo(self) -> bool: ...
    def redo(self) -> bool: ...


class UndoOrder:
    """El orden de los pasos entre historias independientes. Una historia que ya no puede deshacer (se cambió de fuente
    de notas, se llenó y olvidó sus pasos más viejos) se salta."""

    def __init__(self, histories: dict[str, UndoHistory], limit: int = ORDER_LIMIT) -> None:
        self.histories = histories
        self._undo: deque[str] = deque(maxlen=limit)
        self._redo: deque[str] = deque(maxlen=limit)

    def note_edit(self, name: str) -> None:
        """La historia `name` sumó un paso nuevo: es lo primero que deshace Ctrl+Z, y ya no hay nada para rehacer."""
        self._undo.append(name)
        self._redo.clear()

    def clear(self) -> None:
        self._undo.clear()
        self._redo.clear()

    def undo(self, name: str | None = None) -> str | None:
        """Deshace el último paso (de la historia `name`, si se pide una) y devuelve de qué historia era; None si no
        había nada."""
        name = self._take(self._undo, name, lambda history: history.can_undo())
        if name is None or not self.histories[name].undo():
            return None
        self._redo.append(name)
        return name

    def redo(self, name: str | None = None) -> str | None:
        name = self._take(self._redo, name, lambda history: history.can_redo())
        if name is None or not self.histories[name].redo():
            return None
        self._undo.append(name)
        return name

    def _take(self, order: deque[str], name: str | None, is_possible) -> str | None:
        """Saca del orden el último paso que se puede hacer. Sin `name`, los pasos de arriba que ya no se pueden hacer
        se descartan. Con `name`, su último paso; una historia pedida que puede pero no figura en el orden (lo olvidó
        por el límite) igual vale."""
        if name is None:
            while order and not is_possible(self.histories[order[-1]]):
                order.pop()
            return order.pop() if order else None
        if not is_possible(self.histories[name]):
            return None
        for position in range(len(order) - 1, -1, -1):
            if order[position] == name:
                del order[position]
                break
        return name
