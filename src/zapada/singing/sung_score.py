"""The score the synthetic voice sings: the syllables of `lyrics.json` with the pitches of the lead vocals notes
(docs/formats.md, "Sung lyrics").

The syllables are the clock (Ramiro chose this "variant A" by ear on 2026-12-15): each syllable keeps its start and
end, and its pitches come from the transcribed notes that overlap it, clipped to the syllable. Several pitches under one
syllable are a melisma: the first note carries the syllable and the others `+`, which OpenUtau reads as the same
syllable held. A gap shorter than MAX_GAP_SECONDS to the next syllable closes (legato); a syllable without any note
takes the pitch of the nearest one; a note that touches no syllable is not sung. Pure logic, standard library only.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from zapada.lyrics.timeline import build_lyric_lines

# Notes shorter than this are transcription noise, not sung pitches.
MIN_NOTE_SECONDS = 0.06
# A piece of a melisma shorter than this joins the piece before it: a passing pitch, not a new note to sing.
MIN_SEGMENT_SECONDS = 0.12
# A silence shorter than this between two syllables closes: the voice holds the syllable until the next one.
MAX_GAP_SECONDS = 0.25
# The shortest note sent to the voice: a shorter one has no room for its consonant and vowel.
MIN_SUNG_SECONDS = 0.08
# What a held note of a melisma sings: the same syllable as the note before it.
MELISMA_LYRIC = "+"
# The range CHiAKi sings clearly (G#2 to G#5, its readme): a note outside is moved by octaves into it.
LOWEST_PITCH = 44
HIGHEST_PITCH = 80
OCTAVE = 12
# Languages whose phonemizer takes one character per note: each word is split into its characters.
CHARACTER_LANGUAGES = frozenset({"zh", "ja"})
# Japanese small kana belong to the character before them (きゃ is one mora).
SMALL_KANA = frozenset("ゃゅょぁぃぅぇぉゎャュョァィゥェォヮ")
# Letters, marks and the apostrophe inside a word (l'amore, don't) stay; digits and punctuation go.
APOSTROPHES = "'’"


@dataclass(frozen=True)
class Syllable:
    text: str
    start: float
    end: float


@dataclass(frozen=True)
class SungNote:
    """One note of the sung score: its time in seconds on the work's timeline, its MIDI pitch and what it sings (a
    syllable, or MELISMA_LYRIC when it holds the syllable of the note before it). `syllable` is the index of its
    syllable."""

    start: float
    end: float
    pitch: int
    lyric: str
    syllable: int

    @property
    def is_melisma(self) -> bool:
        return self.lyric == MELISMA_LYRIC


@dataclass(frozen=True)
class SungScore:
    """The notes to sing and how they were built: syllables that took the nearest note because none overlapped them,
    notes left out because they touch no syllable, and notes moved by octaves into the voice's range."""

    notes: tuple[SungNote, ...]
    syllable_count: int
    nearest_note_syllables: int
    dropped_notes: int
    shifted_notes: int

    @property
    def melisma_count(self) -> int:
        return sum(note.is_melisma for note in self.notes)


def clean_syllable(text: str, language: str) -> str:
    """The text of a syllable as the phonemizer reads it: letters and marks only (an apostrophe inside a word stays),
    lower case except in the languages written without case."""
    kept = "".join(character for character in text
                   if unicodedata.category(character)[0] in "LM" or character in APOSTROPHES)
    kept = kept.strip(APOSTROPHES)
    return kept if language in CHARACTER_LANGUAGES else kept.lower()


def split_characters(text: str) -> list[str]:
    """One piece per character, with the Japanese small kana joined to the character before them."""
    pieces: list[str] = []
    for character in text:
        if pieces and character in SMALL_KANA:
            pieces[-1] += character
        else:
            pieces.append(character)
    return pieces


def split_syllable(syllable: Syllable, language: str) -> list[Syllable]:
    """A syllable as the phonemizer of its language takes it: whole, or one piece per character with its share of the
    time, in the languages that sing one character per note."""
    if language not in CHARACTER_LANGUAGES or len(syllable.text) < 2:
        return [syllable]
    pieces = split_characters(syllable.text)
    length = (syllable.end - syllable.start) / len(pieces)
    return [Syllable(piece, syllable.start + index * length, syllable.start + (index + 1) * length)
            for index, piece in enumerate(pieces)]


def read_syllables(lyrics_document: dict) -> list[Syllable]:
    """Every syllable of the lyrics with text left after cleaning, in time order, with the times the viewers use
    (`lyrics.timeline`: a syllable without its own time gets its share of the verse)."""
    language = str(lyrics_document.get("language") or "")
    syllables: list[Syllable] = []
    for line in build_lyric_lines(lyrics_document):
        for timed in line.syllables:
            text = clean_syllable(timed.text, language)
            if text:
                syllables.extend(split_syllable(Syllable(text, timed.start, timed.end), language))
    syllables.sort(key=lambda syllable: syllable.start)
    return syllables


