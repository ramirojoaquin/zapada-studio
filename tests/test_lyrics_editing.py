"""Lyrics chosen and corrected by hand: alignment windows, documents and editing with undo."""
import copy
import json

import pytest

from zapada.errors import CodedError
from zapada.lyrics.document import LyricsHeader, build_lyrics_document, is_lyrics_edited, write_lyrics_document
from zapada.lyrics.editing import LyricsEditSession, has_pending_realign, verse_text
from zapada.lyrics.provided import (
    alignment_segments,
    build_provided_document,
    build_provided_verse_document,
    group_words_by_line,
)
from zapada.lyrics.sources import SOURCE_LRC, SOURCE_PASTED, ProvidedLine, ProvidedLyrics

HEADER = LyricsHeader("es", "fixed", None, "m", "c", 20.0, source=SOURCE_LRC)


def aligned_words(texts, start=1.0):
    return [{"text": text, "start": start + index * 0.5, "end": start + index * 0.5 + 0.4, "score": 0.9, "chars": []}
            for index, text in enumerate(texts)]


def make_session():
    header = LyricsHeader("es", "fixed", None, "m", "c", 20.0)
    return LyricsEditSession(build_lyrics_document(aligned_words(["hello", "world", "cruel", "once", "again"]), header,
                                                   "x"))


def test_segments_follow_the_timed_lines_or_cover_the_whole_voice():
    synced = ProvidedLyrics(SOURCE_LRC, (ProvidedLine("one", 1.0), ProvidedLine("two", 4.0)))
    segments = alignment_segments(synced, 20.0)
    assert segments[0] == {"text": "one", "start": 1.0, "end": 4.0} and segments[1]["end"] == 14.0
    plain = ProvidedLyrics(SOURCE_PASTED, (ProvidedLine("one"), ProvidedLine("two three")))
    assert alignment_segments(plain, 20.0) == [{"text": "one two three", "start": 0.0, "end": 20.0}]


def test_words_are_grouped_by_user_lines_or_none_when_counts_differ():
    words = aligned_words(["a", "b", "c"])
    assert group_words_by_line(words, ["a b", "c"]) == [words[:2], words[2:]]
    assert group_words_by_line(words, ["a b c d"]) is None


def test_provided_document_keeps_the_user_verses():
    provided = ProvidedLyrics(SOURCE_LRC, (ProvidedLine("hello world", 1.0), ProvidedLine("bye", 3.0)))
    document = build_provided_document(provided, aligned_words(["hello", "world", "bye"]), HEADER, "model")
    assert [verse_text(verse) for verse in document["verses"]] == ["hello world", "bye"]
    assert document["source"] == SOURCE_LRC and document["alignment"] == "word" and document["is_edited"] is False


def test_verse_document_needs_timed_lines():
    provided = ProvidedLyrics(SOURCE_LRC, (ProvidedLine("hello world", 1.0), ProvidedLine("bye", 3.0)))
    document = build_provided_verse_document(provided, HEADER)
    assert document["alignment"] == "verse" and document["verses"][0]["end"] == 3.0
    with pytest.raises(CodedError) as error:
        build_provided_verse_document(ProvidedLyrics(SOURCE_PASTED, (ProvidedLine("a"),)), HEADER)
    assert error.value.info.code == "lyrics-text-needs-timing"


def test_text_edit_keeps_times_when_the_words_stay_and_flags_a_realign_when_not():
    session = make_session()
    original_start = session.verses[0]["words"][0]["start"]
    assert session.set_verse_text(0, "hello world happy once again")
    assert session.verses[0]["words"][0]["start"] == original_start and has_pending_realign(session.document)
    assert session.is_edited
    assert not session.set_verse_text(0, "hello world happy once again")
    assert session.set_verse_text(0, "one two")
    assert len(session.verses[0]["words"]) == 2
    assert session.set_verse_text(0, "  ") and session.verses == []


def test_move_resize_and_word_move_adjust_the_verse():
    session = make_session()
    start, end = session.verse_span(0)
    assert session.move_verse(0, 5.0) and session.verse_span(0)[0] == 5.0
    assert session.verse_span(0)[1] - 5.0 == pytest.approx(end - start)
    assert session.resize_verse(0, 5.0, 7.0) and session.verse_span(0) == (5.0, 7.0)
    assert not session.move_verse(0, 5.0)
    assert session.move_word(0, 4, 9.0) and session.verses[0]["words"][4]["start"] == 9.0
    assert session.verse_span(0)[1] >= 9.0


def test_merge_and_split_verses():
    session = make_session()
    count = len(session.verses)
    assert session.split_verse(0, 2) and len(session.verses) == count + 1
    assert [verse_text(verse) for verse in session.verses][:2] == ["hello world", "cruel once again"]
    assert not session.split_verse(0, 0)
    assert session.merge_with_next(0) and len(session.verses) == count
    assert not session.merge_with_next(count - 1)


def test_undo_returns_to_the_original_document():
    session = make_session()
    original = copy.deepcopy(session.document)
    session.set_verse_text(0, "hello world happy once again")
    session.move_verse(0, 3.0)
    session.split_verse(0, 2)
    while session.undo():
        pass
    assert session.document == original and not session.can_undo


def test_realign_window_and_applying_the_aligned_words():
    session = make_session()
    session.set_verse_text(0, "hello world happy once again")
    text, start, end = session.realign_window(0)
    assert text == "hello world happy once again" and start == 0.0 and end <= 20.0
    assert session.apply_realigned_words(0, aligned_words(text.split(), 2.0))
    assert not has_pending_realign(session.document) and session.verses[0]["start"] == 2.0
    assert not session.apply_realigned_words(0, [])


