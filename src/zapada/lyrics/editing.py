"""Correct the lyrics by hand: change a verse's text, move its time or a word's, merge and split verses,
with undo. It works on the `lyrics.json` document (docs/formats.md, "Lyrics") without Qt or WhisperX.

A verse's new text keeps the timing of its words if it has the same ones; otherwise it spreads them over the
verse's span by letter count and marks the verse `needs_realign`, until the engine aligns it with the vocal
(`realign_window` and `apply_realigned_words`). Each change marks the document `is_edited`: the `lyrics` stage
asks before overwriting it. The first time a verse's text is changed it keeps what was transcribed (`transcribed`),
so the verse can go back to it (`restore_transcribed`).
"""
from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from zapada.lyrics.document import (
    fill_verse_syllables,
    first_known,
    last_known,
    read_lyrics_document,
    write_lyrics_document,
)
from zapada.lyrics.provided import REALIGN_PADDING_SECONDS, build_verse_entry
from zapada.lyrics.timeline import LyricLine

MIN_VERSE_SECONDS = 0.2
MIN_WORD_SECONDS = 0.05
UNTIMED_VERSE_SECONDS = 3.0
MAX_UNDO_STEPS = 200
TRANSCRIBED_KEY = "transcribed"


def verse_text(verse: dict) -> str:
    """The verse's text: its words with a space."""
    return " ".join(str(word["text"]) for word in verse.get("words", []))


def transcribed_snapshot(verse: dict) -> dict:
    """The verse as the engine wrote it (span and words), the copy `restore_transcribed` goes back to."""
    return copy.deepcopy({"start": verse.get("start"), "end": verse.get("end"), "words": verse.get("words", [])})


@dataclass(frozen=True)
class LineWords:
    """The words a shown line stands for: from word `first_word` of verse `first_verse` to word `last_word` of verse
    `last_verse`, both included. A shown line is part of a verse, a whole one or several joined."""

    first_verse: int
    first_word: int
    last_verse: int
    last_word: int


def locate_line_words(document: dict, line: LyricLine) -> LineWords | None:
    """Where in `lyrics.json` the words of a shown line are: the run of words with the same texts that starts closest
    to the line's start. None if the document no longer has them (it changed after the line was drawn)."""
    texts: list[str] = []
    for syllable in line.syllables:
        if syllable.is_word_start or not texts:
            texts.append(syllable.text)
        else:
            texts[-1] += syllable.text
    flat = [(verse_index, word_index, str(word["text"]), word.get("start"))
            for verse_index, verse in enumerate(document.get("verses", []))
            for word_index, word in enumerate(verse.get("words", []))]
    best, best_distance = None, None
    for position in range(len(flat) - len(texts) + 1):
        if [entry[2] for entry in flat[position:position + len(texts)]] != texts:
            continue
        start = flat[position][3]
        distance = abs(start - line.start) if start is not None else float("inf")
        if best is None or distance < best_distance:
            best, best_distance = position, distance
    if best is None:
        return None
    first, last = flat[best], flat[best + len(texts) - 1]
    return LineWords(first[0], first[1], last[0], last[1])


def map_verse_times(verse: dict, convert: Callable[[float], float]) -> None:
    """Applies `convert` to every known time of the verse, its words and its syllables."""
    def convert_key(entry: dict, key: str) -> None:
        if entry.get(key) is not None:
            entry[key] = round(convert(entry[key]), 3)

    for key in ("start", "end"):
        convert_key(verse, key)
    for word in verse.get("words", []):
        for key in ("start", "end"):
            convert_key(word, key)
        for syllable in word.get("syllables", []):
            for key in ("start", "end"):
                convert_key(syllable, key)


def linear_map(old_start: float, old_end: float, new_start: float, new_end: float) -> Callable[[float], float]:
    """The function that maps the old span to the new one, proportionally; with an empty old span, it only shifts."""
    old_length = old_end - old_start
    if old_length <= 0:
        return lambda seconds: seconds - old_start + new_start
    scale = (new_end - new_start) / old_length
    return lambda seconds: new_start + (seconds - old_start) * scale


