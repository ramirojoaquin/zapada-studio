"""The work's lyrics (`lyrics.json`, docs/formats.md) ready for the karaoke and voice viewers (LYR-06, VIS-17): verses
with syllables that always have a start and an end.

`lyrics.json` can carry `null` times: lyrics by verses (`alignment: verse`) have no time per word, and a word or a
verse can be left with none. Here they are completed like this:

- a verse without a time takes the end of the previous verse and the start of the next one (or 0 and
  `UNTIMED_LINE_SECONDS`);
- the syllables without a time in a stretch share, by letter count, the span between the previous syllable with a
  time (or the start of the verse) and the next one (or the end of the verse);
- a syllable without an end lasts until the next one, at most `FILL_MAX_SECONDS` (the `lyrics.json` rule).

Then a single rule builds the lines that are shown (karaoke, voice viewer, multitrack and video export all read
through `build_lyric_lines`): it merges tiny verses with their neighbor and splits lines that are too long
(docs/formats.md, "Lyrics"). `lyrics.json` is not touched.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path

from zapada.errors import CodedError
from zapada.lyrics.document import FILL_MAX_SECONDS

UNTIMED_LINE_SECONDS = 3.0
MIN_SYLLABLE_SECONDS = 0.05
# Line rule (docs/formats.md): a verse of up to TINY_LINE_WORDS words or shorter than TINY_LINE_SECONDS is merged with
# its neighbor if the gap is smaller than JOIN_GAP_SECONDS; a line of more than LONG_LINE_WORDS words, or longer than
# LONG_LINE_SECONDS with at least LONG_LINE_MIN_WORDS_BY_TIME words, is split.
TINY_LINE_WORDS = 2
TINY_LINE_SECONDS = 0.6
JOIN_GAP_SECONDS = 0.35
LONG_LINE_WORDS = 9
LONG_LINE_SECONDS = 4.5
LONG_LINE_MIN_WORDS_BY_TIME = 6
MIN_PIECE_WORDS = 2
STRONG_PUNCTUATION = ".!?…"
SOFT_PUNCTUATION = ",;:" + STRONG_PUNCTUATION
CLOSING_CHARACTERS = "\"'”’»)]"


@dataclass(frozen=True)
class TimedSyllable:
    """A syllable with its time. `is_word_start` says whether it starts a word (it has a space before it, except at the
    start of the verse); `is_interpolated`, whether its time did not come from the alignment."""

    text: str
    start: float
    end: float
    is_word_start: bool
    is_interpolated: bool


@dataclass(frozen=True)
class LyricLine:
    start: float
    end: float
    syllables: tuple[TimedSyllable, ...]

    @property
    def text(self) -> str:
        return "".join((" " if syllable.is_word_start and index else "") + syllable.text
                       for index, syllable in enumerate(self.syllables))


def _ends_with(text: str, marks: str) -> bool:
    return text.rstrip(CLOSING_CHARACTERS)[-1:] in marks and bool(text.rstrip(CLOSING_CHARACTERS))


def _word_count(line: LyricLine) -> int:
    return sum(1 for syllable in line.syllables if syllable.is_word_start)


def _is_tiny(line: LyricLine) -> bool:
    return _word_count(line) <= TINY_LINE_WORDS or line.end - line.start < TINY_LINE_SECONDS


def _join(first: LyricLine, second: LyricLine) -> LyricLine:
    syllables = (*first.syllables, replace(second.syllables[0], is_word_start=True), *second.syllables[1:])
    return LyricLine(first.start, max(first.end, second.end), syllables)


def _merge_tiny_lines(lines: list[LyricLine]) -> list[LyricLine]:
    """Merges each tiny verse with the neighbor it has the smaller gap to (if smaller than `JOIN_GAP_SECONDS`). It does
    not cross a sentence end: a verse that ends in a period is not merged with the next, nor is one merged with a
    previous one that ended in a period."""
    lines = list(lines)
    index = 0
    while index < len(lines):
        line = lines[index]
        if not _is_tiny(line):
            index += 1
            continue
        previous = lines[index - 1] if index else None
        following = lines[index + 1] if index + 1 < len(lines) else None
        is_previous_open = previous is not None and not _ends_with(previous.text, STRONG_PUNCTUATION)
        gap_before = line.start - previous.end if is_previous_open else None
        is_line_open = following is not None and not _ends_with(line.text, STRONG_PUNCTUATION)
        gap_after = following.start - line.end if is_line_open else None
        options = [(gap, side) for gap, side in ((gap_before, "before"), (gap_after, "after"))
                   if gap is not None and gap < JOIN_GAP_SECONDS]
        if not options:
            index += 1
            continue
        _, side = min(options)
        if side == "before":
            lines[index - 1:index + 1] = [_join(previous, line)]
            index -= 1
        else:
            lines[index:index + 2] = [_join(line, following)]
    return lines


def _is_too_long(line: LyricLine) -> bool:
    words = _word_count(line)
    return words > LONG_LINE_WORDS or (words >= LONG_LINE_MIN_WORDS_BY_TIME and line.end - line.start
                                       > LONG_LINE_SECONDS)


def _split_index(line: LyricLine) -> int | None:
    """Where to cut a long line (index of the first syllable of the second half): at the most central comma or period
    if it leaves `MIN_PIECE_WORDS` words on each side; otherwise, at the biggest gap between words that leaves at
    least a third of the words on each side (the most central one if they tie)."""
    starts = [index for index, syllable in enumerate(line.syllables) if syllable.is_word_start and index]
    words_before = {index: sum(1 for syllable in line.syllables[:index] if syllable.is_word_start) for index in starts}
    total = _word_count(line)
    centre = total / 2
    commas = [index for index in starts if _ends_with(line.syllables[index - 1].text, SOFT_PUNCTUATION)
              and MIN_PIECE_WORDS <= words_before[index] <= total - MIN_PIECE_WORDS]
    if commas:
        return min(commas, key=lambda index: abs(words_before[index] - centre))
    smallest_side = max(MIN_PIECE_WORDS, -(-total // 3))
    candidates = [index for index in starts if smallest_side <= words_before[index] <= total - smallest_side]
    if not candidates:
        return None
    return max(candidates, key=lambda index: (line.syllables[index].start - line.syllables[index - 1].end,
                                              -abs(words_before[index] - centre)))


def _split_long_line(line: LyricLine) -> list[LyricLine]:
    if not _is_too_long(line):
        return [line]
    cut = _split_index(line)
    if cut is None:
        return [line]
    first, second = line.syllables[:cut], line.syllables[cut:]
    return _split_long_line(LyricLine(line.start, max(first[-1].end, line.start), first)) \
        + _split_long_line(LyricLine(second[0].start, line.end, second))


def arrange_lines(lines: list[LyricLine]) -> list[LyricLine]:
    """The single rule for the lines to show: tiny verses are merged first, then the long ones are split."""
    return [piece for line in _merge_tiny_lines(lines) for piece in _split_long_line(line)]


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _raw_syllables(verse: dict) -> list[dict]:
    """The verse's syllables with their word marked (those that have text)."""
    syllables = []
    for word in verse.get("words", []):
        for index, syllable in enumerate(word.get("syllables", [])):
            text = str(syllable.get("text", ""))
            if text:
                syllables.append({"text": text, "start": _number(syllable.get("start")),
                                  "end": _number(syllable.get("end")), "is_word_start": index == 0,
                                  "is_interpolated": bool(syllable.get("interpolated"))
                                  or syllable.get("start") is None})
    return syllables


