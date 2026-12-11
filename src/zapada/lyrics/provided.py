"""Lyrics chosen by the user (COMP-16) turned into a document: the part without WhisperX of aligning a given text with
the vocal.

The engine (`engines/lyrics/transcribe_lyrics.py`) builds the windows with `alignment_segments`, aligns them with
the language's alignment model (without transcribing) and returns the words with timing; here they are grouped into
the verses the user gave and the `lyrics.json` document is written. Without an alignment model for the language,
timed lyrics go by verses with the timings they came with. It only uses the standard library.
"""
from __future__ import annotations

from zapada.errors import CodedError
from zapada.lyrics.document import (
    ALIGNMENT_VERSE,
    ALIGNMENT_WORD,
    LyricsHeader,
    build_word_entry,
    fill_verse_syllables,
    first_known,
    last_known,
    untimed_words,
)
from zapada.lyrics.sources import ProvidedLyrics
from zapada.lyrics.verses import split_into_verses

# Timed lyrics are aligned verse by verse in their window (up to the next verse); the last one, up to this duration.
LAST_LINE_WINDOW_SECONDS = 10.0
MIN_WINDOW_SECONDS = 0.5
# Around a verse that is realigned (the engine enlarges it so as not to cut a word that moved).
REALIGN_PADDING_SECONDS = 1.0


def alignment_segments(provided: ProvidedLyrics, duration: float) -> list[dict]:
    """Windows for `whisperx.align`: with timing, one segment per verse from its mark to the next verse's (the last one,
    up to LAST_LINE_WINDOW_SECONDS or the end of the vocal); without timing, a single segment with the whole text over
    the whole vocal."""
    if not provided.is_synced:
        return [{"text": " ".join(line.text for line in provided.lines), "start": 0.0, "end": duration}]
    segments = []
    for index, line in enumerate(provided.lines):
        start = min(line.start, max(duration - MIN_WINDOW_SECONDS, 0.0))
        following = provided.lines[index
                                   + 1].start if index + 1 < len(provided.lines) else start + LAST_LINE_WINDOW_SECONDS
        end = min(max(following, start + MIN_WINDOW_SECONDS), duration)
        segments.append({"text": line.text, "start": start, "end": end})
    return segments


def group_words_by_line(words: list[dict], line_texts: list[str]) -> list[list[dict]] | None:
    """Spreads the aligned words over the user's verses according to how many words each one has; None if the counts do
    not match (the engine lost or split a word), so the caller cuts the verses on its own."""
    counts = [len(text.split()) for text in line_texts]
    if sum(counts) != len(words):
        return None
    groups, cursor = [], 0
    for count in counts:
        groups.append(words[cursor:cursor + count])
        cursor += count
    return groups


def build_verse_entry(verse_words: list[dict], language: str) -> dict:
    """A verse with its words and syllables. Without any known time, the verse has none (the viewer fills it in)."""
    entries = [build_word_entry(word, language) for word in verse_words]
    fill_verse_syllables(entries)
    return {"start": first_known([word["start"] for word in entries]),
            "end": last_known([word["end"] for word in entries]), "words": entries}


def build_provided_document(provided: ProvidedLyrics, words: list[dict], header: LyricsHeader,
                            align_model: str) -> dict:
    """Per-word document of the chosen lyrics: one verse per user line if the aligned words match the text; otherwise,
    the verses cut by pauses and punctuation, like Whisper's lyrics."""
    groups = group_words_by_line(words, [line.text for line in provided.lines])
    if groups is None:
        groups = split_into_verses(words)
    verses = [build_verse_entry(group, header.language) for group in groups if group]
    return {**header.to_payload(ALIGNMENT_WORD, align_model), "verses": verses}


def build_provided_verse_document(provided: ProvidedLyrics, header: LyricsHeader) -> dict:
    """Per-verse document of timed lyrics, for a language without a free alignment model: each verse goes from its
    mark to the next one and its words stay without time. Untimed lyrics cannot be put in such a language
    (`lyrics-text-needs-timing`)."""
    if not provided.is_synced:
        raise CodedError("lyrics-text-needs-timing", language=header.language)
    verses = []
    for index, line in enumerate(provided.lines):
        following = provided.lines[index + 1].start if index + 1 < len(provided.lines) else None
        end = following if following is not None else min(line.start + LAST_LINE_WINDOW_SECONDS,
                                                          header.duration_seconds)
        entries = [build_word_entry(word, header.language) for word in untimed_words(line.text)]
        verses.append({"start": round(line.start, 3), "end": round(max(end, line.start), 3), "words": entries})
    return {**header.to_payload(ALIGNMENT_VERSE, None), "verses": verses}
