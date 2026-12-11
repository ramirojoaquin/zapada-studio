"""Puts the lyric syllables (lyrics.json) on the notes of the lead voice: each syllable goes on the note that starts
closest to its start, within a window, and a note carries only one. Pure logic."""
from __future__ import annotations

from bisect import bisect_left

MAX_SYLLABLE_OFFSET = 0.35  # seconds between the start of the syllable and that of its note


def syllable_texts(document: dict) -> list[tuple[float, str]]:
    """(start, text) of each timed syllable, in order. Those of a split word carry a hyphen: at the end if the
    word continues and at the start if it follows another syllable (`Me-`, `-lo-`, `-di`); build_score turns it into
    begin, middle and end."""
    syllables = []
    for verse in document.get("verses", []):
        for word in verse.get("words", []):
            pieces = word.get("syllables") or []
            for index, piece in enumerate(pieces):
                start, text = piece.get("start"), (piece.get("text") or "").strip()
                if start is None or not text:
                    continue
                joined = ("-" if index > 0 else "") + text + ("-" if index < len(pieces) - 1 else "")
                syllables.append((float(start), joined))
    return sorted(syllables, key=lambda syllable: syllable[0])


def attach_lyrics(notes: list[dict], document: dict) -> tuple[list[dict], int]:
    """The notes (sorted by start) with their syllable in `lyric`, and how many syllables were left without a note."""
    starts = [note["start"] for note in notes]
    lyrics: dict[int, str] = {}
    unplaced = 0
    for start, text in syllable_texts(document):
        first = bisect_left(starts, start - MAX_SYLLABLE_OFFSET)
        candidates = []
        for index in range(first, len(notes)):
            if starts[index] > start + MAX_SYLLABLE_OFFSET:
                break
            if index not in lyrics:
                candidates.append((abs(starts[index] - start), index))
        if candidates:
            lyrics[min(candidates)[1]] = text
        else:
            unplaced += 1
    return [dict(note, lyric=lyrics[index]) if index in lyrics else note for index, note in enumerate(notes)], unplaced
