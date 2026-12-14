"""Verses of the lyrics from the words with timing: it is split at strong punctuation (end of phrase) and at real
pauses, and a long verse is split at its longest pause. A word is never cut."""
from __future__ import annotations

STRONG_PUNCTUATION = (".", "!", "?", "…")
CLOSING_MARKS = ('"', "”", "»", ")", "'")
PAUSE_SECONDS = 1.0         # pause between words that splits a verse even without punctuation
MAX_WORDS_PER_VERSE = 12    # maximum length of a verse; longer, it is split at the longest pause
SHORT_VERSE_MAX_WORDS = 2   # a verse of up to 2 words without closing punctuation is not left alone (see merge)
STANDALONE_GAP_SECONDS = 3.0  # pause from which a short verse is left alone (or marks the end of a stanza)


def ends_sentence(word: dict) -> bool:
    """The word ends a phrase according to the punctuation Whisper returned (skipping quotes and parentheses)."""
    text = str(word.get("text", "")).rstrip("".join(CLOSING_MARKS))
    return text.endswith(STRONG_PUNCTUATION)


def gap_before(previous: dict, word: dict) -> float | None:
    """Seconds between the end of a word and the start of the next; None if any time is missing."""
    if previous.get("end") is None or word.get("start") is None:
        return None
    # rounded: floating-point noise must not pick a nonexistent pause
    return round(word["start"] - previous["end"], 6)


def split_sentences_and_pauses(words: list[dict], pause_seconds: float) -> list[list[dict]]:
    """First cut: after each end of phrase and at each real pause of at least `pause_seconds`."""
    verses: list[list[dict]] = []
    for word in words:
        if verses:
            previous = verses[-1][-1]
            gap = gap_before(previous, word)
            is_pause = gap is not None and gap >= pause_seconds
            if not (ends_sentence(previous) or is_pause):
                verses[-1].append(word)
                continue
        verses.append([word])
    return verses


def split_long_verse(verse: list[dict], max_words: int) -> list[list[dict]]:
    """Splits a verse of more than `max_words` at its longest pause (the closest to the middle if there is a tie),
    recursively."""
    if len(verse) <= max_words:
        return [verse]
    middle = len(verse) / 2
    best_index = None
    best_key = None
    for index in range(1, len(verse)):
        gap = gap_before(verse[index - 1], verse[index])
        # without timings there is no pause: the most central position is chosen
        key = (gap if gap is not None else -1.0, -abs(index - middle))
        if best_key is None or key > best_key:
            best_index, best_key = index, key
    return split_long_verse(verse[:best_index], max_words) + split_long_verse(verse[best_index:], max_words)


def is_unclosed_short_verse(verse: list[dict]) -> bool:
    """A verse of few words that does not end in strong punctuation (a stray "Cuando", not an "¡Ajá!")."""
    return len(verse) <= SHORT_VERSE_MAX_WORDS and not ends_sentence(verse[-1])


def merge_short_verses(verses: list[list[dict]], max_words: int,
                       standalone_gap: float = STANDALONE_GAP_SECONDS) -> list[list[dict]]:
    """Merges each short verse without a closing into the next one if the pause between them is smaller than
    `standalone_gap`; otherwise into the previous one if the pause before it is smaller (it is the last of a stanza). It
    is left alone if neither pause is smaller."""
    merged: list[list[dict]] = []
    pending: list[dict] = []
    for index, verse in enumerate(verses):
        current = pending + verse
        pending = []
        if is_unclosed_short_verse(verse) and index + 1 < len(verses):
            gap_next = gap_before(verse[-1], verses[index + 1][0])
            if gap_next is not None and gap_next < standalone_gap:
                pending = current
                continue
        if is_unclosed_short_verse(verse) and merged:
            gap_previous = gap_before(merged[-1][-1], current[0])
            if gap_previous is not None and gap_previous < standalone_gap:
                merged[-1:] = split_long_verse(merged[-1] + current, max_words)
                continue
        merged.extend(split_long_verse(current, max_words))
    return merged


def split_into_verses(words: list[dict], pause_seconds: float = PAUSE_SECONDS,
                      max_words: int = MAX_WORDS_PER_VERSE) -> list[list[dict]]:
    """Verses from a list of words (dicts with text, start and end): by phrase and real pause, by length, and the short
    ones without a closing are merged into a neighbor (merge_short_verses)."""
    verses: list[list[dict]] = []
    for verse in split_sentences_and_pauses(words, pause_seconds):
        verses.extend(split_long_verse(verse, max_words))
    return merge_short_verses(verses, max_words)
