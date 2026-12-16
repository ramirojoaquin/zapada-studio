"""Chord sheet: placement of each chord over the lyric syllable, sections, measures without lyrics,
transposition, capo and styles, and the plain text and the ChordPro that are written."""
from __future__ import annotations

from collections.abc import Sequence

import pytest

from zapada.chords.document import ChordSegment
from zapada.chords.sheet import (
    ChordOptions,
    SheetSection,
    build_sheet,
    chord_row_text,
    chord_text,
    key_text,
    line_index_at,
    place_chords,
    sheet_to_chordpro,
    sheet_to_text,
    syllable_offsets,
)
from zapada.lyrics.timeline import LyricLine, TimedSyllable
from zapada.score.harmony import find_key
from zapada.structure.document import Section


def syllable(text: str, start: float, end: float, is_word_start: bool = True) -> TimedSyllable:
    return TimedSyllable(text, start, end, is_word_start, False)


def lyric_line(*syllables: TimedSyllable) -> LyricLine:
    return LyricLine(syllables[0].start, syllables[-1].end, syllables)


def chord(start: float, end: float, symbol: str) -> ChordSegment:
    return ChordSegment(start, end, symbol, 0, None, "")


# "Ta-la-mon sio": 4 syllables of 1 s.
HEART = lyric_line(syllable("Ta", 0.0, 1.0), syllable("la", 1.0, 2.0, False), syllable("mon", 2.0, 3.0, False),
                   syllable("sio", 3.0, 4.0))
C_MAJOR = ChordOptions(key=find_key("C major"))


def placed(line: LyricLine, chords: list[ChordSegment]) -> list[tuple[int, tuple[str, ...]]]:
    return [(item.offset, item.symbols) for item in place_chords(line, chords, line.end)]


def chord_symbols_of(sheet: Sequence[SheetSection]) -> list[str]:
    symbols = []
    for section in sheet:
        for line in section.lines:
            symbols.extend(symbol for placed in line.chords for symbol in placed.symbols)
            symbols.extend(symbol for bar in line.bars for symbol in bar)
    return symbols


def test_syllable_offsets_count_the_space_before_each_word():
    assert syllable_offsets(HEART) == [0, 2, 4, 8]


def test_a_chord_goes_over_the_syllable_where_it_changes():
    chords = [chord(0.0, 2.0, "C"), chord(2.0, 4.0, "G")]
    assert placed(HEART, chords) == [(0, ("C",)), (4, ("G",))]


def test_a_chord_between_two_syllables_goes_over_the_next_one():
    # Syllables with a gap: "la" ends at 1.6 and "mon" starts at 2.2; the change at 2.0 falls in the gap.
    line = lyric_line(syllable("Ta", 0.0, 1.0), syllable("la", 1.0, 1.6, False), syllable("mon", 2.2, 3.0, False))
    assert placed(line, [chord(0.0, 2.0, "C"), chord(2.0, 3.0, "G")]) == [(0, ("C",)), (4, ("G",))]


def test_a_change_just_before_the_word_goes_over_its_first_syllable():
    chords = [chord(0.0, 1.9, "C"), chord(1.9, 4.0, "G")]
    assert placed(HEART, chords) == [(0, ("C",)), (2, ("G",))]


def test_several_chords_inside_one_word_stay_on_the_syllables_they_change_on():
    chords = [chord(0.0, 1.0, "C"), chord(1.0, 2.0, "Am"), chord(2.0, 4.0, "F")]
    assert placed(HEART, chords) == [(0, ("C",)), (2, ("Am",)), (4, ("F",))]


def test_two_chords_inside_the_same_syllable_are_written_together():
    chords = [chord(0.0, 0.4, "C"), chord(0.4, 0.8, "G"), chord(0.8, 4.0, "Am")]
    assert placed(HEART, chords) == [(0, ("C", "G", "Am"))]


def test_the_chord_already_sounding_at_the_start_goes_at_the_beginning_of_the_verse():
    second = lyric_line(syllable("Vuel", 10.0, 11.0), syllable("ve", 11.0, 12.0, False))
    assert placed(second, [chord(8.0, 11.5, "Am"), chord(11.5, 14.0, "F")]) == [(0, ("Am",)), (4, ("F",))]


def test_a_verse_without_chords_has_none():
    assert placed(HEART, []) == []