def _line_span(verse: dict, syllables: list[dict]) -> tuple[float | None, float | None]:
    starts = [syllable["start"] for syllable in syllables if syllable["start"] is not None]
    ends = [syllable["end"] for syllable in syllables if syllable["end"] is not None]
    start = _number(verse.get("start"))
    end = _number(verse.get("end"))
    start = start if start is not None else (min(starts) if starts else None)
    end = end if end is not None else (max(ends) if ends else None)
    return start, end


def _fill_untimed_runs(syllables: list[dict], line_start: float, line_end: float) -> None:
    """Spreads by letters the span of each stretch of syllables without a start among their neighbors with a time."""
    index = 0
    while index < len(syllables):
        if syllables[index]["start"] is not None:
            index += 1
            continue
        run_end = index
        while run_end < len(syllables) and syllables[run_end]["start"] is None:
            run_end += 1
        previous = syllables[index - 1] if index else None
        if previous is None:
            span_start = line_start
        else:
            span_start = previous["end"] if previous["end"] is not None else previous["start"]
        span_end = syllables[run_end]["start"] if run_end < len(syllables) else line_end
        span_end = max(span_end, span_start)
        letters = [len(syllable["text"]) for syllable in syllables[index:run_end]]
        total = sum(letters) or 1
        cursor = span_start
        for syllable, count in zip(syllables[index:run_end], letters, strict=False):
            length = (span_end - span_start) * count / total
            syllable["start"], syllable["end"] = cursor, cursor + length
            cursor += length
        index = run_end


