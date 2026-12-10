"""Manual correction of the hand of the notes: selection, hand change with undo, and saving; plus what the piano roll
and the falling roll share to edit hands with the pointer.

The editor works on the HandNoteIndex of the first source (the one painted by hands). Each change is written at once
to `<source>.hands.json` and to the source's .mid (see zapada.transcription.hand_overrides)."""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, Signal

from zapada.app.ui.gpu import QuadBatch, clip_rects, snap_rects
from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT, HandNoteIndex
from zapada.app.viewers.piano.note_selection import (
    BAND_BORDER_ALPHA,
    BAND_FILL_ALPHA,
    GESTURE_BOX,
    GESTURE_CLICK,
    SELECT_ADD,
    SELECT_REPLACE,
    SELECT_TOGGLE,
    PointerGesture,
)
from zapada.app.viewers.piano.spectrogram import SpectrogramTiles
from zapada.transcription.hand_overrides import HandOverrideSet
from zapada.transcription.notes_io import save_hand_overrides

logger = logging.getLogger(__name__)

HISTORY_LIMIT = 200
LETTERS = {HAND_LEFT: "L", HAND_RIGHT: "R"}


@dataclass(frozen=True)
class HandEdit:
    """A change of hands: which notes, which hand they had (and which saved correction) and which they have now."""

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
        """Moves to editing another source: the selection and the history do not carry over. Binding nothing while
        nothing is bound changes nothing (a part that is not the piano's, on every layer refresh)."""
        if index is self._index and (overrides is self._overrides or index is None):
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
        """Of the chosen notes, how many are of the left hand and how many of the right."""
        hands = self._index.hands[self._mask] if self._index is not None else np.zeros(0, dtype=np.int8)
        return int(np.count_nonzero(hands == HAND_LEFT)), int(np.count_nonzero(hands == HAND_RIGHT))

    def select(self, positions: np.ndarray | list[int], mode: str = SELECT_REPLACE) -> None:
        """SELECT_REPLACE leaves only those notes; SELECT_ADD adds them; SELECT_TOGGLE flips each one."""
        if self._index is None:
            return
        positions = np.asarray(positions, dtype=np.int64)
        before = self._mask.copy()
        if mode == SELECT_REPLACE:
            self._mask[:] = False
            self._mask[positions] = True
        elif mode == SELECT_ADD:
            self._mask[positions] = True
        elif mode == SELECT_TOGGLE:
            self._mask[positions] = ~self._mask[positions]
        else:
            raise ValueError(f"Unknown selection mode: {mode!r}")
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
        """Moves every chosen note to that hand; does nothing if they already were."""
        positions = self.selected_positions()
        if self._index is None or not len(positions) or code not in LETTERS:
            return False
        return self._edit(positions, np.full(len(positions), code, dtype=np.int8))

    def swap_selection(self) -> bool:
        """Swaps right and left in the chosen notes; the ones without a hand stay as they are."""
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
        """Puts those hands in the index and in the corrections. `letters` is the saved correction of each note
        (None if it had none): undo goes back to what there was, not to a new correction."""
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


def finish_gesture(editor: HandEditor, gesture: PointerGesture, notes_in: Callable[[QRectF], np.ndarray],
                   position: QPointF) -> None:
    """Applies a pointer gesture when the button is released: a box selects the notes it touches, a click on a note
    selects it and a click on nothing (without modifiers) clears the selection. The gesture is reset."""
    if gesture.kind == GESTURE_BOX:
        editor.select(notes_in(gesture.box(position)), gesture.selection_mode())
    elif gesture.kind == GESTURE_CLICK:
        if gesture.hit is not None:
            editor.select([gesture.hit], gesture.selection_mode())
        elif not gesture.has_modifier():
            editor.clear()
    gesture.reset()


def select_for_context_menu(editor: HandEditor, hit: int | None) -> bool:
    """A right click on a note not chosen yet makes it the selection; True if the hands menu has notes to act on."""
    if hit is not None and not editor.mask[hit]:
        editor.select([hit], SELECT_REPLACE)
    return editor.has_selection()


class NoteEditingScene:
    """What the piano roll and the falling roll share to show and edit notes: the hand editor, the selection box
    and the toggles of notes, fingering and spectrogram. Not a widget: it uses update() of its surface."""

    def _init_note_editing(self) -> None:
        self._editor: HandEditor | None = None
        self._band: QRectF | None = None

    def set_editor(self, editor: HandEditor) -> None:
        """With an editor, the notes of the first source can be chosen with the mouse."""
        self._editor = editor
        editor.selection_changed.connect(self.update)
        editor.hands_changed.connect(self.update)

    def set_notes_visible(self, is_visible: bool) -> None:
        """Hides or shows the notes without losing the chosen sources."""
        self.is_notes_visible = is_visible
        self.update()

    def set_fingering_visible(self, is_visible: bool) -> None:
        """Shows the suggested finger on each note."""
        self.is_fingering_visible = is_visible
        self.update()

    def set_spectrogram_visible(self, is_visible: bool) -> None:
        self.is_spectrogram_visible = is_visible
        self.update()

    def _on_tile_loaded(self, _index: int) -> None:
        if self.is_spectrogram_visible:
            self.update()

    def _connect_tiles(self, tiles: SpectrogramTiles | None) -> None:
        """Swaps the spectrogram tiles this scene listens to."""
        if self.spectrogram is not None:
            self.spectrogram.tile_loaded.disconnect(self._on_tile_loaded)
        self.spectrogram = tiles
        if tiles is not None:
            tiles.tile_loaded.connect(self._on_tile_loaded)

    def _add_band(self, batch: QuadBatch, clip: QRectF | None = None) -> None:
        """The selection box while dragging; with `clip`, snapped to pixels and clipped to it."""
        band = self._band
        if band is None:
            return
        fill = np.array([[band.x(), band.y(), band.width(), band.height()]])
        edges = np.array([(band.x(), band.y(), band.width(), 1.0), (band.x(), band.bottom() - 1, band.width(), 1.0),
                          (band.x(), band.y(), 1.0, band.height()), (band.right() - 1, band.y(), 1.0, band.height())])
        for rects, alpha in ((fill, BAND_FILL_ALPHA), (edges, BAND_BORDER_ALPHA)):
            if clip is not None:
                rects, _uvs, _keep = clip_rects(snap_rects(rects, self.devicePixelRatioF()), None, clip)
            if len(rects):
                batch.add_shapes(rects, np.full(4, alpha, dtype=np.float32))
