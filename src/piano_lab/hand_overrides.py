"""Correcciones manuales de la mano de cada nota, sin E/S ni Qt.

Una corrección se identifica por la altura y el inicio redondeado de la nota, no por su posición en la lista: así
sobrevive a reabrir la obra, a repartir las manos de nuevo y a transcribir otra vez mientras la nota siga ahí."""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass

HANDS = ("L", "R")
START_DECIMALS = 3
# Una transcripción nueva mueve los inicios unos milisegundos: dentro de esta distancia es la misma nota.
MATCH_TOLERANCE_SECONDS = 0.05


@dataclass(frozen=True)
class HandOverride:
    pitch: int
    start: float
    hand: str


class HandOverrideSet:
    """Las correcciones de una fuente. `apply` pone la mano corregida en cada nota que todavía coincide."""

    def __init__(self, overrides: list[HandOverride] | None = None) -> None:
        self._by_pitch: dict[int, list[HandOverride]] = {}
        for override in overrides or []:
            self.set_hand(override.pitch, override.start, override.hand)

    def __len__(self) -> int:
        return sum(len(entries) for entries in self._by_pitch.values())

    def entries(self) -> list[HandOverride]:
        return sorted((entry for group in self._by_pitch.values() for entry in group),
                      key=lambda entry: (entry.start, entry.pitch))

    def lookup(self, pitch: int, start: float) -> str | None:
        entry = self._nearest(pitch, start)
        return None if entry is None else entry.hand

    def set_hand(self, pitch: int, start: float, hand: str | None) -> None:
        """Fija la mano de la nota; `None` quita la corrección."""
        if hand is not None and hand not in HANDS:
            raise ValueError(f"Mano desconocida: {hand!r}")
        pitch = int(pitch)
        group = self._by_pitch.setdefault(pitch, [])
        group[:] = [entry for entry in group if abs(entry.start - start) > MATCH_TOLERANCE_SECONDS]
        if hand is not None:
            group.append(HandOverride(pitch, round(float(start), START_DECIMALS), hand))
            group.sort(key=lambda entry: entry.start)
        if not group:
            del self._by_pitch[pitch]

    def _nearest(self, pitch: int, start: float) -> HandOverride | None:
        group = self._by_pitch.get(int(pitch))
        if not group:
            return None
        best = min(group, key=lambda entry: abs(entry.start - start))
        return best if abs(best.start - start) <= MATCH_TOLERANCE_SECONDS else None

    def apply(self, notes: list[dict]) -> list[dict]:
        """Copia de las notas con la mano corregida. Cada corrección vale para una sola nota: la más cercana
        de su altura. Las que ya no tienen nota quedan guardadas, por si una transcripción vuelve a traerla."""
        if not self._by_pitch:
            return notes
        starts_by_pitch: dict[int, list[tuple[float, int]]] = {}
        for index, note in enumerate(notes):
            if note["pitch"] in self._by_pitch:
                starts_by_pitch.setdefault(note["pitch"], []).append((float(note["start"]), index))
        result = list(notes)
        for pitch, entries in self._by_pitch.items():
            candidates = sorted(starts_by_pitch.get(pitch, []))
            starts = [start for start, _ in candidates]
            claimed: set[int] = set()
            for entry in entries:
                position = bisect_left(starts, entry.start)
                options = [p for p in (position - 1, position, position + 1) if 0 <= p < len(candidates)]
                options = [p for p in options
                           if p not in claimed and abs(starts[p] - entry.start) <= MATCH_TOLERANCE_SECONDS]
                if not options:
                    continue
                chosen = min(options, key=lambda p: abs(starts[p] - entry.start))
                claimed.add(chosen)
                index = candidates[chosen][1]
                result[index] = dict(notes[index], hand=entry.hand)
        return result
