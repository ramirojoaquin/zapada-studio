"""Chord sheet with the lyrics (COMP-14), without interface: places each chord of `analysis/chords.json` on the
syllable of the lyrics where it changes, builds the sections with the structure of `analysis/structure.json` and
writes the sheet as plain text and as ChordPro.

Placement follows a single rule:

- a chord that changes within a syllable goes on that syllable; if it falls in the gap between two, on the next
  one (a change just before the word, up to `CHANGE_TOLERANCE_SECONDS`, goes on its first syllable);
- two or more chords on the same syllable are written together over it (`C G`);
- the chord already sounding at the start of a verse (it changed before it) is written at the start of the verse,
  before those that change on the first syllable;
- a long stretch without lyrics (intro, solo, outro) is written as bars (`| C | Am | F G |`), the same as the
  whole work when it has no lyrics.

Chords are shown transposed (`semitones`, how much the audio is transposed), played with a capo (`capo`) and
written as names, degrees or both, simplified or not, as in the rest of the app.
"""
from __future__ import annotations

import bisect
import itertools
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from zapada.chords.document import ChordSegment, find_chord_at
from zapada.lyrics.timeline import LyricLine
from zapada.score.harmony import Key, find_key, roman_degree, simplified_symbol, spell_root, transpose_symbol
from zapada.structure.document import Section

CHANGE_TOLERANCE_SECONDS = 0.15
# A lyrics gap of at least this length, with chords, is written as bars.
INSTRUMENTAL_GAP_SECONDS = 4.0
BARS_PER_ROW = 4
FALLBACK_BAR_SECONDS = 2.0
CHORD_SEPARATOR = " "
DEGREE_SEPARATOR = " · "
CHORUS_LABEL = "chorus"
VERSE_LABEL = "verse"
BRIDGE_LABEL = "bridge"


@dataclass(frozen=True)
class PlacedChord:
    """The chords that change over a verse's lyrics, at `offset` (character of the verse text). The symbols are the
    audio's, not transposed."""

    offset: int
    symbols: tuple[str, ...]


@dataclass(frozen=True)
class SheetLine:
    """A line of the sheet: a verse with its chords above (`text` not empty) or a row of bars (`bars`, each bar with the
    symbols sounding in it)."""

    start: float
    end: float
    text: str = ""
    chords: tuple[PlacedChord, ...] = ()
    bars: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class SheetSection:
    """A section of the sheet; `section` is None when the work has no structure (a single untitled section)."""

    section: Section | None
    lines: tuple[SheetLine, ...]


@dataclass(frozen=True)
class ChordOptions:
    """How chords are written: transposition in semitones, capo, style (`names`, `degrees` or `both`) and whether they
    are reduced to their triad. `key` is the audio's key."""

    key: Key | None = None
    semitones: int = 0
    capo: int = 0
    style: str = "names"
    is_simplified: bool = False


def shift_key(key: Key | None, semitones: int) -> Key | None:
    """The same key `semitones` higher; None without a key."""
    if key is None or semitones % 12 == 0:
        return key
    return find_key(f"{spell_root(key.tonic_pitch_class() + semitones, None)} {key.mode}") or key


def chord_text(symbol: str, options: ChordOptions) -> str:
    """The chord as read on the sheet: transposed, with the capo shape and in the requested style. The degrees are the
    audio's: transposing or putting on a capo does not change them."""
    base = simplified_symbol(symbol, options.key) if options.is_simplified else symbol
    shape_key = shift_key(options.key, options.semitones - options.capo)
    name = transpose_symbol(base, options.semitones - options.capo, shape_key)
    if options.style == "names":
        return name
    degree = roman_degree(base, options.key)
    if options.style == "degrees":
        return degree
    return name if degree == base else f"{name}{DEGREE_SEPARATOR}{degree}"


def chords_text(symbols: Sequence[str], options: ChordOptions) -> str:
    return CHORD_SEPARATOR.join(chord_text(symbol, options) for symbol in symbols)


def key_text(options: ChordOptions, key_name: Callable[[Key], str] = Key.label) -> str:
    """The key it is played in (the audio's, transposed and with the capo on), written with `key_name`; empty without a
    key."""
    key = shift_key(options.key, options.semitones - options.capo)
    return "" if key is None else key_name(key)


def syllable_offsets(line: LyricLine) -> list[int]:
    """The character of `line.text` where each syllable starts."""
    offsets = []
    position = 0
    for index, syllable in enumerate(line.syllables):
        if syllable.is_word_start and index:
            position += 1
        offsets.append(position)
        position += len(syllable.text)
    return offsets


def syllable_index_at(line: LyricLine, seconds: float) -> int:
    """The syllable that carries a chord change at `seconds`: the one sounding or, in a gap, the next one; the last one
    if the change is after all of them."""
    for index, syllable in enumerate(line.syllables):
        if syllable.end > seconds:
            return index
    return len(line.syllables) - 1


