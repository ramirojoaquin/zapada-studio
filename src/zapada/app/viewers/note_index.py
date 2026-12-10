"""Índice de notas ordenado por inicio para dibujar solo la ventana visible, con la mano de cada nota."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from zapada.instruments.keyboard_geometry import KEY_COUNT, LOWEST_PITCH
from zapada.instruments.piano_fingering import suggest_fingering

HAND_UNKNOWN = 0
HAND_RIGHT = 1
HAND_LEFT = 2
HAND_CODES = {"R": HAND_RIGHT, "L": HAND_LEFT}
NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
# How far a black key reaches along a white one in every keyboard the viewers draw.
BLACK_KEY_SHARE = 0.62


def overlapping_positions(starts: np.ndarray, ends: np.ndarray, longest: float, window_start: float,
                          window_end: float, is_inclusive: bool = False) -> np.ndarray:
    """Positions of the notes (sorted by start) that overlap [window_start, window_end]: a binary search bounded by
    the longest note, then a filter by end. With `is_inclusive`, a note that ends right at window_start counts."""
    if not len(starts):
        return np.zeros(0, dtype=np.int64)
    first = int(np.searchsorted(starts, window_start - longest, side="left"))
    last = int(np.searchsorted(starts, window_end, side="right"))
    tail = ends[first:last]
    return np.flatnonzero(tail >= window_start if is_inclusive else tail > window_start) + first


def pitch_class_name(pitch: int) -> str:
    """The name of the pitch class with sharps, without the octave ("C#")."""
    return NOTE_NAMES[pitch % 12]


def pitch_name(pitch: int) -> str:
    """The name of a MIDI pitch with sharps and its octave, C4 = 60 ("C#4")."""
    return f"{pitch_class_name(pitch)}{pitch // 12 - 1}"


def transposed_key_index(pitches: np.ndarray, semitones: int) -> tuple[np.ndarray, np.ndarray]:
    """Índice de tecla (0 es La0) de cada altura transpuesta y la máscara de las que siguen dentro de las 88
    teclas; el índice se recorta para poder usarlo directo en arreglos de teclas."""
    key = pitches.astype(np.int64) + semitones - LOWEST_PITCH
    is_inside = (key >= 0) & (key < KEY_COUNT)
    return np.clip(key, 0, KEY_COUNT - 1), is_inside


@dataclass(frozen=True)
class VisibleNotes:
    starts: np.ndarray
    ends: np.ndarray
    pitches: np.ndarray
    velocities: np.ndarray
    # La mano de cada nota (HAND_*); None si el índice no la conserva (NoteIndex).
    hands: np.ndarray | None = None

    def __len__(self) -> int:
        return len(self.starts)


@dataclass(frozen=True)
class NoteArrays:
    """Notas ordenadas por (inicio, altura) en arreglos: se arman una vez, en otro proceso si hace falta, y viajan
    baratas de vuelta (numpy se copia de un saque, sin un objeto de Python por nota)."""

    starts: np.ndarray
    ends: np.ndarray
    pitches: np.ndarray
    velocities: np.ndarray
    hands: np.ndarray


def build_note_arrays(notes: list[dict]) -> NoteArrays:
    """velocity 0 significa desconocida; la mano, HAND_UNKNOWN si la nota no la trae."""
    ordered = sorted(notes, key=lambda note: (note["start"], note["pitch"]))
    return NoteArrays(
        starts=np.array([note["start"] for note in ordered], dtype=np.float64),
        ends=np.array([note["end"] for note in ordered], dtype=np.float64),
        pitches=np.array([note["pitch"] for note in ordered], dtype=np.int16),
        velocities=np.array([0 if note.get("velocity") is None else note["velocity"] for note in ordered],
                            dtype=np.int16),
        hands=np.array([HAND_CODES.get(note.get("hand"), HAND_UNKNOWN) for note in ordered], dtype=np.int8),
    )


class NoteIndex:
    """Notas en arreglos numpy ordenados por inicio; velocity 0 significa desconocida."""

    def __init__(self, notes: list[dict]) -> None:
        self._assign(build_note_arrays(notes))

    @classmethod
    def from_arrays(cls, arrays: NoteArrays) -> NoteIndex:
        index = cls.__new__(cls)
        index._assign(arrays)
        return index

    def _assign(self, arrays: NoteArrays) -> None:
        self.starts = arrays.starts
        self.ends = arrays.ends
        self.pitches = arrays.pitches
        self.velocities = arrays.velocities
        self.longest_duration = float((self.ends - self.starts).max()) if len(self.starts) else 0.0

    def __len__(self) -> int:
        return len(self.starts)

    def visible_positions(self, window_start: float, window_end: float) -> np.ndarray:
        """Posiciones (en el orden del índice) de las notas que se solapan con [window_start, window_end]:
        búsqueda binaria más filtro por fin."""
        return overlapping_positions(self.starts, self.ends, self.longest_duration, window_start, window_end)

    def visible(self, window_start: float, window_end: float) -> VisibleNotes:
        return self.take(self.visible_positions(window_start, window_end))

    def take(self, positions: np.ndarray) -> VisibleNotes:
        return VisibleNotes(self.starts[positions], self.ends[positions], self.pitches[positions],
                            self.velocities[positions])

    def sounding_pitches(self, at_seconds: float) -> set[int]:
        found = self.visible(at_seconds, at_seconds)
        mask = (found.starts <= at_seconds) & (found.ends > at_seconds)
        return {int(pitch) for pitch in found.pitches[mask]}


class HandNoteIndex(NoteIndex):
    """NoteIndex que además conserva la mano; los widgets la usan para elegir el color."""

    def _assign(self, arrays: NoteArrays) -> None:
        super()._assign(arrays)
        self.hands = arrays.hands
        self._fingers: np.ndarray | None = None

    def take(self, positions: np.ndarray) -> VisibleNotes:
        return VisibleNotes(self.starts[positions], self.ends[positions], self.pitches[positions],
                            self.velocities[positions], self.hands[positions])

    def set_hands(self, positions: np.ndarray, codes: np.ndarray | int) -> None:
        """Cambia la mano de las notas en esas posiciones, en el mismo arreglo (los dibujos la leen en cada cuadro)."""
        self.hands[positions] = codes
        self._fingers = None

    def fingers(self) -> np.ndarray:
        """Dedo sugerido (1 a 5; 0 sin dedo) de cada nota. Se calcula la primera vez que se pide y otra vez si cambia
        la mano de alguna nota."""
        if self._fingers is None:
            self._fingers = suggest_fingering(self.starts, self.ends, self.pitches, self.hands)
        return self._fingers

    def hand_counts(self) -> tuple[int, int]:
        """Notas de la mano izquierda y de la derecha."""
        return int(np.count_nonzero(self.hands == HAND_LEFT)), int(np.count_nonzero(self.hands == HAND_RIGHT))
