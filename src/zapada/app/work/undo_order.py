"""Undo of the work view: Ctrl+Z undoes the last change of the session, whatever its history (the hands of the notes,
the mixer or the anchors of the score), and Ctrl+Shift+Z redoes it. Each history keeps its own steps; here only the
order in which they arrived is remembered. Without Qt."""
from __future__ import annotations

from collections import deque
from typing import Protocol

# Steps remembered in order: enough for the histories when full (200 of the hands plus the others).
ORDER_LIMIT = 300


class UndoHistory(Protocol):
    def can_undo(self) -> bool: ...
    def can_redo(self) -> bool: ...
    def undo(self) -> bool: ...
    def redo(self) -> bool: ...


class UndoOrder:
    """The order of the steps across independent histories. A history that can no longer undo (the note source changed,
    or it filled up and forgot its oldest steps) is skipped."""

    def __init__(self, histories: dict[str, UndoHistory], limit: int = ORDER_LIMIT) -> None:
        self.histories = histories
        self._undo: deque[str] = deque(maxlen=limit)
        self._redo: deque[str] = deque(maxlen=limit)

    def note_edit(self, name: str) -> None:
        """The history `name` added a new step: it is the first one Ctrl+Z undoes, and there is nothing left to redo."""
        self._undo.append(name)
        self._redo.clear()

    def clear(self) -> None:
        self._undo.clear()
        self._redo.clear()

    def undo(self, name: str | None = None) -> str | None:
        """Undoes the last step (of the history `name`, if one is asked for) and returns which history it was from; None
        if there was nothing."""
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
        """Takes the last doable step out of the order. Without `name`, the steps on top that can no longer be done are
        dropped. With `name`, its last step; a history asked for that can act but is not in the order (forgotten
        because of the limit) still counts."""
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