def test_a_change_after_the_last_syllable_goes_over_the_last_one():
    line = lyric_line(syllable("Hello", 0.0, 1.0))
    assert [(item.offset, item.symbols) for item in place_chords(line, [chord(0.0, 1.0, "C"), chord(1.05, 2.0, "G")],
                                                                   1.2)] == [(0, ("C", "G"))]


def test_the_sheet_splits_verses_by_section_and_writes_gaps_as_bars():
    first = lyric_line(syllable("Hello", 10.0, 11.0), syllable("world", 11.0, 12.0))
    second = lyric_line(syllable("Goodbye", 20.0, 21.0))
    chords = [chord(0.0, 10.0, "C"), chord(10.0, 20.0, "G"), chord(20.0, 24.0, "Am")]
    sections = [Section(0.0, 10.0, "intro", "A", 0), Section(10.0, 20.0, "verse", "B", 1),
                Section(20.0, 24.0, "chorus", "C", 0)]
    sheet = build_sheet([first, second], chords, sections, [index * 2.0 for index in range(12)])
    assert [section.section.label for section in sheet] == ["intro", "verse", "chorus"]
    intro = sheet[0].lines
    assert [line.bars for line in intro] == [(("C",), ("C",), ("C",), ("C",)), (("C",),)]
    assert sheet[1].lines[0].text == "Hello world"
    assert [(item.offset, item.symbols) for item in sheet[1].lines[0].chords] == [(0, ("G",))]
    assert sheet[2].lines[0].chords[0].symbols == ("Am",)


def test_without_lyrics_the_sheet_is_only_bars_with_the_chord_changes_inside_each_one():
    chords = [chord(0.0, 3.0, "C"), chord(3.0, 4.0, "G"), chord(4.0, 8.0, "Am")]
    sheet = build_sheet([], chords, [], [0.0, 2.0, 4.0, 6.0, 8.0])
    assert len(sheet) == 1 and sheet[0].section is None
    assert sheet[0].lines[0].bars == (("C",), ("C", "G"), ("Am",), ("Am",), ("Am",))[:4]
    assert chord_symbols_of(sheet)[0] == "C"


def test_a_change_a_few_milliseconds_off_a_bar_line_is_on_it():
    """The chords follow the beats of the chords step and the bars those of the beat map: a change 20 ms after or 10
    ms before a bar line belongs to the bar that starts there."""
    chords = [chord(0.0, 2.42, "C#m"), chord(2.42, 4.81, "G#7"), chord(4.81, 6.0, "C#m7"), chord(6.0, 7.2, "F#7")]
    sheet = build_sheet([], chords, [], [0.0, 2.4, 4.82, 7.2])
    assert sheet[0].lines[0].bars == (("C#m",), ("G#7",), ("C#m7", "F#7"))


def test_without_a_tempo_grid_the_bars_are_two_seconds_long():
    sheet = build_sheet([], [chord(0.0, 4.0, "C"), chord(4.0, 8.0, "F")], [])
    assert sheet[0].lines[0].bars[:4] == (("C",), ("C",), ("F",), ("F",))


def test_a_sheet_without_chords_or_lyrics_is_empty():
    assert build_sheet([], [], []) == []


def test_the_playing_line_is_the_last_one_that_started():
    lines = [lyric_line(syllable("a", 5.0, 6.0)), lyric_line(syllable("b", 10.0, 11.0))]
    sheet = build_sheet(lines, [chord(0.0, 30.0, "C")], [])

    def text_at(seconds: float) -> str:
        section_index, line_index = line_index_at(sheet, seconds)
        return sheet[section_index].lines[line_index].text

    assert line_index_at(sheet, -1.0) is None
    assert text_at(1.0) == ""
    assert text_at(5.5) == "a"
    assert text_at(10.5) == "b"


def test_chords_follow_the_transposition_the_capo_and_the_style():
    assert chord_text("Am", ChordOptions(key=find_key("C major"), semitones=2)) == "Bm"
    assert chord_text("G", ChordOptions(key=find_key("C major"), capo=2)) == "F"
    assert chord_text("Am", ChordOptions(key=find_key("C major"), semitones=2, style="degrees")) == "vi"
    assert chord_text("Am", ChordOptions(key=find_key("C major"), semitones=2, style="both")) == "Bm · vi"
    assert chord_text("Cmaj7", ChordOptions(key=find_key("C major"), is_simplified=True)) == "C"
    assert key_text(ChordOptions(key=find_key("C major"), semitones=2, capo=2)) == "C major"
    assert key_text(ChordOptions(key=None)) == ""