def refresh_verse_span(verse: dict) -> None:
    """The verse goes from the first to the last word with a time."""
    words = verse.get("words", [])
    start = first_known([word.get("start") for word in words])
    end = last_known([word.get("end") for word in words])
    if start is not None and end is not None:
        verse["start"], verse["end"] = start, end


class LyricsEditSession:
    """The document being edited and its undo stack: each operation saves the previous document."""

    def __init__(self, document: dict) -> None:
        self.document = copy.deepcopy(document)
        self._undo: list[dict] = []

    @property
    def language(self) -> str:
        return str(self.document.get("language") or "")

    @property
    def verses(self) -> list[dict]:
        return self.document["verses"]

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def is_edited(self) -> bool:
        return self.document.get("is_edited") is True

    def _remember(self) -> None:
        self._undo.append(copy.deepcopy(self.document))
        del self._undo[:-MAX_UNDO_STEPS]

    def _finish(self) -> None:
        self.document["is_edited"] = True

    def undo(self) -> bool:
        if not self._undo:
            return False
        self.document = self._undo.pop()
        return True

    def replace_document(self, document: dict) -> None:
        """Takes a new document (the one the engine left when realigning), with the previous one for undo."""
        self._remember()
        self.document = copy.deepcopy(document)
        self._finish()

    def verse_span(self, index: int) -> tuple[float, float]:
        """Start and end of the verse; one without a time takes the end of the previous one and lasts
        UNTIMED_VERSE_SECONDS."""
        verse = self.verses[index]
        previous_end = self.verses[index - 1].get("end") if index else None
        start = verse["start"] if verse.get("start") is not None else (previous_end or 0.0)
        end = verse["end"] if verse.get("end") is not None else start + UNTIMED_VERSE_SECONDS
        return start, max(end, start)

    def set_verse_text(self, index: int, text: str) -> bool:
        """Changes the verse's text; with empty text it deletes it. False if nothing changed."""
        tokens = text.split()
        verse = self.verses[index]
        if tokens == [str(word["text"]) for word in verse.get("words", [])]:
            return False
        self._remember()
        if not tokens:
            del self.verses[index]
            self._finish()
            return True
        start, end = self.verse_span(index)
        words = self._words_for_text(tokens, verse.get("words", []), start, end)
        self.verses[index] = {"start": start, "end": end, "words": words, "needs_realign": True,
                              TRANSCRIBED_KEY: verse.get(TRANSCRIBED_KEY) or transcribed_snapshot(verse)}
        self._finish()
        return True

    def has_transcribed(self, index: int) -> bool:
        """Whether the verse's text was changed and the transcribed one is still kept."""
        return TRANSCRIBED_KEY in self.verses[index]

    def restore_transcribed(self, index: int) -> bool:
        """Puts back the verse as it was transcribed (text, words and times). False if its text was never changed."""
        if not self.has_transcribed(index):
            return False
        self._remember()
        self.verses[index] = copy.deepcopy(self.verses[index][TRANSCRIBED_KEY])
        self._finish()
        return True

    def _words_for_text(self, tokens: list[str], old_words: list[dict], start: float, end: float) -> list[dict]:
        """Words for the new text: with as many words as before, those that did not change keep their timing; if
        not, they are spread over the span by letter count."""
        if len(tokens) == len(old_words):
            return [word if word["text"] == token else self._retimed_word(token, word["start"], word["end"])
                    for word, token in zip(old_words, tokens, strict=True)]
        return self._spread_words(tokens, start, end)

    def set_line_text(self, location: LineWords, text: str) -> int | None:
        """Changes the text of the words of a shown line (see `LineWords`), joining the verses it spans, and marks
        the verse `needs_realign`. Returns the index of the verse that now holds it, None if nothing changed (same
        text or empty)."""
        tokens = text.split()
        first, last = location.first_verse, location.last_verse
        before = sum(len(verse.get("words", [])) for verse in self.verses[first:last]) + location.last_word + 1
        old_words = [word for verse in self.verses[first:last + 1] for word in verse.get("words", [])][
            location.first_word:before]
        if not tokens or tokens == [str(word["text"]) for word in old_words]:
            return None
        steps = len(self._undo)
        for _ in range(last - first):
            self.merge_with_next(first)
        del self._undo[steps + 1:]
        if len(self._undo) == steps:
            self._remember()
        verse = self.verses[first]
        words = verse["words"]
        start, end = self.verse_span(first)
        known_starts = [word["start"] for word in old_words if word.get("start") is not None]
        known_ends = [word["end"] for word in old_words if word.get("end") is not None]
        new_words = self._words_for_text(tokens, old_words, min(known_starts, default=start),
                                         max(known_ends, default=end))
        transcribed = verse.get(TRANSCRIBED_KEY) or transcribed_snapshot(verse)
        verse["words"] = words[:location.first_word] + new_words + words[before:]
        verse["needs_realign"] = True
        verse[TRANSCRIBED_KEY] = transcribed
        refresh_verse_span(verse)
        self._finish()
        return first

    def _retimed_word(self, text: str, start: float | None, end: float | None) -> dict:
        return build_verse_entry([{"text": text, "start": start, "end": end, "score": None, "chars": []}],
                                            self.language)["words"][0]

    def _spread_words(self, tokens: list[str], start: float, end: float) -> list[dict]:
        total = sum(len(token) for token in tokens)
        words, cursor = [], 0
        for token in tokens:
            word_start = start + (end - start) * cursor / total
            cursor += len(token)
            words.append({"text": token, "start": round(word_start, 3),
                          "end": round(start + (end - start) * cursor / total, 3), "score": None, "chars": []})
        return build_verse_entry(words, self.language)["words"]

    def move_verse(self, index: int, new_start: float) -> bool:
        """Shifts the whole verse (words and syllables) so it starts at `new_start`; never before 0."""
        start, end = self.verse_span(index)
        new_start = max(new_start, 0.0)
        if abs(new_start - start) < 1e-6:
            return False
        self._remember()
        self._set_span(index, new_start, new_start + (end - start))
        self._finish()
        return True

    def resize_verse(self, index: int, new_start: float, new_end: float) -> bool:
        """Moves the verse to another span, stretching its words proportionally (at least MIN_VERSE_SECONDS)."""
        start, end = self.verse_span(index)
        new_start = max(new_start, 0.0)
        new_end = max(new_end, new_start + MIN_VERSE_SECONDS)
        if abs(new_start - start) < 1e-6 and abs(new_end - end) < 1e-6:
            return False
        self._remember()
        self._set_span(index, new_start, new_end)
        self._finish()
        return True

    def _set_span(self, index: int, new_start: float, new_end: float) -> None:
        verse = self.verses[index]
        start, end = self.verse_span(index)
        if verse.get("start") is None or verse.get("end") is None:
            verse["start"], verse["end"] = start, end
        map_verse_times(verse, linear_map(start, end, new_start, new_end))

    def move_word(self, verse_index: int, word_index: int, new_start: float, new_end: float | None = None) -> bool:
        """Moves a word to another span (without `new_end`, it keeps its duration); its syllables are spread
        proportionally and the verse adjusts to its words. A word without a time takes its verse's span."""
        verse = self.verses[verse_index]
        word = verse["words"][word_index]
        verse_start, verse_end = self.verse_span(verse_index)
        old_start = word["start"] if word.get("start") is not None else verse_start
        old_end = word["end"] if word.get("end") is not None else verse_end
        new_start = max(new_start, 0.0)
        new_end = max(new_start + (old_end - old_start) if new_end is None else new_end, new_start + MIN_WORD_SECONDS)
        if abs(new_start - old_start) < 1e-6 and abs(new_end - old_end) < 1e-6:
            return False
        self._remember()
        convert = linear_map(old_start, old_end, new_start, new_end)
        for syllable in word.get("syllables", []):
            for key in ("start", "end"):
                if syllable.get(key) is not None:
                    syllable[key] = round(convert(syllable[key]), 3)
        word["start"], word["end"] = round(new_start, 3), round(new_end, 3)
        fill_verse_syllables(verse["words"])
        refresh_verse_span(verse)
        self._finish()
        return True

    def merge_with_next(self, index: int) -> bool:
        """Merges the verse with the next one into a single one."""
        if index + 1 >= len(self.verses):
            return False
        self._remember()
        first, second = self.verses[index], self.verses[index + 1]
        merged = {"start": first.get("start"),
                  "end": second.get("end") if second.get("end") is not None else first.get("end"),
                  "words": first["words"] + second["words"]}
        if first.get("needs_realign") or second.get("needs_realign"):
            merged["needs_realign"] = True
        if TRANSCRIBED_KEY in first or TRANSCRIBED_KEY in second:
            before, after = (verse.get(TRANSCRIBED_KEY) or transcribed_snapshot(verse) for verse in (first, second))
            merged[TRANSCRIBED_KEY] = {"start": before["start"], "end": after["end"],
                                       "words": before["words"] + after["words"]}
        self.verses[index:index + 2] = [merged]
        self._finish()
        return True

    def split_verse(self, index: int, word_index: int) -> bool:
        """Splits the verse before the word `word_index` (between 1 and the last). The two parts no longer keep the
        transcribed text: it cannot be shared between them."""
        words = self.verses[index].get("words", [])
        if not 0 < word_index < len(words):
            return False
        self._remember()
        verse = self.verses[index]
        first_words, second_words = words[:word_index], words[word_index:]
        first = {"start": verse.get("start"), "end": first_words[-1].get("end"), "words": first_words}
        second = {"start": second_words[0].get("start"), "end": verse.get("end"), "words": second_words}
        for part in (first, second):
            if verse.get("needs_realign"):
                part["needs_realign"] = True
        self.verses[index:index + 1] = [first, second]
        self._finish()
        return True

    def realign_window(self, index: int) -> tuple[str, float, float]:
        """The verse's text and the vocal window (with room around it) where the engine aligns it again."""
        start, end = self.verse_span(index)
        duration = float(self.document.get("duration_seconds") or end + REALIGN_PADDING_SECONDS)
        return (verse_text(self.verses[index]), max(start - REALIGN_PADDING_SECONDS, 0.0),
                min(end + REALIGN_PADDING_SECONDS, duration))

    def apply_realigned_words(self, index: int, words: list[dict]) -> bool:
        """Puts into the verse the words the engine aligned (text, start, end, score, chars). If none was left with a
        time, the verse keeps its own."""
        entry = build_verse_entry(words, self.language)
        if not entry["words"]:
            return False
        self._remember()
        if entry["start"] is None or entry["end"] is None:
            entry["start"], entry["end"] = self.verse_span(index)
        if TRANSCRIBED_KEY in self.verses[index]:
            entry[TRANSCRIBED_KEY] = self.verses[index][TRANSCRIBED_KEY]
        self.verses[index] = entry
        self._finish()
        return True


def has_pending_realign(document: dict) -> bool:
    """Whether any verse changed text and has not been aligned with the vocal yet."""
    return any(verse.get("needs_realign") for verse in document.get("verses", []))


def save_line_text(lyrics_file: Path, line: LyricLine, text: str) -> bool:
    """Corrects a shown line in `lyrics.json` (the viewers' in-place editing): the verse is marked `needs_realign`
    and the file keeps the correction (`is_edited`). False if nothing changed or the line is no longer in the file."""
    document = read_lyrics_document(lyrics_file)
    if document is None:
        return False
    location = locate_line_words(document, line)
    if location is None:
        return False
    session = LyricsEditSession(document)
    if session.set_line_text(location, text) is None:
        return False
    write_lyrics_document(lyrics_file, session.document)
    return True
