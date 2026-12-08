"""Corrección manual de la mano de las notas: selección, cambio de mano con deshacer y guardado.

El editor trabaja sobre el HandNoteIndex de la primera fuente (la que se pinta por manos). Cada cambio se
escribe de inmediato en `<fuente>.hands.json` y en el .mid de la fuente (ver zapada.transcription.hand_overrides)."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal

from zapada.app.viewers.piano.keyboard import HAND_LEFT, HAND_RIGHT, HandNoteIndex
from zapada.transcription.hand_overrides import HandOverrideSet
from zapada.transcription.notes_io import save_hand_overrides

logger = logging.getLogger(__name__)

HISTORY_LIMIT = 200
DRAG_DISTANCE = 4.0
LETTERS = {HAND_LEFT: "L", HAND_RIGHT: "R"}
HALO_ALPHA = 0.92
HALO_MARGIN = 2.0
LIGHTEN_AMOUNT = 0.45
BAND_FILL_ALPHA = 0.16
BAND_BORDER_ALPHA = 0.85


@dataclass(frozen=True)
class HandEdit:
    """Un cambio de manos: qué notas, qué mano tenían (y qué corrección guardada) y cuál tienen ahora."""

    positions: np.ndarray
    old_codes: np.ndarray
    old_letters: tuple[str | None, ...]
    new_codes: np.ndarray


class HandEditor(QObject):
    selection_changed = Signal()
    hands_changed = Signal()
    history_changed = Signal()
    save_failed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._index: HandNoteIndex | None = None
        self._overrides = HandOverrideSet()
        self._notes_path: Path | None = None
        self._mask = np.zeros(0, dtype=bool)
        self._undo: list[HandEdit] = []
        self._redo: list[HandEdit] = []

    def bind(self, index: HandNoteIndex | None, overrides: HandOverrideSet | None, notes_path: Path | None) -> None:
        """Pasa a editar otra fuente: la selección y el historial no se arrastran."""
        if index is self._index and overrides is self._overrides:
            return
        self._index = index
        self._overrides = overrides if overrides is not None else HandOverrideSet()
        self._notes_path = notes_path
        self._mask = np.zeros(0 if index is None else len(index), dtype=bool)
        self._undo.clear()
        self._redo.clear()
        self.selection_changed.emit()
        self.history_changed.emit()

    @property
    def index(self) -> HandNoteIndex | None:
        return self._index

    @property
    def mask(self) -> np.ndarray:
        return self._mask

    def count(self) -> int:
        return int(np.count_nonzero(self._mask))

    def has_selection(self) -> bool:
        return self.count() > 0

    def selected_positions(self) -> np.ndarray:
        return np.flatnonzero(self._mask)

    def selected_hand_counts(self) -> tuple[int, int]:
        """De las notas elegidas, cuántas son de la mano izquierda y cuántas de la derecha."""
        hands = self._index.hands[self._mask] if self._index is not None else np.zeros(0, dtype=np.int8)
        return int(np.count_nonzero(hands == HAND_LEFT)), int(np.count_nonzero(hands == HAND_RIGHT))

    def select(self, positions: np.ndarray | list[int], mode: str = "replace") -> None:
        """`replace` deja solo esas notas; `add` las suma; `toggle` invierte cada una."""
        if self._index is None:
            return
        positions = np.asarray(positions, dtype=np.int64)
        before = self._mask.copy()
        if mode == "replace":
            self._mask[:] = False
            self._mask[positions] = True
        elif mode == "add":
            self._mask[positions] = True
        elif mode == "toggle":
            self._mask[positions] = ~self._mask[positions]
        else:
            raise ValueError(f"Modo de selección desconocido: {mode!r}")
        if not np.array_equal(before, self._mask):
            self.selection_changed.emit()

    def clear(self) -> None:
        if self._index is not None and self._mask.any():
            self._mask[:] = False
            self.selection_changed.emit()

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def move_selection(self, code: int) -> bool:
        """Pasa todas las notas elegidas a esa mano; no hace nada si ya lo estaban."""
        positions = self.selected_positions()
        if self._index is None or not len(positions) or code not in LETTERS:
            return False
        return self._edit(positions, np.full(len(positions), code, dtype=np.int8))

    def swap_selection(self) -> bool:
        """Cambia derecha por izquierda y viceversa en las notas elegidas; las sin mano quedan como están."""
        positions = self.selected_positions()
        if self._index is None or not len(positions):
            return False
        current = self._index.hands[positions]
        swapped = np.where(current == HAND_LEFT, HAND_RIGHT, np.where(current == HAND_RIGHT, HAND_LEFT, current))
        return self._edit(positions, swapped.astype(np.int8))

    def undo(self) -> bool:
        if not self._undo:
            return False
        edit = self._undo.pop()
        self._restore(edit.positions, edit.old_codes, edit.old_letters)
        self._redo.append(edit)
        self._finish()
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        edit = self._redo.pop()
        self._restore(edit.positions, edit.new_codes, tuple(LETTERS[int(code)] for code in edit.new_codes))
        self._undo.append(edit)
        self._finish()
        return True

    def _edit(self, positions: np.ndarray, new_codes: np.ndarray) -> bool:
        old_codes = self._index.hands[positions].copy()
        changed = old_codes != new_codes
        if not changed.any():
            return False
        positions, old_codes, new_codes = positions[changed], old_codes[changed], new_codes[changed]
        old_letters = tuple(self._overrides.lookup(int(self._index.pitches[p]), float(self._index.starts[p]))
                            for p in positions)
        edit = HandEdit(positions, old_codes, old_letters, new_codes)
        self._restore(positions, new_codes, tuple(LETTERS[int(code)] for code in new_codes))
        self._undo.append(edit)
        del self._undo[:-HISTORY_LIMIT]
        self._redo.clear()
        self._finish()
        return True

    def _restore(self, positions: np.ndarray, codes: np.ndarray, letters: tuple[str | None, ...]) -> None:
        """Pone esas manos en el índice y en las correcciones. `letters` es la corrección guardada de cada nota
        (None si no tenía): al deshacer vuelve a lo que había, no a una corrección nueva."""
        self._index.set_hands(positions, codes)
        for position, letter in zip(positions.tolist(), letters, strict=False):
            self._overrides.set_hand(int(self._index.pitches[position]), float(self._index.starts[position]), letter)

    def _finish(self) -> None:
        self._save()
        self.hands_changed.emit()
        self.history_changed.emit()

    def _save(self) -> None:
        if self._notes_path is None or self._index is None:
            return
        index = self._index
        notes = [{"pitch": int(index.pitches[i]), "start": float(index.starts[i]), "end": float(index.ends[i]),
                  "velocity": int(index.velocities[i]) or None, "hand": LETTERS.get(int(index.hands[i]))}
                 for i in range(len(index))]
        try:
            save_hand_overrides(self._notes_path, self._overrides, notes)
        except (OSError, ValueError) as error:
            logger.error("No se pudieron guardar las manos de %s: %s", self._notes_path, error)
            self.save_failed.emit(str(error))


def rect_at_point(rects: np.ndarray, x: float, y: float, slack: float = 1.0) -> int | None:
    """Índice del último rectángulo (el que se pinta encima) que contiene el punto, con `slack` px de margen."""
    if not len(rects):
        return None
    inside = ((rects[:, 0] - slack <= x) & (x <= rects[:, 0] + rects[:, 2] + slack)
              & (rects[:, 1] - slack <= y) & (y <= rects[:, 1] + rects[:, 3] + slack))
    found = np.flatnonzero(inside)
    return int(found[-1]) if len(found) else None


def rects_in_box(rects: np.ndarray, box: QRectF) -> np.ndarray:
    """Índices de los rectángulos que tocan la caja."""
    if not len(rects):
        return np.zeros(0, dtype=np.int64)
    touching = ((rects[:, 0] <= box.right()) & (rects[:, 0] + rects[:, 2] >= box.left())
                & (rects[:, 1] <= box.bottom()) & (rects[:, 1] + rects[:, 3] >= box.top()))
    return np.flatnonzero(touching)


def lighten(colors: np.ndarray) -> np.ndarray:
    """Acerca colores premultiplicados al blanco (con su misma opacidad) para resaltar las notas elegidas."""
    colors = np.asarray(colors, dtype=np.float32)
    white = np.repeat(colors[:, 3:4], 4, axis=1)
    return colors * (1.0 - LIGHTEN_AMOUNT) + white * LIGHTEN_AMOUNT


def halo_rects(rects: np.ndarray) -> np.ndarray:
    return rects + np.array([-HALO_MARGIN, -HALO_MARGIN, 2 * HALO_MARGIN, 2 * HALO_MARGIN])


class PointerGesture:
    """Separa un clic de un arrastre y recuerda qué se apretó: una nota, una tecla modificadora, el punto."""

    def __init__(self) -> None:
        self.origin = QPointF()
        self.modifiers = Qt.KeyboardModifier.NoModifier
        self.hit: int | None = None
        self.kind = "idle"  # idle, click (todavía puede ser un clic), box (rectángulo) o scrub (mover el tiempo)

    def begin(self, position: QPointF, modifiers: Qt.KeyboardModifier, hit: int | None) -> None:
        self.origin = QPointF(position)
        self.modifiers = modifiers
        self.hit = hit
        self.kind = "click"

    def has_modifier(self) -> bool:
        return bool(self.modifiers & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier))

    def move(self, position: QPointF) -> str:
        """Con Mayús o Ctrl el arrastre dibuja un rectángulo; sin ellas mueve el tiempo, como siempre."""
        if self.kind == "click":
            delta = position - self.origin
            if abs(delta.x()) >= DRAG_DISTANCE or abs(delta.y()) >= DRAG_DISTANCE:
                self.kind = "box" if self.has_modifier() else "scrub"
        return self.kind

    def box(self, position: QPointF) -> QRectF:
        return QRectF(self.origin, position).normalized()

    def selection_mode(self) -> str:
        """Mayús suma en el rectángulo; Ctrl lo reemplaza. En un clic, Mayús o Ctrl alternan la nota."""
        if self.kind == "box":
            return "add" if self.modifiers & Qt.KeyboardModifier.ShiftModifier else "replace"
        return "toggle" if self.has_modifier() else "replace"

    def reset(self) -> None:
        self.hit = None
        self.kind = "idle"