def place_chords(line: LyricLine, chords: Sequence[ChordSegment], line_end: float) -> tuple[PlacedChord, ...]:
    """The chords over a verse's lyrics: those that change from `line.start - tolerance` to `line_end` go on their
    syllable; the one already sounding at the start that does not change on the first syllable goes at the start."""
    offsets = syllable_offsets(line)
    by_offset: dict[int, list[str]] = {}
    for chord in chords:
        if line.start - CHANGE_TOLERANCE_SECONDS <= chord.start < line_end:
            by_offset.setdefault(offsets[syllable_index_at(line, chord.start)], []).append(chord.symbol)
    active = find_chord_at(chords, line.start + CHANGE_TOLERANCE_SECONDS)
    if active is not None and active.start < line.start - CHANGE_TOLERANCE_SECONDS:
        by_offset.setdefault(0, []).insert(0, active.symbol)
    return tuple(PlacedChord(offset, tuple(symbols)) for offset, symbols in sorted(by_offset.items()))


def bar_symbols(chords: Sequence[ChordSegment], start: float, end: float) -> tuple[str, ...]:
    """The chords sounding in the bar [start, end): the one already sounding and those that change within, without
    consecutive repeats."""
    symbols: list[str] = []
    active = find_chord_at(chords, start)
    if active is not None:
        symbols.append(active.symbol)
    for chord in chords:
        if start < chord.start < end and (not symbols or symbols[-1] != chord.symbol):
            symbols.append(chord.symbol)
    return tuple(symbols)


def fixed_bar_starts(duration: float) -> list[float]:
    return [index * FALLBACK_BAR_SECONDS for index in range(int(duration / FALLBACK_BAR_SECONDS) + 1)]


def bar_rows(chords: Sequence[ChordSegment], bar_starts: Sequence[float], start: float, end: float,
             breaks: Sequence[float] = ()) -> list[SheetLine]:
    """Rows of `BARS_PER_ROW` bars for the stretch [start, end); the bars come from the work's grid. A row never
    crosses a cut of `breaks` (the start of a section)."""
    limits = [start, *(point for point in breaks if start + 1e-6 < point < end - 1e-6), end]
    rows: list[SheetLine] = []
    for piece_start, piece_end in itertools.pairwise(limits):
        first = bisect.bisect_left(bar_starts, piece_start - 1e-6)
        inside = [bar for bar in bar_starts[first:] if bar < piece_end - 1e-6]
        bars = []
        for index, bar_start in enumerate(inside):
            following = inside[index + 1] if index + 1 < len(inside) else piece_end
            bars.append((bar_start, following, bar_symbols(chords, bar_start, following)))
        rows.extend(SheetLine(group[0][0], group[-1][1], bars=tuple(symbols for _start, _end, symbols in group))
                    for group in itertools.batched(bars, BARS_PER_ROW))
    return rows


def has_chords_between(chords: Sequence[ChordSegment], start: float, end: float) -> bool:
    return any(chord.end > start and chord.start < end for chord in chords)


def arrange_lines(lyric_lines: Sequence[LyricLine], chords: Sequence[ChordSegment], bar_starts: Sequence[float],
                  duration: float, breaks: Sequence[float] = ()) -> list[SheetLine]:
    """All lines in time order: the verses with their chords and, in long gaps with chords (and in the whole work if
    there are no lyrics), rows of bars."""
    lines: list[SheetLine] = []
    cursor = 0.0
    for index, lyric in enumerate(lyric_lines):
        if lyric.start - cursor >= INSTRUMENTAL_GAP_SECONDS and has_chords_between(chords, cursor, lyric.start):
            lines.extend(bar_rows(chords, bar_starts, cursor, lyric.start, breaks))
        following = lyric_lines[index + 1].start if index + 1 < len(lyric_lines) else max(duration, lyric.end)
        line_end = min(following, lyric.end + CHANGE_TOLERANCE_SECONDS)
        lines.append(SheetLine(lyric.start, lyric.end, lyric.text, place_chords(lyric, chords, line_end)))
        cursor = lyric.end
    if duration - cursor >= INSTRUMENTAL_GAP_SECONDS and has_chords_between(chords, cursor, duration):
        lines.extend(bar_rows(chords, bar_starts, cursor, duration, breaks))
    return lines


def build_sheet(lyric_lines: Sequence[LyricLine], chords: Sequence[ChordSegment], sections: Sequence[Section],
                bar_starts: Sequence[float] = ()) -> list[SheetSection]:
    """The sheet: the lines split by section (each in the one that contains its start). Without structure, a single
    untitled section. `bar_starts` is the bar grid; if empty, fixed 2 s bars."""
    duration = max([segment.end for segment in chords] + [line.end for line in lyric_lines], default=0.0)
    grid = list(bar_starts) or fixed_bar_starts(duration)
    lines = arrange_lines(lyric_lines, chords, grid, duration, [section.start for section in sections])
    if not sections:
        return [SheetSection(None, tuple(lines))] if lines else []
    starts = [section.start for section in sections]
    grouped: list[list[SheetLine]] = [[] for _ in sections]
    for line in lines:
        grouped[max(0, bisect.bisect_right(starts, line.start + 1e-6) - 1)].append(line)
    return [SheetSection(section, tuple(group)) for section, group in zip(sections, grouped, strict=True) if group]