def sung_pitch(pitch: int) -> int:
    """The pitch moved by whole octaves into the voice's range."""
    while pitch < LOWEST_PITCH:
        pitch += OCTAVE
    while pitch > HIGHEST_PITCH:
        pitch -= OCTAVE
    return pitch


def overlap_seconds(first_start: float, first_end: float, second_start: float, second_end: float) -> float:
    return max(0.0, min(first_end, second_end) - max(first_start, second_start))


def syllable_segments(syllable: Syllable, notes: list[dict]) -> list[list]:
    """[start, end, pitch] of the pitches under a syllable: the overlapping notes clipped to it, the same pitch in a row
    joined and a piece shorter than MIN_SEGMENT_SECONDS absorbed by the piece before it."""
    overlapping = sorted((note for note in notes if overlap_seconds(note["start"], note["end"], syllable.start,
                                                                    syllable.end) > 0),
                         key=lambda note: note["start"])
    segments: list[list] = []
    for note in overlapping:
        start, end = max(note["start"], syllable.start), min(note["end"], syllable.end)
        if segments and segments[-1][2] == note["pitch"]:
            segments[-1][1] = max(segments[-1][1], end)
        else:
            segments.append([start, end, int(note["pitch"])])
    merged: list[list] = []
    for segment in segments:
        if merged and segment[1] - segment[0] < MIN_SEGMENT_SECONDS:
            merged[-1][1] = max(merged[-1][1], segment[1])
        else:
            merged.append(segment)
    return merged


def chain_segments(segments: list[list], syllable_start: float) -> list[list]:
    """The pieces one after the other from the syllable's start: each starts where the one before it ends, and a piece
    left shorter than MIN_SUNG_SECONDS (overlapping notes) joins the one before it."""
    chained: list[list] = []
    for start, end, pitch in segments:
        start = chained[-1][1] if chained else syllable_start
        if chained and end - start < MIN_SUNG_SECONDS:
            chained[-1][1] = max(chained[-1][1], end)
        else:
            chained.append([start, end, pitch])
    return chained


def nearest_pitch(syllable: Syllable, notes: list[dict]) -> int:
    center = (syllable.start + syllable.end) / 2
    return int(min(notes, key=lambda note: abs((note["start"] + note["end"]) / 2 - center))["pitch"])


def restore_lead_syllables(notes: list[SungNote], syllables: list[Syllable]) -> list[SungNote]:
    """A held note (`+`) whose syllable lost its first note to an overlap sings the syllable itself."""
    restored: list[SungNote] = []
    for note in notes:
        if note.is_melisma and (not restored or restored[-1].syllable != note.syllable):
            note = SungNote(note.start, note.end, note.pitch, syllables[note.syllable].text, note.syllable)
        restored.append(note)
    return restored


def build_sung_score(syllables: list[Syllable], notes: list[dict]) -> SungScore:
    """The sung score of `syllables` (in time order) over the lead vocals `notes` (`pitch`, `start`, `end` in seconds).
    Without notes there is nothing to take pitches from: an empty score."""
    notes = [note for note in notes if note["end"] - note["start"] >= MIN_NOTE_SECONDS]
    if not notes or not syllables:
        return SungScore((), len(syllables), 0, len(notes), 0)
    sung: list[SungNote] = []
    nearest = 0
    for index, syllable in enumerate(syllables):
        following = syllables[index + 1].start if index + 1 < len(syllables) else None
        segments = syllable_segments(syllable, notes)
        if not segments:
            nearest += 1
            segments = [[syllable.start, syllable.end, nearest_pitch(syllable, notes)]]
        segments = chain_segments(segments, syllable.start)
        last = segments[-1]
        gap = None if following is None else following - syllable.end
        last[1] = following if gap is not None and 0 <= gap < MAX_GAP_SECONDS else max(last[1], syllable.end)
        for position, (start, end, pitch) in enumerate(segments):
            sung.append(SungNote(start, max(end, start + MIN_SUNG_SECONDS), pitch,
                                 syllable.text if position == 0 else MELISMA_LYRIC, index))
    sung = [note if following is None or note.end <= following.start
            else SungNote(note.start, following.start, note.pitch, note.lyric, note.syllable)
            for note, following in zip(sung, [*sung[1:], None], strict=True)]
    sung = restore_lead_syllables([note for note in sung if note.end > note.start], syllables)
    shifted = [SungNote(note.start, note.end, sung_pitch(note.pitch), note.lyric, note.syllable) for note in sung]
    dropped = sum(1 for note in notes if not any(overlap_seconds(note["start"], note["end"], syllable.start,
                                                                 syllable.end) > 0 for syllable in syllables))
    return SungScore(tuple(shifted), len(syllables), nearest, dropped,
                     sum(1 for before, after in zip(sung, shifted, strict=True) if before.pitch != after.pitch))
