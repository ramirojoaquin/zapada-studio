"""Índice de notas ordenado por inicio para dibujar solo la ventana visible."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

LOWEST_PITCH = 21
HIGHEST_PITCH = 108
KEY_COUNT = HIGHEST_PITCH - LOWEST_PITCH + 1
BLACK_KEY_REMAINDERS = frozenset({1, 3, 6, 8, 10})
HAND_UNKNOWN = 0
HAND_RIGHT = 1
HAND_LEFT = 2
HAND_CODES = {"R": HAND_RIGHT, "L": HAND_LEFT}


def transposed_key_index(pitches: np.ndarray, semitones: int) -> tuple[np.ndarray, np.ndarray]:
    """Índice de tecla (0 es La0) de cada altura transpuesta y la máscara de las que siguen dentro de las 88
    teclas; el índice se recorta para poder usarlo directo en arreglos de teclas."""
    key = pitches.astype(np.int64) + semitones - LOWEST_PITCH
    is_inside = (key >= 0) & (key < KEY_COUNT)
    return np.clip(key, 0, KEY_COUNT - 1), is_inside


def is_black_key(pitch: int) -> bool:
    return pitch % 12 in BLACK_KEY_REMAINDERS


@dataclass(frozen=True)
class VisibleNotes:
    starts: np.ndarray
    ends: np.ndarray
    pitches: np.ndarray
    velocities: np.ndarray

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
        if len(self) == 0:
            return np.zeros(0, dtype=np.int64)
        first = int(np.searchsorted(self.starts, window_start - self.longest_duration, side="left"))
        last = int(np.searchsorted(self.starts, window_end, side="right"))
        return np.flatnonzero(self.ends[first:last] > window_start) + first

    def visible(self, window_start: float, window_end: float) -> VisibleNotes:
        return self.take(self.visible_positions(window_start, window_end))

    def take(self, positions: np.ndarray) -> VisibleNotes:
        return VisibleNotes(self.starts[positions], self.ends[positions], self.pitches[positions],
                            self.velocities[positions])

    def sounding_pitches(self, at_seconds: float) -> set[int]:
        found = self.visible(at_seconds, at_seconds)
        mask = (found.starts <= at_seconds) & (found.ends > at_seconds)
        return {int(pitch) for pitch in found.pitches[mask]}
