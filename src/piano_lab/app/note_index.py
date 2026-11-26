"""Índice de notas ordenado por inicio para dibujar solo la ventana visible."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

LOWEST_PITCH = 21
HIGHEST_PITCH = 108
KEY_COUNT = HIGHEST_PITCH - LOWEST_PITCH + 1
BLACK_KEY_REMAINDERS = frozenset({1, 3, 6, 8, 10})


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


class NoteIndex:
    """Notas en arreglos numpy ordenados por inicio; velocity 0 significa desconocida."""

    def __init__(self, notes: list[dict]) -> None:
        ordered = sorted(notes, key=lambda note: (note["start"], note["pitch"]))
        self.starts = np.array([note["start"] for note in ordered], dtype=np.float64)
        self.ends = np.array([note["end"] for note in ordered], dtype=np.float64)
        self.pitches = np.array([note["pitch"] for note in ordered], dtype=np.int16)
        self.velocities = np.array(
            [0 if note.get("velocity") is None else note["velocity"] for note in ordered], dtype=np.int16
        )
        self.longest_duration = float((self.ends - self.starts).max()) if len(ordered) else 0.0

    def __len__(self) -> int:
        return len(self.starts)

    def visible(self, window_start: float, window_end: float) -> VisibleNotes:
        """Notas que se solapan con [window_start, window_end]: búsqueda binaria más filtro por fin."""
        if len(self) == 0:
            return VisibleNotes(self.starts, self.ends, self.pitches, self.velocities)
        first = int(np.searchsorted(self.starts, window_start - self.longest_duration, side="left"))
        last = int(np.searchsorted(self.starts, window_end, side="right"))
        ends = self.ends[first:last]
        keep = ends > window_start
        return VisibleNotes(
            self.starts[first:last][keep], ends[keep], self.pitches[first:last][keep],
            self.velocities[first:last][keep],
        )

    def sounding_pitches(self, at_seconds: float) -> set[int]:
        found = self.visible(at_seconds, at_seconds)
        mask = (found.starts <= at_seconds) & (found.ends > at_seconds)
        return {int(pitch) for pitch in found.pitches[mask]}