def _close_ends(syllables: list[dict], line_end: float) -> None:
    for index, syllable in enumerate(syllables):
        start = syllable["start"]
        following = syllables[index + 1]["start"] if index + 1 < len(syllables) else None
        end = syllable["end"]
        if end is None or end <= start:
            end = min(following, start + FILL_MAX_SECONDS) if following is not None else max(line_end, start)
        syllable["end"] = max(end, start + MIN_SYLLABLE_SECONDS)


def build_lyric_lines(document: dict) -> list[LyricLine]:
    """The verses of `lyrics.json` with all their times completed, in start order. A verse without syllables is not
    shown."""
    verses = document.get("verses")
    if not isinstance(verses, list):
        raise ValueError("lyrics.json no tiene la lista verses")
    raw_lines = []
    for verse in verses:
        if not isinstance(verse, dict):
            raise ValueError("un verso de lyrics.json no es un objeto")
        syllables = _raw_syllables(verse)
        if syllables:
            raw_lines.append((*_line_span(verse, syllables), syllables))
    lines: list[LyricLine] = []
    for index, (start, end, syllables) in enumerate(raw_lines):
        previous_end = lines[-1].end if lines else 0.0
        following = next((line[0] for line in raw_lines[index + 1:] if line[0] is not None), None)
        if start is None:
            start = previous_end
        if end is None or end <= start:
            end = following if following is not None and following > start else start + UNTIMED_LINE_SECONDS
        _fill_untimed_runs(syllables, start, end)
        _close_ends(syllables, end)
        lines.append(LyricLine(start, max(end, syllables[-1]["end"]), tuple(
            TimedSyllable(syllable["text"], syllable["start"], syllable["end"], syllable["is_word_start"],
                          syllable["is_interpolated"]) for syllable in syllables)))
    return arrange_lines(sorted(lines, key=lambda line: line.start))


def read_lyric_lines(path: Path) -> list[LyricLine]:
    """The work's lyrics; an empty list if they have not been transcribed yet."""
    if not path.is_file():
        return []
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            raise ValueError("lyrics.json no es un objeto")
        return build_lyric_lines(document)
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise CodedError("lyrics-unreadable", str(error), path=str(path)) from error


def current_line_index(lines: list[LyricLine], seconds: float) -> int:
    """The last line that has already started (-1 before the first)."""
    current = -1
    for index, line in enumerate(lines):
        if line.start <= seconds:
            current = index
        else:
            break
    return current


def syllable_fill(syllable: TimedSyllable, seconds: float) -> float:
    """How much of the syllable has already been sung, from 0 to 1 (it is painted until its end, which is the next
    syllable or 1.5 s)."""
    if seconds <= syllable.start:
        return 0.0
    if seconds >= syllable.end:
        return 1.0
    return (seconds - syllable.start) / (syllable.end - syllable.start)
