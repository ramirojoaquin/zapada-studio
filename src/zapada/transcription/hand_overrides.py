"""Manual corrections of each note's hand, without I/O or Qt.

A correction is identified by the note's pitch and rounded onset, not by its position in the list: so it survives
reopening the work, redistributing the hands again and transcribing again as long as the note is still there."""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass

HANDS = ("L", "R")
START_DECIMALS = 3
# A new transcription moves the onsets by a few milliseconds: within this distance it is the same note.
MATCH_TOLERANCE_SECONDS = 0.05


@dataclass(frozen=True)
class HandOverride:
    pitch: int
    start: float
    hand: str


class HandOverrideSet:
    """The corrections of a source. `apply` puts the corrected hand on each note that still matches."""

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
        """Sets the note's hand; `None` removes the correction."""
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
        """Copy of the notes with the corrected hand. Each correction applies to a single note: the nearest one of its
        pitch. Those that no longer have a note stay saved, in case a transcription brings it back."""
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
