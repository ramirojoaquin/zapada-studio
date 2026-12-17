"""Index of notes sorted by start to draw only the visible window, with the hand of each note."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from zapada.instruments.keyboard_geometry import KEY_COUNT, LOWEST_PITCH
from zapada.instruments.piano_fingering import suggest_fingering
from zapada.transcription.glides import GLIDE_KEY, GlidePaths, build_glide_paths, parse_glide

HAND_UNKNOWN = 0
HAND_RIGHT = 1
HAND_LEFT = 2
HAND_CODES = {"R": HAND_RIGHT, "L": HAND_LEFT}
NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
# How far a black key reaches along a white one in every keyboard the viewers draw.
BLACK_KEY_SHARE = 0.62


def sounding_mask(starts, ends, seconds: float) -> np.ndarray:
    """Which notes sound at `seconds`: those that started and have not ended, start <= seconds < end. The single rule
    of "what sounds now" of every viewer (lit keys, blocks, chips, frets, the glow of the roll)."""
    return (np.asarray(starts) <= seconds) & (seconds < np.asarray(ends))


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
    """Key index (0 is A0) of each transposed pitch and the mask of those still inside the 88 keys; the index is
    clipped so it can be used directly on key arrays."""
    key = pitches.astype(np.int64) + semitones - LOWEST_PITCH
    is_inside = (key >= 0) & (key < KEY_COUNT)
    return np.clip(key, 0, KEY_COUNT - 1), is_inside


@dataclass(frozen=True)
class VisibleNotes:
    starts: np.ndarray
    ends: np.ndarray
    pitches: np.ndarray
    velocities: np.ndarray
    # The hand of each note (HAND_*); None if the index does not keep it (NoteIndex).
    hands: np.ndarray | None = None

    def __len__(self) -> int:
        return len(self.starts)


@dataclass(frozen=True)
class NoteArrays:
    """Notes sorted by (start, pitch) in arrays: built once, in another process if needed, and cheap to send back
    (numpy copies in one go, without a Python object per note), with their glides."""

    starts: np.ndarray
    ends: np.ndarray
    pitches: np.ndarray
    velocities: np.ndarray
    hands: np.ndarray
    glides: GlidePaths = field(default_factory=GlidePaths)


def build_note_arrays(notes: list[dict]) -> NoteArrays:
    """velocity 0 means unknown; the hand, HAND_UNKNOWN if the note does not carry it."""
    ordered = sorted(notes, key=lambda note: (note["start"], note["pitch"]))
    glides = [glide for note in ordered if (glide := parse_glide(note.get(GLIDE_KEY))) is not None]
    return NoteArrays(
        starts=np.array([note["start"] for note in ordered], dtype=np.float64),
        ends=np.array([note["end"] for note in ordered], dtype=np.float64),
        pitches=np.array([note["pitch"] for note in ordered], dtype=np.int16),
        velocities=np.array([0 if note.get("velocity") is None else note["velocity"] for note in ordered],
                            dtype=np.int16),
        hands=np.array([HAND_CODES.get(note.get("hand"), HAND_UNKNOWN) for note in ordered], dtype=np.int8),
        glides=build_glide_paths(glides),
    )


class NoteIndex:
    """Notes in numpy arrays sorted by start, with their glides; velocity 0 means unknown."""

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
        self.glides = arrays.glides
        self.longest_duration = float((self.ends - self.starts).max()) if len(self.starts) else 0.0

    def __len__(self) -> int:
        return len(self.starts)

    def visible_positions(self, window_start: float, window_end: float) -> np.ndarray:
        """Positions (in index order) of the notes overlapping [window_start, window_end]: binary search plus a
        filter by end."""
        return overlapping_positions(self.starts, self.ends, self.longest_duration, window_start, window_end)

    def visible(self, window_start: float, window_end: float) -> VisibleNotes:
        return self.take(self.visible_positions(window_start, window_end))

    def take(self, positions: np.ndarray) -> VisibleNotes:
        return VisibleNotes(self.starts[positions], self.ends[positions], self.pitches[positions],
                            self.velocities[positions])

    def sounding_pitches(self, at_seconds: float) -> set[int]:
        found = self.visible(at_seconds, at_seconds)
        return {int(pitch) for pitch in found.pitches[sounding_mask(found.starts, found.ends, at_seconds)]}


class HandNoteIndex(NoteIndex):
    """NoteIndex that also keeps the hand; the widgets use it to choose the color."""

    def _assign(self, arrays: NoteArrays) -> None:
        super()._assign(arrays)
        self.hands = arrays.hands
        self._fingers: np.ndarray | None = None

    def take(self, positions: np.ndarray) -> VisibleNotes:
        return VisibleNotes(self.starts[positions], self.ends[positions], self.pitches[positions],
                            self.velocities[positions], self.hands[positions])

    def set_hands(self, positions: np.ndarray, codes: np.ndarray | int) -> None:
        """Changes the hand of the notes at those positions, in the same array (the drawings read it on every frame)."""
        self.hands[positions] = codes
        self._fingers = None

    def fingers(self) -> np.ndarray:
        """Suggested finger (1 to 5; 0 without finger) of each note. Computed the first time it is asked and again if
        the hand of any note changes."""
        if self._fingers is None:
            self._fingers = suggest_fingering(self.starts, self.ends, self.pitches, self.hands)
        return self._fingers

    def hand_counts(self) -> tuple[int, int]:
        """Notes of the left and of the right hand."""
        return int(np.count_nonzero(self.hands == HAND_LEFT)), int(np.count_nonzero(self.hands == HAND_RIGHT))