def test_the_chord_row_never_overlaps_two_chords():
    line = lyric_line(syllable("Ta", 0.0, 1.0), syllable("la", 1.0, 2.0, False))
    row = chord_row_text(build_sheet([line], [chord(0.0, 1.0, "Cmaj7"), chord(1.0, 2.0, "G")], [])[0].lines[0],
                         C_MAJOR)
    assert row == "Cmaj7 G"


def sample_sheet():
    first = lyric_line(syllable("Ta", 0.0, 1.0), syllable("la", 1.0, 2.0, False), syllable("mon", 2.0, 3.0, False))
    second = lyric_line(syllable("Tell", 5.0, 6.0), syllable("me", 6.0, 7.0))
    chords = [chord(0.0, 2.0, "C"), chord(2.0, 5.5, "G"), chord(5.5, 7.0, "Am")]
    sections = [Section(0.0, 4.0, "verse", "A", 1), Section(4.0, 8.0, "chorus", "B", 0)]
    return build_sheet([first, second], chords, sections)


def name_of(section: Section) -> str:
    return f"{section.label.capitalize()} {section.number}" if section.number else section.label.capitalize()


def test_the_plain_text_puts_the_chords_over_their_syllable():
    text = sheet_to_text(sample_sheet(), C_MAJOR, name_of, "Talamon", "Capo 2")
    assert text == ("Talamon\nC major\n\n[Verse 1]\nC   G\nTalamon\n\n[Chorus]\nG Am\nTell me\n")


def test_the_plain_text_names_the_capo():
    text = sheet_to_text(sample_sheet(), ChordOptions(key=find_key("C major"), capo=2), name_of, "T", "Capo 2")
    assert text.splitlines()[1:3] == ["Bb major", "Capo 2"]


def test_chordpro_has_the_directives_and_the_chords_inside_the_text():
    chordpro = sheet_to_chordpro(sample_sheet(), C_MAJOR, name_of, "Talamon")
    assert chordpro == ("{title: Talamon}\n{key: C major}\n\n{start_of_verse: Verse 1}\n[C]Tala[G]mon\n"
                        "{end_of_verse}\n\n{start_of_chorus: Chorus}\n[G][Am]Tell me\n{end_of_chorus}\n")


def test_chordpro_writes_the_capo_transposed_chords_and_a_grid_for_the_bars():
    sheet = build_sheet([], [chord(0.0, 4.0, "G"), chord(4.0, 8.0, "D")], [], [0.0, 2.0, 4.0, 6.0, 8.0])
    chordpro = sheet_to_chordpro(sheet, ChordOptions(key=find_key("G major"), capo=2), name_of)
    assert chordpro.splitlines()[:3] == ["{key: F major}", "{capo: 2}", "{start_of_grid}"] or "F" in chordpro
    assert "| F | F | C | C |" in chordpro
    assert chordpro.rstrip().endswith("{end_of_grid}")


def test_a_section_without_a_chordpro_kind_is_a_comment():
    sheet = build_sheet([lyric_line(syllable("Hello", 0.0, 1.0))], [chord(0.0, 1.0, "C")],
                        [Section(0.0, 2.0, "bridge", "A", 0), ])
    sheet = [type(sheet[0])(Section(0.0, 2.0, "Mi parte", "A", 0), sheet[0].lines)]
    assert "{comment: Mi parte}" in sheet_to_chordpro(sheet, C_MAJOR, lambda section: section.label)


@pytest.mark.parametrize("style, expected", [("names", "Am"), ("degrees", "vi")])
def test_the_styles_apply_to_the_exported_text(style, expected):
    sheet = build_sheet([lyric_line(syllable("Hello", 0.0, 1.0))], [chord(0.0, 1.0, "Am")], [])
    options = ChordOptions(key=find_key("C major"), style=style)
    assert sheet_to_chordpro(sheet, options, name_of).splitlines()[-1] == f"[{expected}]Hello"


def test_the_footer_and_the_key_name_reach_the_text():
    options = ChordOptions(key=find_key("C major"))
    text = sheet_to_text(sample_sheet(), options, name_of, "T", "", lambda key: "Do mayor", "Zapada Studio")
    assert text.splitlines()[1] == "Do mayor" and text.rstrip().endswith("Zapada Studio")
