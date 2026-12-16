"""Puts the lyric syllables (lyrics.json) on the notes of the lead voice. Pure logic.

1. Each syllable goes on the note that starts closest to its start, within `MAX_SYLLABLE_OFFSET`; a note carries only
   one.
2. A syllable left over (a sung line often has more syllables than transcribed notes: the pitch tracker joins
   repeated notes) splits the note that sounds when it is sung, if both pieces last `MIN_SPLIT_SECONDS`, and takes the
   second piece; otherwise it goes on the nearest free note within `MAX_FALLBACK_OFFSET`.
3. A syllable sung faster than the notes (several syllables on one short note) joins the syllable of the nearest note
   within that window: inside a word the 2 syllables are written together, between words with an elision (`de‿mi`), as
   in Spanish synalepha.
4. What is still left has no vocal note near it (the voice was not transcribed there) and is counted."""
from __future__ import annotations

from bisect import bisect_left

MAX_SYLLABLE_OFFSET = 0.35  # seconds between the start of the syllable and that of its note
MAX_FALLBACK_OFFSET = 0.8  # seconds to the nearest free note for a syllable no note starts near
MIN_SPLIT_SECONDS = 0.08  # the shortest piece of a note split for a syllable
ELISION = "\u203f"  # the undertie that joins 2 syllables of different words on one note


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
    notes = [dict(note) for note in notes]
    leftover = []
    for start, text in syllable_texts(document):
        if not _place_near(notes, start, text, MAX_SYLLABLE_OFFSET):
            leftover.append((start, text))
    unplaced = 0
    for start, text in leftover:
        if not (_split_for(notes, start, text) or _place_near(notes, start, text, MAX_FALLBACK_OFFSET)
                or _join_near(notes, start, text)):
            unplaced += 1
    return notes, unplaced


def joined_syllables(first: str, second: str) -> str:
    """2 syllables on one note: together inside a word (`rra-` and `-lla` give `rralla`), with an elision between
    words; the hyphens that tie them to the syllables around are kept."""
    if first.endswith("-") and second.startswith("-"):
        return first[:-1] + second[1:]
    return first.removesuffix("-") + ELISION + second.removeprefix("-")


def _join_near(notes: list[dict], start: float, text: str) -> bool:
    """Adds the syllable to the lyric of the note that starts closest to `start` within `MAX_FALLBACK_OFFSET`."""
    candidates = [(abs(note["start"] - start), index) for index, note in enumerate(notes)
                  if "lyric" in note and abs(note["start"] - start) <= MAX_FALLBACK_OFFSET]
    if not candidates:
        return False
    index = min(candidates)[1]
    note = notes[index]
    notes[index] = dict(note, lyric=joined_syllables(note["lyric"], text) if note["start"] <= start
                        else joined_syllables(text, note["lyric"]))
    return True


def _place_near(notes: list[dict], start: float, text: str, window: float) -> bool:
    """Puts the syllable on the free note that starts closest to `start` within `window` seconds."""
    starts = [note["start"] for note in notes]
    candidates = []
    for index in range(bisect_left(starts, start - window), len(notes)):
        if starts[index] > start + window:
            break
        if "lyric" not in notes[index]:
            candidates.append((abs(starts[index] - start), index))
    if not candidates:
        return False
    notes[min(candidates)[1]]["lyric"] = text
    return True


def _split_for(notes: list[dict], start: float, text: str) -> bool:
    """Splits the note sounding at `start` (both pieces long enough) and gives the syllable to the second piece."""
    for index, note in enumerate(notes):
        if note["start"] + MIN_SPLIT_SECONDS <= start <= note["end"] - MIN_SPLIT_SECONDS:
            second = dict(note, start=start)
            second.pop("lyric", None)
            second["lyric"] = text
            notes[index] = dict(note, end=start)
            position = bisect_left([other["start"] for other in notes], start, lo=index + 1)
            notes.insert(position, second)
            return True
    return False