def chord_symbols_of(sheet: Sequence[SheetSection]) -> list[str]:
    """Every symbol of the sheet, in order. Public API of the sheet model to inspect a whole sheet; the app reads
    sections one by one, the tests read it whole."""
    symbols = []
    for section in sheet:
        for line in section.lines:
            symbols.extend(symbol for placed in line.chords for symbol in placed.symbols)
            symbols.extend(symbol for bar in line.bars for symbol in bar)
    return symbols


def line_index_at(sheet: Sequence[SheetSection], seconds: float) -> tuple[int, int] | None:
    """(section, line) of the last line that has already started at `seconds`; None before the first."""
    found = None
    for section_index, section in enumerate(sheet):
        for line_index, line in enumerate(section.lines):
            if line.start > seconds:
                return found
            found = (section_index, line_index)
    return found


def bar_row_text(line: SheetLine, options: ChordOptions) -> str:
    """`| C | Am | F G |`: a bar without a chord is left blank."""
    return "| " + " | ".join(chords_text(bar, options) for bar in line.bars) + " |"


def chord_row_text(line: SheetLine, options: ChordOptions) -> str:
    """A verse's chord line: each chord over its character; if two are played, the second is shifted right (there is
    always a space between them)."""
    row = ""
    for placed in line.chords:
        if len(row) < placed.offset:
            row = row.ljust(placed.offset)
        elif row:
            row += " "
        row += chords_text(placed.symbols, options)
    return row


def section_title(section: SheetSection, name_of: Callable[[Section], str]) -> str:
    return "" if section.section is None else name_of(section.section)


def sheet_to_text(sheet: Sequence[SheetSection], options: ChordOptions, name_of: Callable[[Section], str],
                  title: str = "", capo_label: str = "", key_name: Callable[[Key], str] = Key.label,
                  footer: str = "") -> str:
    """The sheet as plain text: title, key and capo, and per section `[Name]` and its lines (the chord line and the
    lyrics below it); `footer` closes the sheet."""
    out: list[str] = []
    if title:
        out.append(title)
    key = key_text(options, key_name)
    if key:
        out.append(key)
    if options.capo and capo_label:
        out.append(capo_label)
    if out:
        out.append("")
    for section in sheet:
        heading = section_title(section, name_of)
        if heading:
            out.append(f"[{heading}]")
        for line in section.lines:
            if line.bars:
                out.append(bar_row_text(line, options))
                continue
            row = chord_row_text(line, options)
            if row.strip():
                out.append(row.rstrip())
            out.append(line.text)
        out.append("")
    if footer:
        out.append(footer)
    return "\n".join(out).rstrip("\n") + "\n"


def chordpro_line(line: SheetLine, options: ChordOptions) -> str:
    """The verse with the chords in square brackets, right before the character where they change."""
    pieces = []
    previous = 0
    for placed in line.chords:
        pieces.append(line.text[previous:placed.offset])
        pieces.append("".join(f"[{chord_text(symbol, options)}]" for symbol in placed.symbols))
        previous = placed.offset
    pieces.append(line.text[previous:])
    return "".join(pieces)


def chordpro_directives(section: SheetSection, name_of: Callable[[Section], str]) -> tuple[str, str]:
    """The directive that opens and the one that closes a section: `verse`, `chorus` and `bridge` are ChordPro's; the
    others (intro, solo, outro or a custom name) go as a comment."""
    title = section_title(section, name_of)
    kind = None if section.section is None else section.section.label
    if kind in (VERSE_LABEL, CHORUS_LABEL, BRIDGE_LABEL):
        return f"{{start_of_{kind}: {title}}}", f"{{end_of_{kind}}}"
    return (f"{{comment: {title}}}" if title else ""), ""


def sheet_to_chordpro(sheet: Sequence[SheetSection], options: ChordOptions, name_of: Callable[[Section], str],
                      title: str = "") -> str:
    """The sheet in ChordPro: `{title}`, `{key}` and `{capo}`, the sections with their directives, the chords in square
    brackets over their syllable and the bars in a `{start_of_grid}`."""
    out: list[str] = []
    if title:
        out.append(f"{{title: {title}}}")
    key = key_text(options)
    if key:
        out.append(f"{{key: {key}}}")
    if options.capo:
        out.append(f"{{capo: {options.capo}}}")
    for section in sheet:
        if out:
            out.append("")
        opening, closing = chordpro_directives(section, name_of)
        if opening:
            out.append(opening)
        is_in_grid = False
        for line in section.lines:
            if bool(line.bars) != is_in_grid:
                out.append("{start_of_grid}" if line.bars else "{end_of_grid}")
                is_in_grid = bool(line.bars)
            out.append(bar_row_text(line, options) if line.bars else chordpro_line(line, options))
        if is_in_grid:
            out.append("{end_of_grid}")
        if closing:
            out.append(closing)
    return "\n".join(out) + "\n"
