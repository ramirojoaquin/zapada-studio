"""Hoja de acordes con la letra (COMP-14), sin interfaz: ubica cada acorde de `analysis/chords.json` sobre la sílaba
de la letra donde cambia, arma las secciones con la estructura de `analysis/structure.json` y escribe la hoja como
texto plano y como ChordPro.

La ubicación sigue una regla única:

- un acorde que cambia dentro de una sílaba va sobre esa sílaba; si cae en el hueco entre dos, sobre la siguiente
  (un cambio apenas antes de la palabra, hasta `CHANGE_TOLERANCE_SECONDS`, va sobre su primera sílaba);
- dos o más acordes sobre la misma sílaba se escriben juntos sobre ella (`C G`);
- el acorde que ya suena al empezar un verso (cambió antes de él) se escribe al principio del verso, antes de los
  que cambian en la primera sílaba;
- un tramo largo sin letra (introducción, solo, final) se escribe como compases (`| C | Am | F G |`), igual que
  toda la obra cuando no tiene letra.

Los acordes se muestran transportados (`semitones`, lo que se transporta el audio), tocados con cejilla (`capo`) y
escritos como nombres, grados o ambos, simplificados o no, como en el resto de la app.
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
# Un hueco de la letra de al menos esto, con acordes, se escribe como compases.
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
    """Los acordes que cambian sobre la letra de un verso, en `offset` (carácter del texto del verso). Los símbolos
    son los del audio, sin transportar."""

    offset: int
    symbols: tuple[str, ...]


@dataclass(frozen=True)
class SheetLine:
    """Un renglón de la hoja: un verso con sus acordes encima (`text` no vacío) o una fila de compases (`bars`, cada
    compás con los símbolos que suenan en él)."""

    start: float
    end: float
    text: str = ""
    chords: tuple[PlacedChord, ...] = ()
    bars: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class SheetSection:
    """Una sección de la hoja; `section` es None cuando la obra no tiene estructura (una sola sección sin título)."""

    section: Section | None
    lines: tuple[SheetLine, ...]


@dataclass(frozen=True)
class ChordOptions:
    """Cómo se escriben los acordes: transporte en semitonos, cejilla, estilo (`names`, `degrees` o `both`) y si se
    reducen a su tríada. `key` es la tonalidad del audio."""

    key: Key | None = None
    semitones: int = 0
    capo: int = 0
    style: str = "names"
    is_simplified: bool = False


def shift_key(key: Key | None, semitones: int) -> Key | None:
    """La misma tonalidad `semitones` más arriba; None sin tonalidad."""
    if key is None or semitones % 12 == 0:
        return key
    return find_key(f"{spell_root(key.tonic_pitch_class() + semitones, None)} {key.mode}") or key


def chord_text(symbol: str, options: ChordOptions) -> str:
    """El acorde como se lee en la hoja: transportado, con la forma de la cejilla y en el estilo pedido. Los grados
    son los del audio: transportar o poner cejilla no los cambia."""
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
    """La tonalidad con la que se toca (la del audio transportada y con la cejilla puesta), escrita con `key_name`;
    vacía sin tonalidad."""
    key = shift_key(options.key, options.semitones - options.capo)
    return "" if key is None else key_name(key)


def syllable_offsets(line: LyricLine) -> list[int]:
    """El carácter de `line.text` donde empieza cada sílaba."""
    offsets = []
    position = 0
    for index, syllable in enumerate(line.syllables):
        if syllable.is_word_start and index:
            position += 1
        offsets.append(position)
        position += len(syllable.text)
    return offsets


def syllable_index_at(line: LyricLine, seconds: float) -> int:
    """La sílaba que lleva un cambio de acorde en `seconds`: la que suena o, en un hueco, la siguiente; la última si
    el cambio es después de todas."""
    for index, syllable in enumerate(line.syllables):
        if syllable.end > seconds:
            return index
    return len(line.syllables) - 1


def place_chords(line: LyricLine, chords: Sequence[ChordSegment], line_end: float) -> tuple[PlacedChord, ...]:
    """Los acordes sobre la letra del verso: los que cambian de `line.start - tolerancia` a `line_end` van sobre su
    sílaba; el que ya suena al empezar y no cambia en la primera sílaba va al principio."""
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
    """Los acordes que suenan en el compás [start, end): el que ya sonaba y los que cambian dentro, sin repetir
    seguidos."""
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
    """Filas de `BARS_PER_ROW` compases para el tramo [start, end); los compases salen de la grilla de la obra. Una
    fila nunca cruza un corte de `breaks` (el comienzo de una sección)."""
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
    """Todos los renglones en orden de tiempo: los versos con sus acordes y, en los huecos largos con acordes (y en
    toda la obra si no hay letra), filas de compases."""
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
    """La hoja: los renglones repartidos por sección (cada uno en la que contiene su inicio). Sin estructura, una
    sola sección sin título. `bar_starts` es la grilla de compases; vacía, compases fijos de 2 s."""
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
    """(sección, renglón) del último renglón que ya empezó en `seconds`; None antes del primero."""
    found = None
    for section_index, section in enumerate(sheet):
        for line_index, line in enumerate(section.lines):
            if line.start > seconds:
                return found
            found = (section_index, line_index)
    return found


def bar_row_text(line: SheetLine, options: ChordOptions) -> str:
    """`| C | Am | F G |`: un compás sin acorde queda en blanco."""
    return "| " + " | ".join(chords_text(bar, options) for bar in line.bars) + " |"


def chord_row_text(line: SheetLine, options: ChordOptions) -> str:
    """La línea de acordes de un verso: cada acorde sobre su carácter; si dos se tocan, el segundo se corre a la
    derecha (siempre queda un espacio entre ellos)."""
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
    """La hoja como texto plano: título, tonalidad y cejilla, y por sección `[Nombre]` y sus renglones (la línea de
    acordes y debajo la letra); `footer` cierra la hoja."""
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
    """El verso con los acordes entre corchetes, justo antes del carácter donde cambian."""
    pieces = []
    previous = 0
    for placed in line.chords:
        pieces.append(line.text[previous:placed.offset])
        pieces.append("".join(f"[{chord_text(symbol, options)}]" for symbol in placed.symbols))
        previous = placed.offset
    pieces.append(line.text[previous:])
    return "".join(pieces)


def chordpro_directives(section: SheetSection, name_of: Callable[[Section], str]) -> tuple[str, str]:
    """La directiva que abre y la que cierra una sección: `verse`, `chorus` y `bridge` son las de ChordPro; las demás
    (intro, solo, final o un nombre propio) van como comentario."""
    title = section_title(section, name_of)
    kind = None if section.section is None else section.section.label
    if kind in (VERSE_LABEL, CHORUS_LABEL, BRIDGE_LABEL):
        return f"{{start_of_{kind}: {title}}}", f"{{end_of_{kind}}}"
    return (f"{{comment: {title}}}" if title else ""), ""


def sheet_to_chordpro(sheet: Sequence[SheetSection], options: ChordOptions, name_of: Callable[[Section], str],
                      title: str = "") -> str:
    """La hoja en ChordPro: `{title}`, `{key}` y `{capo}`, las secciones con sus directivas, los acordes entre
    corchetes sobre su sílaba y los compases en un `{start_of_grid}`."""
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