def test_changing_the_text_keeps_the_transcribed_verse_and_restoring_brings_it_back():
    session = make_session()
    original = copy.deepcopy(session.verses[0])
    assert not session.has_transcribed(0) and not session.restore_transcribed(0)
    assert session.set_verse_text(0, "hello brave new world today")
    assert session.has_transcribed(0) and session.verses[0]["needs_realign"]
    assert session.set_verse_text(0, "something else entirely")
    assert session.verses[0]["transcribed"]["words"] == original["words"]
    assert session.restore_transcribed(0)
    assert session.verses[0] == original and not session.has_transcribed(0)
    assert session.undo() and session.verses[0]["words"][0]["text"] == "something"


def test_merging_edited_verses_keeps_the_joined_transcription_and_splitting_drops_it():
    session = make_session()
    session.split_verse(0, 2)
    first, second = copy.deepcopy(session.verses)
    session.set_verse_text(0, "bye bye")
    assert session.merge_with_next(0)
    assert session.verses[0]["transcribed"]["words"] == first["words"] + second["words"]
    assert session.restore_transcribed(0) and verse_text(session.verses[0]) == "hello world cruel once again"
    session.set_verse_text(0, "one two three four five")
    assert session.split_verse(0, 2) and not any("transcribed" in verse for verse in session.verses)


def test_realigning_an_edited_verse_keeps_its_transcribed_text():
    session = make_session()
    session.set_verse_text(0, "hello there")
    assert session.apply_realigned_words(0, aligned_words(["hello", "there"], start=2.0))
    assert session.has_transcribed(0) and "needs_realign" not in session.verses[0]


def write_two_verses(path):
    header = LyricsHeader("es", "fixed", None, "m", "c", 40.0)
    words = aligned_words(["hello", "world", "cruel", "once", "again"], 1.0) + aligned_words(
        ["sing", "the", "voice", "of", "the", "sea"], 12.0)
    document = build_lyrics_document(words, header, "x")
    write_lyrics_document(path, document)
    return document


def test_a_shown_line_is_found_in_the_document_and_its_text_corrected(tmp_path):
    from zapada.lyrics.editing import locate_line_words, save_line_text
    from zapada.lyrics.timeline import read_lyric_lines

    path = tmp_path / "lyrics.json"
    document = write_two_verses(path)
    lines = read_lyric_lines(path)
    assert len(lines) == 2
    location = locate_line_words(document, lines[1])
    assert (location.first_verse, location.first_word, location.last_verse, location.last_word) == (1, 0, 1, 5)
    assert save_line_text(path, lines[1], "sing to the voice of the sea") is True
    verses = json.loads(path.read_text(encoding="utf-8"))["verses"]
    assert [verse_text(verse) for verse in verses] == ["hello world cruel once again",
                                                       "sing to the voice of the sea"]
    assert verses[1]["needs_realign"] is True and verses[1]["transcribed"]
    assert verses[0].get("needs_realign") is not True
    assert is_lyrics_edited(path)


def test_correcting_a_line_that_is_part_of_a_verse_changes_only_those_words(tmp_path):
    from zapada.lyrics.editing import save_line_text
    from zapada.lyrics.timeline import LyricLine, TimedSyllable

    path = tmp_path / "lyrics.json"
    write_two_verses(path)
    syllables = tuple(TimedSyllable(text, 12.0 + index * 0.5, 12.4 + index * 0.5, True, False)
                      for index, text in enumerate(["sing", "the", "voice"]))
    part = LyricLine(12.0, 13.4, syllables)
    assert save_line_text(path, part, "sing a voice") is True
    verses = json.loads(path.read_text(encoding="utf-8"))["verses"]
    assert verse_text(verses[1]) == "sing a voice of the sea"


def test_an_unchanged_empty_or_unknown_line_saves_nothing(tmp_path):
    from zapada.lyrics.editing import save_line_text
    from zapada.lyrics.timeline import read_lyric_lines

    path = tmp_path / "lyrics.json"
    write_two_verses(path)
    before = path.read_text(encoding="utf-8")
    lines = read_lyric_lines(path)
    assert save_line_text(path, lines[0], lines[0].text) is False
    assert save_line_text(path, lines[0], "   ") is False
    from zapada.lyrics.timeline import LyricLine, TimedSyllable

    other = LyricLine(5.0, 6.0, (TimedSyllable("zzz", 5.0, 5.5, True, False),))
    assert save_line_text(path, other, "something") is False
    assert path.read_text(encoding="utf-8") == before


def test_a_line_made_of_two_verses_is_corrected_as_one_and_undone_in_one_step():
    from zapada.lyrics.editing import locate_line_words
    from zapada.lyrics.timeline import LyricLine, TimedSyllable

    header = LyricsHeader("es", "fixed", None, "m", "c", 20.0)
    words = aligned_words(["hi", "you"], 1.0) + aligned_words(["there", "friend"], 4.0)
    session = LyricsEditSession(build_lyrics_document(words, header, "x"))
    assert session.split_verse(0, 2) is True
    session = LyricsEditSession(session.document)
    joined = LyricLine(1.0, 4.9, tuple(TimedSyllable(text, 1.0 + index, 1.4 + index, True, False)
                                       for index, text in enumerate(["hi", "you", "there", "friend"])))
    location = locate_line_words(session.document, joined)
    assert location is not None
    before = copy.deepcopy(session.document)
    assert session.set_line_text(location, "hi you out there friend") is not None
    assert [verse_text(verse) for verse in session.document["verses"]] == ["hi you out there friend"]
    assert session.undo() is True
    assert session.document["verses"] == before["verses"]
    assert session.undo() is False
